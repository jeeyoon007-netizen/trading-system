begin;

set local role authenticated;
select set_config(
  'request.jwt.claims',
  '{"app_metadata":{"stockpulse_role":"dashboard"},"sub":"dashboard-auth-test"}',
  true
);

do $$
begin
  if public.stockpulse_role() <> 'dashboard' then
    raise exception 'app_metadata stockpulse_role was not resolved';
  end if;
end;
$$;

select set_config(
  'request.jwt.claims',
  '{"stockpulse_role":"live","app_metadata":{"stockpulse_role":"dashboard"}}',
  true
);

do $$
begin
  if public.stockpulse_role() <> 'live' then
    raise exception 'legacy top-level role must take precedence during migration';
  end if;
end;
$$;

rollback;
