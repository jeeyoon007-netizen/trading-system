create table if not exists public.kis_ohlcv (
  stock_code text not null
    check (stock_code ~ '^[0-9]{6}$'),
  timeframe_minutes smallint not null
    check (timeframe_minutes > 0),
  bar_time timestamp without time zone not null,
  open numeric(18, 4) not null
    check (open > 0),
  high numeric(18, 4) not null
    check (high > 0),
  low numeric(18, 4) not null
    check (low > 0),
  close numeric(18, 4) not null
    check (close > 0),
  volume bigint not null
    check (volume >= 0),
  source text not null default 'KIS_OPEN_API',
  environment text not null
    check (environment in ('real', 'demo')),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (stock_code, timeframe_minutes, bar_time),
  check (low <= open and open <= high),
  check (low <= close and close <= high)
);

comment on column public.kis_ohlcv.bar_time is
  'Asia/Seoul 기준 시장 시각을 보존하는 timezone-naive timestamp';

create index if not exists kis_ohlcv_bar_time_idx
  on public.kis_ohlcv (bar_time desc);

alter table public.kis_ohlcv enable row level security;

revoke all on table public.kis_ohlcv from anon, authenticated;
grant select, insert, update on table public.kis_ohlcv to service_role;
