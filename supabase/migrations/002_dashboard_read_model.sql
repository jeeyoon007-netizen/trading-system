begin;

drop view if exists public.dashboard_engine_status;
drop view if exists public.dashboard_positions;
drop view if exists public.dashboard_orders;
drop view if exists public.dashboard_deployments;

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
  order_type,
  quantity,
  limit_price,
  status,
  filled_quantity,
  average_fill_price,
  rejection_reason,
  submitted_at,
  updated_at
from public.orders
where public.stockpulse_role() = 'dashboard';

create view public.dashboard_fills
with (security_barrier = true)
as
select
  id,
  order_id,
  deployment_id,
  environment,
  broker,
  symbol,
  side,
  quantity,
  price,
  filled_at
from public.fills
where public.stockpulse_role() = 'dashboard';

create view public.dashboard_positions
with (security_barrier = true)
as
select
  id,
  deployment_id,
  environment,
  broker,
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
  nullif(h.details ->> 'symbol', '') as symbol,
  nullif(h.details ->> 'strategy_run_id', '') as strategy_run_id,
  case
    when jsonb_typeof(h.details -> 'last_price') = 'number'
      then (h.details ->> 'last_price')::numeric
    else null
  end as last_price,
  h.heartbeat_at,
  e.event_type as last_event_type,
  e.to_state as last_event_state,
  e.error_code as last_error_code,
  e.message as last_event_message,
  e.created_at as last_event_at
from public.engine_heartbeats h
left join lateral (
  select
    candidate.event_type,
    candidate.to_state,
    candidate.error_code,
    candidate.message,
    candidate.created_at
  from public.engine_events candidate
  where candidate.engine_id = h.engine_id
  order by candidate.created_at desc
  limit 1
) e on true
where public.stockpulse_role() = 'dashboard';

create view public.dashboard_engine_events
with (security_barrier = true)
as
select
  e.id,
  e.deployment_id,
  d.environment,
  e.engine_id,
  e.symbol,
  e.event_type,
  e.from_state,
  e.to_state,
  e.error_code,
  e.message,
  e.created_at
from public.engine_events e
join public.deployments d on d.id = e.deployment_id
where public.stockpulse_role() = 'dashboard';

revoke all on
  public.dashboard_deployments,
  public.dashboard_orders,
  public.dashboard_fills,
  public.dashboard_positions,
  public.dashboard_engine_status,
  public.dashboard_engine_events
from anon, authenticated;

grant select on
  public.dashboard_deployments,
  public.dashboard_orders,
  public.dashboard_fills,
  public.dashboard_positions,
  public.dashboard_engine_status,
  public.dashboard_engine_events
to authenticated;

comment on view public.dashboard_engine_status is
  'heartbeat에서 symbol, strategy_run_id, last_price만 노출하고 raw details는 숨김';
comment on view public.dashboard_engine_events is
  'FSM 전이와 오류의 안전한 열만 노출하고 raw payload는 숨김';

commit;
