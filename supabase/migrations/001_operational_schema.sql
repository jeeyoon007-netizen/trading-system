begin;

create type public.stockpulse_approval_status as enum (
  'pending',
  'approved',
  'rejected'
);

create type public.stockpulse_deployment_status as enum (
  'pending',
  'active',
  'inactive',
  'failed',
  'rolled_back'
);

create type public.stockpulse_environment as enum (
  'development',
  'paper',
  'production'
);

create or replace function public.stockpulse_role()
returns text
language sql
stable
set search_path = ''
as $$
  select coalesce(auth.jwt() ->> 'stockpulse_role', '');
$$;

create or replace function public.stockpulse_actor()
returns text
language sql
stable
set search_path = ''
as $$
  select coalesce(auth.jwt() ->> 'sub', public.stockpulse_role(), 'unknown');
$$;

create table public.strategy_versions (
  id uuid primary key default gen_random_uuid(),
  run_id text not null unique,
  artifact_path text not null,
  sha256 text not null check (sha256 ~ '^[0-9a-f]{64}$'),
  schema_version text not null,
  code_version text not null,
  market_data_mode text not null
    check (market_data_mode in ('simulation', 'live')),
  research_gate_passed boolean not null,
  approval_status public.stockpulse_approval_status not null default 'pending',
  approved_by text,
  approved_at timestamptz,
  validation_result jsonb not null default '{}'::jsonb,
  created_by text not null default public.stockpulse_actor(),
  created_at timestamptz not null default now(),
  check (
    (approval_status = 'approved' and approved_by is not null and approved_at is not null)
    or
    (approval_status <> 'approved' and approved_by is null and approved_at is null)
  )
);

create table public.deployments (
  id uuid primary key default gen_random_uuid(),
  environment public.stockpulse_environment not null,
  strategy_version_id uuid not null references public.strategy_versions(id),
  status public.stockpulse_deployment_status not null default 'pending',
  previous_deployment_id uuid references public.deployments(id),
  rollback_of_deployment_id uuid references public.deployments(id),
  reason text not null,
  created_by text not null default public.stockpulse_actor(),
  created_at timestamptz not null default now(),
  activated_by text,
  activated_at timestamptz,
  deactivated_at timestamptz,
  check (
    (status = 'active' and activated_by is not null and activated_at is not null)
    or status <> 'active'
  )
);

create unique index deployments_one_active_per_environment
  on public.deployments (environment)
  where status = 'active';

create table public.deployment_history (
  id bigint generated always as identity primary key,
  deployment_id uuid not null references public.deployments(id),
  old_status public.stockpulse_deployment_status,
  new_status public.stockpulse_deployment_status not null,
  changed_by text not null default public.stockpulse_actor(),
  changed_at timestamptz not null default now()
);

create table public.orders (
  id uuid primary key default gen_random_uuid(),
  deployment_id uuid not null references public.deployments(id),
  environment public.stockpulse_environment not null,
  broker text not null,
  broker_order_id text not null,
  idempotency_key text not null,
  symbol text not null,
  side text not null check (side in ('buy', 'sell')),
  order_type text not null check (order_type in ('market', 'limit')),
  quantity numeric(24, 8) not null check (quantity > 0),
  limit_price numeric(24, 8) check (limit_price is null or limit_price > 0),
  status text not null check (
    status in ('submitted', 'partially_filled', 'filled', 'cancelled', 'rejected')
  ),
  filled_quantity numeric(24, 8) not null default 0 check (filled_quantity >= 0),
  average_fill_price numeric(24, 8)
    check (average_fill_price is null or average_fill_price > 0),
  rejection_reason text,
  submitted_at timestamptz not null,
  updated_at timestamptz not null,
  unique (environment, broker, idempotency_key),
  unique (environment, broker, broker_order_id)
);

create table public.fills (
  id uuid primary key default gen_random_uuid(),
  order_id uuid not null references public.orders(id),
  deployment_id uuid not null references public.deployments(id),
  environment public.stockpulse_environment not null,
  broker text not null,
  broker_fill_id text not null,
  idempotency_key text not null,
  symbol text not null,
  side text not null check (side in ('buy', 'sell')),
  quantity numeric(24, 8) not null check (quantity > 0),
  price numeric(24, 8) not null check (price > 0),
  filled_at timestamptz not null,
  unique (environment, broker, broker_fill_id),
  unique (environment, broker, idempotency_key)
);

create table public.positions (
  id uuid primary key default gen_random_uuid(),
  deployment_id uuid not null references public.deployments(id),
  environment public.stockpulse_environment not null,
  broker text not null,
  broker_position_id text not null,
  idempotency_key text not null,
  symbol text not null,
  quantity numeric(24, 8) not null,
  average_price numeric(24, 8)
    check (average_price is null or average_price > 0),
  status text not null check (status in ('open', 'closed')),
  reconciled_at timestamptz not null,
  updated_at timestamptz not null default now(),
  unique (environment, broker, symbol),
  unique (environment, broker, broker_position_id),
  unique (environment, broker, idempotency_key),
  check (
    (status = 'open' and quantity <> 0 and average_price is not null)
    or (status = 'closed' and quantity = 0)
  )
);

create table public.engine_events (
  id bigint generated always as identity primary key,
  deployment_id uuid not null references public.deployments(id),
  engine_id text not null,
  symbol text not null,
  event_type text not null check (event_type in ('fsm_transition', 'error')),
  from_state text,
  to_state text,
  error_code text,
  message text,
  payload jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  check (
    (event_type = 'fsm_transition' and from_state is not null and to_state is not null)
    or (event_type = 'error' and error_code is not null)
  )
);

create table public.engine_heartbeats (
  engine_id text primary key,
  deployment_id uuid not null references public.deployments(id),
  environment public.stockpulse_environment not null,
  state text not null,
  broker text not null,
  details jsonb not null default '{}'::jsonb,
  heartbeat_at timestamptz not null,
  updated_at timestamptz not null default now()
);

create or replace function public.record_deployment_history()
returns trigger
language plpgsql
security definer
set search_path = public, pg_temp
as $$
begin
  if tg_op = 'INSERT' or old.status is distinct from new.status then
    insert into public.deployment_history (
      deployment_id,
      old_status,
      new_status
    )
    values (
      new.id,
      case when tg_op = 'INSERT' then null else old.status end,
      new.status
    );
  end if;
  return new;
end;
$$;

create trigger deployments_record_history
after insert or update of status on public.deployments
for each row execute function public.record_deployment_history();

create or replace function public.protect_strategy_version_fields()
returns trigger
language plpgsql
set search_path = public, pg_temp
as $$
begin
  if row(
    old.run_id,
    old.artifact_path,
    old.sha256,
    old.schema_version,
    old.code_version,
    old.market_data_mode,
    old.research_gate_passed,
    old.validation_result,
    old.created_by,
    old.created_at
  ) is distinct from row(
    new.run_id,
    new.artifact_path,
    new.sha256,
    new.schema_version,
    new.code_version,
    new.market_data_mode,
    new.research_gate_passed,
    new.validation_result,
    new.created_by,
    new.created_at
  ) then
    raise exception 'strategy version metadata is immutable';
  end if;
  return new;
end;
$$;

create trigger strategy_versions_protect_metadata
before update on public.strategy_versions
for each row execute function public.protect_strategy_version_fields();

create or replace function public.approve_strategy_version(
  p_strategy_version_id uuid,
  p_approval_status public.stockpulse_approval_status,
  p_approved_by text
)
returns public.strategy_versions
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  result public.strategy_versions;
begin
  if public.stockpulse_role() <> 'approval' then
    raise exception 'approval role is required';
  end if;
  if p_approval_status = 'pending' then
    raise exception 'approval decision must be approved or rejected';
  end if;
  if nullif(trim(p_approved_by), '') is null then
    raise exception 'approved_by is required';
  end if;

  update public.strategy_versions
  set
    approval_status = p_approval_status,
    approved_by = case when p_approval_status = 'approved' then p_approved_by else null end,
    approved_at = case when p_approval_status = 'approved' then now() else null end
  where id = p_strategy_version_id
  returning * into result;

  if result.id is null then
    raise exception 'strategy version not found';
  end if;
  return result;
end;
$$;

create or replace function public.create_deployment(
  p_environment public.stockpulse_environment,
  p_strategy_version_id uuid,
  p_reason text
)
returns public.deployments
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  result public.deployments;
begin
  if public.stockpulse_role() <> 'approval' then
    raise exception 'approval role is required';
  end if;
  if nullif(trim(p_reason), '') is null then
    raise exception 'deployment reason is required';
  end if;

  insert into public.deployments (
    environment,
    strategy_version_id,
    reason
  )
  values (
    p_environment,
    p_strategy_version_id,
    p_reason
  )
  returning * into result;
  return result;
end;
$$;

create or replace function public.activate_deployment(
  p_deployment_id uuid,
  p_activated_by text
)
returns public.deployments
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  target public.deployments;
  strategy public.strategy_versions;
  current_id uuid;
  result public.deployments;
begin
  if public.stockpulse_role() <> 'approval' then
    raise exception 'approval role is required';
  end if;
  if nullif(trim(p_activated_by), '') is null then
    raise exception 'activated_by is required';
  end if;

  select * into target
  from public.deployments
  where id = p_deployment_id
  for update;
  if target.id is null then
    raise exception 'deployment not found';
  end if;
  if target.status not in ('pending', 'inactive', 'rolled_back') then
    raise exception 'deployment cannot be activated from status %', target.status;
  end if;

  perform pg_advisory_xact_lock(hashtext(target.environment::text));
  select * into strategy
  from public.strategy_versions
  where id = target.strategy_version_id;

  if target.environment = 'production' then
    if strategy.approval_status <> 'approved'
      or strategy.approved_by is null
      or strategy.approved_at is null then
      raise exception 'production strategy must be approved';
    end if;
    if not strategy.research_gate_passed then
      raise exception 'production strategy must pass the research gate';
    end if;
    if strategy.market_data_mode <> 'live' then
      raise exception 'simulation strategy cannot be activated in production';
    end if;
  end if;

  select id into current_id
  from public.deployments
  where environment = target.environment
    and status = 'active'
  for update;

  if current_id is not null then
    update public.deployments
    set
      status = 'inactive',
      deactivated_at = now()
    where id = current_id;
  end if;

  update public.deployments
  set
    status = 'active',
    previous_deployment_id = current_id,
    activated_by = p_activated_by,
    activated_at = now(),
    deactivated_at = null
  where id = target.id
  returning * into result;
  return result;
end;
$$;

create or replace function public.rollback_deployment(
  p_environment public.stockpulse_environment,
  p_target_deployment_id uuid,
  p_reason text,
  p_activated_by text
)
returns public.deployments
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  source public.deployments;
  rollback_row public.deployments;
  current_id uuid;
begin
  if public.stockpulse_role() <> 'approval' then
    raise exception 'approval role is required';
  end if;

  select * into source
  from public.deployments
  where id = p_target_deployment_id
    and environment = p_environment;
  if source.id is null then
    raise exception 'rollback target not found in environment';
  end if;

  select id into current_id
  from public.deployments
  where environment = p_environment and status = 'active';

  insert into public.deployments (
    environment,
    strategy_version_id,
    status,
    previous_deployment_id,
    rollback_of_deployment_id,
    reason
  )
  values (
    p_environment,
    source.strategy_version_id,
    'pending',
    current_id,
    current_id,
    p_reason
  )
  returning * into rollback_row;

  return public.activate_deployment(rollback_row.id, p_activated_by);
end;
$$;

create or replace function public.reconcile_order_state(
  p_deployment_id uuid,
  p_broker text,
  p_broker_order_id text,
  p_idempotency_key text,
  p_symbol text,
  p_side text,
  p_order_type text,
  p_quantity numeric,
  p_limit_price numeric,
  p_status text,
  p_filled_quantity numeric,
  p_average_fill_price numeric,
  p_rejection_reason text,
  p_submitted_at timestamptz,
  p_updated_at timestamptz
)
returns public.orders
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  deployment_environment public.stockpulse_environment;
  existing_filled numeric := 0;
  fill_delta numeric;
  order_row public.orders;
begin
  if public.stockpulse_role() <> 'live' then
    raise exception 'live role is required';
  end if;
  select environment into deployment_environment
  from public.deployments
  where id = p_deployment_id and status = 'active';
  if deployment_environment is null then
    raise exception 'active deployment not found';
  end if;

  select filled_quantity into existing_filled
  from public.orders
  where environment = deployment_environment
    and broker = p_broker
    and idempotency_key = p_idempotency_key;
  existing_filled := coalesce(existing_filled, 0);

  insert into public.orders (
    deployment_id,
    environment,
    broker,
    broker_order_id,
    idempotency_key,
    symbol,
    side,
    order_type,
    quantity,
    limit_price,
    status,
    filled_quantity,
    average_fill_price,
    rejection_reason,
    submitted_at,
    updated_at
  )
  values (
    p_deployment_id,
    deployment_environment,
    p_broker,
    p_broker_order_id,
    p_idempotency_key,
    p_symbol,
    p_side,
    p_order_type,
    p_quantity,
    p_limit_price,
    p_status,
    p_filled_quantity,
    p_average_fill_price,
    p_rejection_reason,
    p_submitted_at,
    p_updated_at
  )
  on conflict (environment, broker, idempotency_key) do update
  set
    broker_order_id = excluded.broker_order_id,
    status = excluded.status,
    filled_quantity = excluded.filled_quantity,
    average_fill_price = excluded.average_fill_price,
    rejection_reason = excluded.rejection_reason,
    updated_at = excluded.updated_at
  returning * into order_row;

  fill_delta := p_filled_quantity - existing_filled;
  if fill_delta > 0 and p_average_fill_price is not null then
    insert into public.fills (
      order_id,
      deployment_id,
      environment,
      broker,
      broker_fill_id,
      idempotency_key,
      symbol,
      side,
      quantity,
      price,
      filled_at
    )
    values (
      order_row.id,
      p_deployment_id,
      deployment_environment,
      p_broker,
      p_broker_order_id || ':' || p_filled_quantity::text,
      p_idempotency_key || ':fill:' || p_filled_quantity::text,
      p_symbol,
      p_side,
      fill_delta,
      p_average_fill_price,
      p_updated_at
    )
    on conflict (environment, broker, idempotency_key) do nothing;
  end if;
  return order_row;
end;
$$;

create or replace function public.reconcile_position_state(
  p_deployment_id uuid,
  p_broker text,
  p_broker_position_id text,
  p_idempotency_key text,
  p_symbol text,
  p_quantity numeric,
  p_average_price numeric,
  p_reconciled_at timestamptz
)
returns public.positions
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  deployment_environment public.stockpulse_environment;
  result public.positions;
begin
  if public.stockpulse_role() <> 'live' then
    raise exception 'live role is required';
  end if;
  select environment into deployment_environment
  from public.deployments
  where id = p_deployment_id and status = 'active';
  if deployment_environment is null then
    raise exception 'active deployment not found';
  end if;

  insert into public.positions (
    deployment_id,
    environment,
    broker,
    broker_position_id,
    idempotency_key,
    symbol,
    quantity,
    average_price,
    status,
    reconciled_at
  )
  values (
    p_deployment_id,
    deployment_environment,
    p_broker,
    p_broker_position_id,
    p_idempotency_key,
    p_symbol,
    p_quantity,
    case when p_quantity = 0 then null else p_average_price end,
    case when p_quantity = 0 then 'closed' else 'open' end,
    p_reconciled_at
  )
  on conflict (environment, broker, symbol) do update
  set
    deployment_id = excluded.deployment_id,
    broker_position_id = excluded.broker_position_id,
    idempotency_key = excluded.idempotency_key,
    quantity = excluded.quantity,
    average_price = excluded.average_price,
    status = excluded.status,
    reconciled_at = excluded.reconciled_at,
    updated_at = now()
  returning * into result;
  return result;
end;
$$;

alter table public.strategy_versions enable row level security;
alter table public.deployments enable row level security;
alter table public.deployment_history enable row level security;
alter table public.orders enable row level security;
alter table public.fills enable row level security;
alter table public.positions enable row level security;
alter table public.engine_events enable row level security;
alter table public.engine_heartbeats enable row level security;

create policy strategy_versions_research_insert
on public.strategy_versions for insert
to authenticated
with check (
  public.stockpulse_role() = 'research'
  and approval_status = 'pending'
  and approved_by is null
  and approved_at is null
);

create policy strategy_versions_internal_select
on public.strategy_versions for select
to authenticated
using (
  public.stockpulse_role() in ('research', 'approval')
  or (
    public.stockpulse_role() = 'live'
    and exists (
      select 1
      from public.deployments
      where deployments.strategy_version_id = strategy_versions.id
        and deployments.status = 'active'
    )
  )
);

create policy strategy_versions_approval_update
on public.strategy_versions for update
to authenticated
using (public.stockpulse_role() = 'approval')
with check (public.stockpulse_role() = 'approval');

create policy deployments_internal_select
on public.deployments for select
to authenticated
using (
  public.stockpulse_role() = 'approval'
  or (
    public.stockpulse_role() = 'live'
    and status = 'active'
  )
);

create policy deployment_history_internal_select
on public.deployment_history for select
to authenticated
using (public.stockpulse_role() = 'approval');

create policy orders_live_all
on public.orders for all
to authenticated
using (public.stockpulse_role() = 'live')
with check (public.stockpulse_role() = 'live');

create policy fills_live_all
on public.fills for all
to authenticated
using (public.stockpulse_role() = 'live')
with check (public.stockpulse_role() = 'live');

create policy positions_live_all
on public.positions for all
to authenticated
using (public.stockpulse_role() = 'live')
with check (public.stockpulse_role() = 'live');

create policy engine_events_live_insert
on public.engine_events for insert
to authenticated
with check (public.stockpulse_role() = 'live');

create policy engine_events_live_select
on public.engine_events for select
to authenticated
using (public.stockpulse_role() = 'live');

create policy engine_heartbeats_live_all
on public.engine_heartbeats for all
to authenticated
using (public.stockpulse_role() = 'live')
with check (public.stockpulse_role() = 'live');

create view public.dashboard_deployments
with (security_barrier = true)
as
select
  d.id,
  d.environment,
  d.status,
  d.activated_at,
  sv.run_id,
  sv.schema_version,
  sv.code_version,
  sv.market_data_mode
from public.deployments d
join public.strategy_versions sv on sv.id = d.strategy_version_id
where public.stockpulse_role() = 'dashboard';

create view public.dashboard_orders
with (security_barrier = true)
as
select
  id,
  deployment_id,
  environment,
  broker,
  broker_order_id,
  symbol,
  side,
  quantity,
  status,
  filled_quantity,
  average_fill_price,
  submitted_at,
  updated_at
from public.orders
where public.stockpulse_role() = 'dashboard';

create view public.dashboard_positions
with (security_barrier = true)
as
select
  id,
  deployment_id,
  environment,
  broker,
  broker_position_id,
  symbol,
  quantity,
  average_price,
  status,
  reconciled_at
from public.positions
where public.stockpulse_role() = 'dashboard';

create view public.dashboard_engine_status
with (security_barrier = true)
as
select
  h.engine_id,
  h.deployment_id,
  h.environment,
  h.state,
  h.broker,
  h.details,
  h.heartbeat_at,
  e.event_type as last_event_type,
  e.to_state as last_event_state,
  e.error_code as last_error_code,
  e.message as last_event_message,
  e.created_at as last_event_at
from public.engine_heartbeats h
left join lateral (
  select *
  from public.engine_events candidate
  where candidate.engine_id = h.engine_id
  order by candidate.created_at desc
  limit 1
) e on true
where public.stockpulse_role() = 'dashboard';

revoke all on all tables in schema public from anon, authenticated;
revoke all on all functions in schema public from anon, authenticated;

grant usage on schema public to authenticated;
grant select on public.strategy_versions to authenticated;
grant insert (
  run_id,
  artifact_path,
  sha256,
  schema_version,
  code_version,
  market_data_mode,
  research_gate_passed,
  validation_result
) on public.strategy_versions to authenticated;
grant select on public.deployments, public.deployment_history to authenticated;
grant select on public.orders, public.fills, public.positions to authenticated;
grant select, insert on public.engine_events to authenticated;
grant select, insert, update on public.engine_heartbeats to authenticated;
grant select on
  public.dashboard_deployments,
  public.dashboard_orders,
  public.dashboard_positions,
  public.dashboard_engine_status
to authenticated;

grant execute on function public.stockpulse_role() to authenticated;
grant execute on function public.stockpulse_actor() to authenticated;
grant execute on function public.approve_strategy_version(
  uuid,
  public.stockpulse_approval_status,
  text
) to authenticated;
grant execute on function public.create_deployment(
  public.stockpulse_environment,
  uuid,
  text
) to authenticated;
grant execute on function public.activate_deployment(uuid, text) to authenticated;
grant execute on function public.rollback_deployment(
  public.stockpulse_environment,
  uuid,
  text,
  text
) to authenticated;
grant execute on function public.reconcile_order_state(
  uuid,
  text,
  text,
  text,
  text,
  text,
  text,
  numeric,
  numeric,
  text,
  numeric,
  numeric,
  text,
  timestamptz,
  timestamptz
) to authenticated;
grant execute on function public.reconcile_position_state(
  uuid,
  text,
  text,
  text,
  text,
  numeric,
  numeric,
  timestamptz
) to authenticated;

comment on table public.strategy_versions is
  'Research run과 운영 승인을 분리한 불변 strategy artifact 메타데이터';
comment on table public.deployments is
  '환경별 배포 상태와 이전 배포 연결을 보존하는 운영 원장';
comment on table public.engine_events is
  'FSM 전이와 오류만 저장하며 일반 debug 로그는 저장하지 않음';

commit;
