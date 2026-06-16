begin;

set local role authenticated;
select set_config(
  'request.jwt.claims',
  '{"stockpulse_role":"research","sub":"research-test"}',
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
values
  (
    'simulation-run',
    'strategies/simulation-run/strategy.json',
    repeat('1', 64),
    '3.0.0',
    '0.7.0',
    'simulation',
    false,
    '{"status":"failed"}'
  ),
  (
    'live-run-a',
    'strategies/live-run-a/strategy.json',
    repeat('2', 64),
    '3.0.0',
    '0.7.0',
    'live',
    true,
    '{"status":"passed"}'
  ),
  (
    'live-run-b',
    'strategies/live-run-b/strategy.json',
    repeat('3', 64),
    '3.0.0',
    '0.7.0',
    'live',
    true,
    '{"status":"passed"}'
  );

do $$
begin
  begin
    perform public.create_deployment(
      'paper',
      (select id from public.strategy_versions where run_id = 'simulation-run'),
      'research must not deploy'
    );
    raise exception 'research role unexpectedly changed deployment';
  exception
    when others then
      if sqlerrm = 'research role unexpectedly changed deployment' then
        raise;
      end if;
  end;
end;
$$;

reset role;
set local role authenticated;
select set_config(
  'request.jwt.claims',
  '{"stockpulse_role":"approval","sub":"approval-test"}',
  true
);

select public.create_deployment(
  'production',
  (select id from public.strategy_versions where run_id = 'simulation-run'),
  'unapproved production rejection test'
);

do $$
begin
  begin
    perform public.activate_deployment(
      (
        select id from public.deployments
        where reason = 'unapproved production rejection test'
      ),
      'approval-test'
    );
    raise exception 'unapproved production deployment unexpectedly activated';
  exception
    when others then
      if sqlerrm = 'unapproved production deployment unexpectedly activated' then
        raise;
      end if;
  end;
end;
$$;

select public.approve_strategy_version(
  (select id from public.strategy_versions where run_id = 'simulation-run'),
  'approved',
  'approval-test'
);

do $$
begin
  begin
    perform public.activate_deployment(
      (
        select id from public.deployments
        where reason = 'unapproved production rejection test'
      ),
      'approval-test'
    );
    raise exception 'simulation strategy unexpectedly activated in production';
  exception
    when others then
      if sqlerrm = 'simulation strategy unexpectedly activated in production' then
        raise;
      end if;
  end;
end;
$$;

select public.approve_strategy_version(
  (select id from public.strategy_versions where run_id = 'live-run-a'),
  'approved',
  'approval-test'
);
select public.approve_strategy_version(
  (select id from public.strategy_versions where run_id = 'live-run-b'),
  'approved',
  'approval-test'
);

select public.create_deployment(
  'paper',
  (select id from public.strategy_versions where run_id = 'live-run-a'),
  'paper deployment a'
);
select public.activate_deployment(
  (select id from public.deployments where reason = 'paper deployment a'),
  'approval-test'
);
select public.create_deployment(
  'paper',
  (select id from public.strategy_versions where run_id = 'live-run-b'),
  'paper deployment b'
);
select public.activate_deployment(
  (select id from public.deployments where reason = 'paper deployment b'),
  'approval-test'
);

do $$
begin
  if (
    select count(*) from public.deployments
    where environment = 'paper' and status = 'active'
  ) <> 1 then
    raise exception 'environment has more than one active deployment';
  end if;
end;
$$;

reset role;
do $$
begin
  begin
    insert into public.deployments (
      environment,
      strategy_version_id,
      status,
      reason,
      activated_by,
      activated_at
    )
    values (
      'paper',
      (select id from public.strategy_versions where run_id = 'live-run-a'),
      'active',
      'duplicate active constraint test',
      'constraint-test',
      now()
    );
    raise exception 'duplicate active deployment unexpectedly inserted';
  exception
    when unique_violation then
      null;
  end;
end;
$$;

set local role authenticated;
select set_config(
  'request.jwt.claims',
  '{"stockpulse_role":"approval","sub":"approval-test"}',
  true
);

select public.rollback_deployment(
  'paper',
  (select id from public.deployments where reason = 'paper deployment a'),
  'rollback to a',
  'approval-test'
);

do $$
begin
  if (
    select sv.run_id
    from public.deployments d
    join public.strategy_versions sv on sv.id = d.strategy_version_id
    where d.environment = 'paper' and d.status = 'active'
  ) <> 'live-run-a' then
    raise exception 'rollback did not restore the requested strategy';
  end if;
  if (
    select count(*) from public.deployment_history
  ) < 5 then
    raise exception 'deployment history was not preserved';
  end if;
end;
$$;

do $$
begin
  begin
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
      status,
      submitted_at,
      updated_at
    )
    values (
      (select id from public.deployments where status = 'active' and environment = 'paper'),
      'paper',
      'test',
      'forbidden',
      'forbidden',
      '005930',
      'buy',
      'market',
      1,
      'submitted',
      now(),
      now()
    );
    raise exception 'approval role unexpectedly wrote an order';
  exception
    when others then
      if sqlerrm = 'approval role unexpectedly wrote an order' then
        raise;
      end if;
  end;
end;
$$;

reset role;
set local role authenticated;
select set_config(
  'request.jwt.claims',
  '{"stockpulse_role":"live","sub":"live-test"}',
  true
);

do $$
begin
  if (
    select count(*) from public.deployments
  ) <> 1 then
    raise exception 'live role can read non-active deployments';
  end if;
  if (
    select count(*) from public.strategy_versions
  ) <> 1 then
    raise exception 'live role can read non-active strategy versions';
  end if;
end;
$$;

do $$
begin
  begin
    perform public.approve_strategy_version(
      (select id from public.strategy_versions where run_id = 'live-run-a'),
      'approved',
      'live-test'
    );
    raise exception 'live role unexpectedly approved a strategy';
  exception
    when others then
      if sqlerrm = 'live role unexpectedly approved a strategy' then
        raise;
      end if;
  end;
end;
$$;

select public.reconcile_order_state(
  (select id from public.deployments where status = 'active' and environment = 'paper'),
  'KISPaperBroker',
  'BROKER-1',
  'order-key-1',
  '005930',
  'buy',
  'market',
  10,
  null,
  'partially_filled',
  4,
  70000,
  null,
  now(),
  now()
);
select public.reconcile_order_state(
  (select id from public.deployments where status = 'active' and environment = 'paper'),
  'KISPaperBroker',
  'BROKER-1',
  'order-key-1',
  '005930',
  'buy',
  'market',
  10,
  null,
  'filled',
  10,
  70100,
  null,
  now(),
  now()
);
select public.reconcile_position_state(
  (select id from public.deployments where status = 'active' and environment = 'paper'),
  'KISPaperBroker',
  'KISPaperBroker:005930',
  'position-key-1',
  '005930',
  10,
  70100,
  now()
);

do $$
begin
  if (
    select count(*) from public.orders where idempotency_key = 'order-key-1'
  ) <> 1 then
    raise exception 'order idempotency constraint failed';
  end if;
  if (
    select filled_quantity from public.orders where idempotency_key = 'order-key-1'
  ) <> 10 then
    raise exception 'order reconciliation update failed';
  end if;
  if (
    select sum(quantity) from public.fills
    where order_id = (
      select id from public.orders where idempotency_key = 'order-key-1'
    )
  ) <> 10 then
    raise exception 'fill reconciliation delta failed';
  end if;
  if (
    select quantity from public.positions
    where broker = 'KISPaperBroker' and symbol = '005930'
  ) <> 10 then
    raise exception 'position reconciliation update failed';
  end if;
end;
$$;

do $$
begin
  begin
    insert into public.engine_events (
      deployment_id,
      engine_id,
      symbol,
      event_type,
      message
    )
    values (
      (select id from public.deployments where status = 'active' and environment = 'paper'),
      'test-engine',
      '005930',
      'debug',
      'debug logs must not be stored'
    );
    raise exception 'debug event unexpectedly stored';
  exception
    when others then
      if sqlerrm = 'debug event unexpectedly stored' then
        raise;
      end if;
  end;
end;
$$;

reset role;
set local role authenticated;
select set_config(
  'request.jwt.claims',
  '{"stockpulse_role":"dashboard","sub":"dashboard-test"}',
  true
);

do $$
begin
  if (select count(*) from public.orders) <> 0 then
    raise exception 'dashboard read a base table through RLS';
  end if;
  if (select count(*) from public.dashboard_orders) <> 1 then
    raise exception 'dashboard view did not expose the order';
  end if;
  begin
    delete from public.orders;
    raise exception 'dashboard unexpectedly changed an order';
  exception
    when others then
      if sqlerrm = 'dashboard unexpectedly changed an order' then
        raise;
      end if;
  end;
end;
$$;

reset role;
rollback;
