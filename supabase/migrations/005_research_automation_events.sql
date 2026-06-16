begin;

create table public.research_automation_events (
  id bigint generated always as identity primary key,
  automation_run_id uuid not null
    references public.research_automation_runs(id) on delete cascade,
  event_type text not null check (
    event_type in ('alert_failure', 'qa_warning', 'automation_warning')
  ),
  severity text not null check (severity in ('info', 'warning', 'error')),
  message text not null,
  details jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

alter table public.research_automation_events enable row level security;

create policy research_automation_events_research_insert
on public.research_automation_events for insert
to authenticated
with check (public.stockpulse_role() = 'research');

create policy research_automation_events_internal_select
on public.research_automation_events for select
to authenticated
using (public.stockpulse_role() in ('research', 'approval'));

grant select, insert on public.research_automation_events to authenticated;

comment on table public.research_automation_events is
  '일간 연구 자동화의 비치명 경고와 알림 실패 기록';

commit;
