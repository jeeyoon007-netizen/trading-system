begin;

-- 1. strategy_audits 테이블 생성
create table public.strategy_audits (
  id uuid primary key default gen_random_uuid(),
  automation_run_id uuid references public.research_automation_runs(id) on delete set null,
  strategy_name text not null,
  parameter_mfi_period integer,
  parameter_stop_loss numeric,
  profit_factor numeric,
  sharpe_ratio numeric,
  max_drawdown numeric,
  trade_count integer,
  robustness_score numeric,
  composite_score numeric,
  status text not null check (status in ('pass', 'warning', 'fail')),
  stability_map_html_path text,
  audit_report_md_path text,
  created_at timestamptz not null default now()
);

-- 2. RLS 활성화 및 권한 설정
alter table public.strategy_audits enable row level security;

create policy strategy_audits_research_insert
on public.strategy_audits for insert
to authenticated
with check (public.stockpulse_role() = 'research');

create policy strategy_audits_research_update
on public.strategy_audits for update
to authenticated
using (public.stockpulse_role() = 'research')
with check (public.stockpulse_role() = 'research');

create policy strategy_audits_internal_select
on public.strategy_audits for select
to authenticated
using (public.stockpulse_role() in ('research', 'approval', 'dashboard'));

grant select, insert, update on public.strategy_audits to authenticated;

-- 3. 대시보드 뷰 생성
create view public.dashboard_strategy_audits
with (security_barrier = true)
as
select
  id,
  automation_run_id,
  strategy_name,
  parameter_mfi_period,
  parameter_stop_loss,
  profit_factor,
  sharpe_ratio,
  max_drawdown,
  trade_count,
  robustness_score,
  composite_score,
  status,
  stability_map_html_path,
  audit_report_md_path,
  created_at
from public.strategy_audits
where public.stockpulse_role() = 'dashboard';

revoke all on public.dashboard_strategy_audits from anon, authenticated;
grant select on public.dashboard_strategy_audits to authenticated;

-- 4. Storage Bucket 생성 및 정책
insert into storage.buckets (id, name, public)
values ('stability-maps', 'stability-maps', true)
on conflict (id) do nothing;

create policy "Public Access to stability-maps"
on storage.objects for select
to public
using ( bucket_id = 'stability-maps' );

create policy "Research Insert Access to stability-maps"
on storage.objects for insert
to authenticated
with check ( bucket_id = 'stability-maps' and public.stockpulse_role() = 'research' );

create policy "Research Update Access to stability-maps"
on storage.objects for update
to authenticated
using ( bucket_id = 'stability-maps' and public.stockpulse_role() = 'research' )
with check ( bucket_id = 'stability-maps' and public.stockpulse_role() = 'research' );

commit;
