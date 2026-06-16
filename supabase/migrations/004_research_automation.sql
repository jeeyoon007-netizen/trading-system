begin;

create table public.research_automation_runs (
  id uuid primary key default gen_random_uuid(),
  business_date date not null,
  status text not null check (status in ('running', 'success', 'failed')),
  symbol_count integer not null default 0 check (symbol_count >= 0),
  qa_pass boolean,
  research_run_id text,
  champion_promoted boolean not null default false,
  paper_deployment_id uuid references public.deployments(id),
  error_code text,
  error_message text,
  started_at timestamptz not null default now(),
  finished_at timestamptz,
  created_by text not null default public.stockpulse_actor()
);

create table public.data_quality_reports (
  id uuid primary key default gen_random_uuid(),
  automation_run_id uuid not null
    references public.research_automation_runs(id) on delete cascade,
  business_date date not null,
  code_mismatch_rate numeric not null check (
    code_mismatch_rate >= 0 and code_mismatch_rate <= 1
  ),
  max_supply_error_rate numeric not null check (max_supply_error_rate >= 0),
  missing_symbols text[] not null default '{}',
  input_coverage_rate numeric not null check (
    input_coverage_rate >= 0 and input_coverage_rate <= 1
  ),
  missing_input_symbols text[] not null default '{}',
  qa_pass boolean not null,
  manifest_path text not null,
  manifest_sha256 text not null check (manifest_sha256 ~ '^[0-9a-f]{64}$'),
  created_at timestamptz not null default now()
);

alter table public.research_automation_runs enable row level security;
alter table public.data_quality_reports enable row level security;

create policy research_automation_runs_research_insert
on public.research_automation_runs for insert
to authenticated
with check (public.stockpulse_role() = 'research');

create policy research_automation_runs_research_select
on public.research_automation_runs for select
to authenticated
using (public.stockpulse_role() in ('research', 'approval'));

create policy research_automation_runs_research_update
on public.research_automation_runs for update
to authenticated
using (public.stockpulse_role() = 'research')
with check (public.stockpulse_role() = 'research');

create policy data_quality_reports_research_insert
on public.data_quality_reports for insert
to authenticated
with check (public.stockpulse_role() = 'research');

create policy data_quality_reports_internal_select
on public.data_quality_reports for select
to authenticated
using (public.stockpulse_role() in ('research', 'approval'));

grant select, insert, update on public.research_automation_runs
to authenticated;
grant select, insert on public.data_quality_reports
to authenticated;

comment on table public.research_automation_runs is
  '일간 수집, QA, Research, Paper Champion 전환 결과';
comment on table public.data_quality_reports is
  'KRX 확정치와 KIS 모의 수급 데이터의 교차 검증 결과';

commit;
