begin;

set local role authenticated;
select set_config(
  'request.jwt.claims',
  '{"stockpulse_role":"research","sub":"dashboard-read-model-research"}',
  true
);

insert into public.strategy_versions (
  run_id,
  artifact_path,
  sha256,
  schema_version,
  code_version,
  market_data_mode,
  research_gate_passed,
  validation_result
)
values (
  'dashboard-read-model-run',
  'strategies/dashboard-read-model-run/strategy.json',
  repeat('4', 64),
  '3.0.0',
  '0.9.0',
  'live',
  true,
  '{"status":"passed"}'
);

reset role;
set local role authenticated;
select set_config(
  'request.jwt.claims',
  '{"stockpulse_role":"approval","sub":"dashboard-read-model-approval"}',
  true
);

select public.create_deployment(
  'paper',
  (
    select id from public.strategy_versions
    where run_id = 'dashboard-read-model-run'
  ),
  'dashboard read model test'
);
select public.activate_deployment(
  (
    select id from public.deployments
    where reason = 'dashboard read model test'
  ),
  'dashboard-read-model-approval'
);

reset role;
set local role authenticated;
select set_config(
  'request.jwt.claims',
  '{"stockpulse_role":"live","sub":"dashboard-read-model-live"}',
  true
);

select public.reconcile_order_state(
  (
    select id from public.deployments
    where reason = 'dashboard read model test'
  ),
  'KISPaperBroker',
  'DASHBOARD-REJECTED-1',
  'dashboard-rejected-key',
  '005930',
  'buy',
  'market',
  1,
  null,
  'rejected',
  0,
  null,
  'paper broker rejected the order',
  now(),
  now()
);

insert into public.engine_heartbeats (
  engine_id,
  deployment_id,
  environment,
  state,
  broker,
  details,
  heartbeat_at
)
values (
  'dashboard-engine',
  (
    select id from public.deployments
    where reason = 'dashboard read model test'
  ),
  'paper',
  'ERROR',
  'KISPaperBroker',
  jsonb_build_object(
    'symbol', '005930',
    'strategy_run_id', 'dashboard-read-model-run',
    'last_price', 72000,
    'raw_payload', jsonb_build_object('account', 'must-not-leak')
  ),
  now()
);

insert into public.engine_events (
  deployment_id,
  engine_id,
  symbol,
  event_type,
  from_state,
  to_state,
  error_code,
  message,
  payload
)
values (
  (
    select id from public.deployments
    where reason = 'dashboard read model test'
  ),
  'dashboard-engine',
  '005930',
  'error',
  'ORDER_SUBMITTED',
  'ERROR',
  'reconciliation_failure',
  'broker state mismatch',
  '{"raw_account":"must-not-leak"}'
);

reset role;
set local role authenticated;
select set_config(
  'request.jwt.claims',
  '{"stockpulse_role":"dashboard","sub":"dashboard-read-model-dashboard"}',
  true
);

do $$
begin
  if (
    select rejection_reason
    from public.dashboard_orders
    where broker_order_id = 'DASHBOARD-REJECTED-1'
  ) <> 'paper broker rejected the order' then
    raise exception 'rejected order reason was not exposed';
  end if;

  if (
    select last_price
    from public.dashboard_engine_status
    where engine_id = 'dashboard-engine'
  ) <> 72000 then
    raise exception 'safe heartbeat last_price was not exposed';
  end if;

  if (
    select error_code
    from public.dashboard_engine_events
    where engine_id = 'dashboard-engine'
  ) <> 'reconciliation_failure' then
    raise exception 'reconciliation failure was not exposed';
  end if;

  if exists (
    select 1
    from information_schema.columns
    where table_schema = 'public'
      and table_name = 'dashboard_engine_status'
      and column_name = 'details'
  ) then
    raise exception 'raw heartbeat details were exposed';
  end if;

  if exists (
    select 1
    from information_schema.columns
    where table_schema = 'public'
      and table_name = 'dashboard_engine_events'
      and column_name = 'payload'
  ) then
    raise exception 'raw event payload was exposed';
  end if;

  begin
    update public.orders
    set status = 'cancelled'
    where broker_order_id = 'DASHBOARD-REJECTED-1';
    raise exception 'dashboard role unexpectedly changed an order';
  exception
    when others then
      if sqlerrm = 'dashboard role unexpectedly changed an order' then
        raise;
      end if;
  end;

  begin
    perform public.reconcile_position_state(
      (
        select id from public.dashboard_deployments
        where status = 'active'
      ),
      'KISPaperBroker',
      'forbidden-position',
      'forbidden-position',
      '005930',
      1,
      70000,
      now()
    );
    raise exception 'dashboard role unexpectedly called a write RPC';
  exception
    when others then
      if sqlerrm = 'dashboard role unexpectedly called a write RPC' then
        raise;
      end if;
  end;
end;
$$;

reset role;
rollback;
