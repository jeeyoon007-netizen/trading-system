begin;

set local role authenticated;
select set_config(
  'request.jwt.claims',
  '{"stockpulse_role":"research","sub":"research-automation-test"}',
  true
);

insert into public.research_automation_runs (
  business_date,
  status,
  symbol_count
) values (
  date '2026-06-12',
  'running',
  30
);

insert into public.data_quality_reports (
  automation_run_id,
  business_date,
  code_mismatch_rate,
  max_supply_error_rate,
  missing_symbols,
  input_coverage_rate,
  missing_input_symbols,
  qa_pass,
  manifest_path,
  manifest_sha256
) values (
  (select id from public.research_automation_runs limit 1),
  date '2026-06-12',
  0,
  0.004,
  '{}',
  1,
  '{}',
  true,
  'paper/datasets/features/2026-06-12.manifest.json',
  repeat('a', 64)
);

do $$
begin
  if (
    select count(*) from public.data_quality_reports where qa_pass
  ) <> 1 then
    raise exception 'research role could not store QA report';
  end if;
end;
$$;

reset role;
set local role authenticated;
select set_config(
  'request.jwt.claims',
  '{"stockpulse_role":"dashboard","sub":"dashboard-automation-test"}',
  true
);

do $$
begin
  if exists (select 1 from public.research_automation_runs) then
    raise exception 'dashboard role unexpectedly read automation runs';
  end if;
  if exists (select 1 from public.data_quality_reports) then
    raise exception 'dashboard role unexpectedly read QA reports';
  end if;
end;
$$;

rollback;
