begin;

create or replace function public.stockpulse_role()
returns text
language sql
stable
set search_path = ''
as $$
  select coalesce(
    nullif(auth.jwt() ->> 'stockpulse_role', ''),
    nullif(auth.jwt() -> 'app_metadata' ->> 'stockpulse_role', ''),
    ''
  );
$$;

comment on function public.stockpulse_role() is
  '직접 발급한 legacy claim 또는 Supabase Auth app_metadata에서 StockPulse 역할을 읽음';

commit;
