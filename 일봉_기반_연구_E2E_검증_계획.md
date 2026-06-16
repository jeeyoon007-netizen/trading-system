# 일봉 기반 연구 및 E2E 검증 계획

## 1. 결론

1분봉 데이터가 충분히 누적되기 전까지는 KIS API로 확보 가능한 일봉, 현재가,
거래대금 순위, 투자자 수급, 계좌·주문 데이터를 사용해 연구를 진행한다.
운영 검증은 전략 성과만 보지 않고 다음 전체 파이프라인을 검증 대상으로 둔다.

```text
KIS API
↓
데이터 수집
↓
데이터 저장
↓
전략 실행
↓
종목 선별
↓
매수 신호 생성
↓
주문 전송
↓
체결 확인
↓
포지션 관리
↓
성과 분석
↓
대시보드 반영
↓
카카오톡 알림 발송
↓
로그 저장
```

현재 시스템 기준의 실행 원칙은 다음과 같다.

- `research_mcp_server`는 연구 전용으로 사용한다.
- 주문, 체결, 포지션 검증은 `research/live_engine`의 Paper Live Engine과
  KIS 모의투자 adapter로 수행한다.
- 데이터 수집은 기존 `data-harvester`를 유지하되, 단기 연구용 일봉 수집
  adapter를 추가하거나 KIS MCP 예제 코드를 참조해 `inquire_daily_itemchartprice`
  경로를 붙인다.
- 실거래 배포는 이번 범위가 아니다. 모든 주문 검증은 KIS 모의투자와
  `paper` environment로 제한한다.

## 2. 근거

### 현재 구축 상태

- `data-harvester`는 KIS 모의투자 당일 1분봉을 수집하고 raw Parquet,
  15분봉 canonical, manifest, quarantine을 저장한다.
- `research`는 백테스트, WFO, Monte Carlo, 실패 분석, Research gate를 제공한다.
- `mcp/research_mcp_server`는 `run_backtest`, `run_wfo`, `run_pipeline`,
  `run_optuna`, `run_montecarlo`, `compare_strategy`, `get_project_state`,
  `run_research_experiment`를 제공한다.
- `research/live_engine`는 FakeBroker와 KIS 모의투자 broker adapter,
  FSM 기반 주문·체결·포지션 동기화, heartbeat, 운영 저장소 계약을 제공한다.
- `supabase` migration은 `strategy_versions`, `deployments`, `orders`,
  `fills`, `positions`, `engine_events`, `engine_heartbeats`,
  `dashboard_*` view를 제공한다.
- `dashboard`는 서버에서 Supabase `dashboard_*` view만 읽는 읽기 전용 Next.js
  앱이다.
- `research/orchestrator`는 KIS 수급, KRX 교차 검증, R2 archive, Research 실행,
  Paper Champion 승격, Kakao 알림의 뼈대를 갖고 있다.

### KIS API 범위 내 확보 가능한 데이터

| 용도 | KIS API | function_name | 현재 활용 상태 |
|---|---|---|---|
| 일봉 OHLCV | 국내주식기간별시세(일/주/월/년) | `inquire_daily_itemchartprice` | 단기 연구용으로 추가 필요 |
| 일자별 현재가 | 주식현재가 일자별 | `inquire_daily_price` | 보조 일봉 검증 후보 |
| 현재가·기본 지표 | 주식현재가 시세 | `inquire_price` | PER, PBR, 시가총액 등 universe filter 후보 |
| 당일 분봉 | 주식당일분봉조회 | `inquire_time_itemchartprice` | `data-harvester`에 구현됨 |
| 거래대금·거래량 순위 | 거래량순위 | `volume_rank` | `UniverseSelector`에 구현됨 |
| 등락률 순위 | 국내주식 등락률 순위 | `fluctuation` | 단기 universe 후보 |
| 시가총액 순위 | 국내주식 시가총액 상위 | `market_cap` | 유동성·대형주 filter 후보 |
| 종목 기본 정보 | 주식기본조회 | `search_stock_info` | ETF, 관리종목, 거래정지 제외 후보 |
| 투자자 수급 | 종목별 투자자매매동향(일별) | `investor_trade_by_stock_daily` | `orchestrator` 수급 검증 축과 연결 |
| 시장별 투자자 수급 | 시장별 투자자매매동향(일별) | `inquire_investor_daily_by_market` | 시장 위험 veto 후보 |
| 프로그램 매매 | 프로그램매매 종합현황(일별) | `comp_program_trade_daily` | 시장 환경 feature 후보 |
| 주문 전송 | 주식주문(현금) | `order_cash` | `KISPaperBroker.submit_order`에 구현됨 |
| 주문 정정·취소 | 주식주문(정정취소) | `order_rvsecncl` | `KISPaperBroker.cancel_order`에 구현됨 |
| 주문·체결 확인 | 주식일별주문체결조회 | `inquire_daily_ccld` | `KISPaperBroker.get_order`에 구현됨 |
| 잔고 확인 | 주식잔고조회 | `inquire_balance` | `KISPaperBroker.get_position`에 구현됨 |
| 기간 손익 | 기간별매매손익현황조회 | `inquire_period_trade_profit` | 사후 검증 후보 |
| 실시간 체결 통보 | 국내주식 실시간체결통보 | `ccnl_notice` | 장기 확장 후보 |

## 3. 구현 방법

### 최소 데이터셋 설계

단기 연구 최소 단위는 `stock_daily_bars`이다.

| 필드 | 설명 | 필수 여부 |
|---|---|---|
| `symbol` | 6자리 종목코드 | 필수 |
| `date` | KST 거래일 | 필수 |
| `open` | 시가 | 필수 |
| `high` | 고가 | 필수 |
| `low` | 저가 | 필수 |
| `close` | 종가 | 필수 |
| `volume` | 거래량 | 필수 |
| `trade_value` | 거래대금 | 권장 |
| `source` | `KIS_DAILY_ITEMCHARTPRICE` | 필수 |
| `adjustment` | 수정주가 적용 여부 | 필수 |
| `fetched_at` | 수집 시각 | 필수 |
| `raw_hash` | 원본 응답 또는 정규화 row hash | 필수 |
| `run_id` | 수집 실행 ID | 필수 |

보조 데이터셋은 다음 순서로 확장한다.

1. `stock_universe_daily`: 거래대금 순위, 시가총액 순위, 종목 기본 정보,
   거래정지·관리종목 제외 flag.
2. `stock_supply_daily`: 외국인, 기관, 개인 순매수 금액과 수량.
3. `market_context_daily`: KOSPI/KOSDAQ 일봉, 시장별 투자자 수급,
   프로그램 매매, 신용잔고.
4. `execution_ledger`: 주문, 체결, 포지션, heartbeat, engine event.
5. `research_artifacts`: strategy, manifest, validation summary, score.

저장 위치는 기존 계약을 따른다.

```text
data/harvest/raw/{symbol}/1d/{YYYY}.parquet
research/data/kis_daily/{symbol}/1d.parquet
data/harvest/manifests/{run_id}.json
data/harvest/quarantine/{run_id}/{symbol}/reason.json
research/outputs/runs/{run_id}/
```

`research`가 현재 `OHLCVBar` 스키마로 15분봉과 일봉을 모두 표현할 수 있으므로
일봉 연구 profile은 `timeframe=1d`, `annualization_periods=252`,
`max_holding_bars`를 거래일 기준으로 조정한다.

### 일봉 기반 전략 후보

1. 추세 추종 돌파
   - universe: 거래대금 상위 30개, 관리종목 제외.
   - 진입: 종가가 20일 신고가 돌파, 거래량이 20일 평균의 1.5배 이상.
   - 청산: ATR 기반 손절, 10일 이동평균 이탈, 최대 보유 20거래일.
   - 장점: 일봉만으로 연구 가능하며 체결 가정이 단순하다.

2. 눌림목 반등
   - universe: 60일 이동평균 상승, 최근 20일 수익률 양수.
   - 진입: 종가가 20일 이동평균 위에서 5일 이동평균 회복, MFI 과매도 탈출.
   - 청산: 전고점 부근 익절, ATR 손절, 최대 보유 10거래일.
   - 장점: 현 Research의 MFI, MA, ATR 구조와 잘 맞는다.

3. 수급 동행 모멘텀
   - universe: 거래대금 상위, 외국인 또는 기관 3일 누적 순매수 양수.
   - 진입: 5일 수익률 상위권이면서 당일 거래대금 증가.
   - 청산: 수급 반전, 5일 이동평균 이탈, ATR 손절.
   - 장점: `investor_trade_by_stock_daily`와 KRX 교차 검증을 활용할 수 있다.

4. 시장 위험 veto형 상대강도
   - universe: KOSPI/KOSDAQ 대비 20일 상대강도 상위.
   - 진입: 시장 risk score가 기준 이하이고 개별 종목 상대강도 유지.
   - 청산: 시장 risk score 급등, 상대강도 하락, ATR 손절.
   - 장점: 기존 `MarketAnalysisConfig`의 veto 구조를 일봉으로 재사용한다.

우선순위는 `추세 추종 돌파 -> 눌림목 반등 -> 수급 동행 모멘텀 -> 시장 위험 veto`이다.
첫 두 전략은 OHLCV만으로 시작할 수 있고, 뒤 두 전략은 수급 데이터 품질이
확인된 뒤 붙인다.

### 백테스트 프레임워크 설계

백테스트는 기존 `research/core/backtest.py`와 schema를 유지하되 일봉 profile을
추가한다.

핵심 계약은 다음과 같다.

- 신호 생성 시점: D일 종가 확정 후.
- 주문 가정: D+1일 시가 또는 제한가 체결 가정.
- 수수료: `commission_rate`.
- 거래세: 매도 시 `sell_tax_rate`.
- 미끄러짐: `slippage_bps`.
- 포지션 크기: 총자산의 `max_position_size_ratio`, 정수 주식.
- 금지: short selling, fractional shares.
- 데이터 누수 차단: D일 종가로 만든 신호는 D+1 체결가부터 반영.
- WFO: 초기에는 6개월 IS, 1개월 OOS. 표본이 부족하면 10일 IS, 5일 OOS
  임시 profile로 smoke 검증만 수행한다.

필요 변경 단위는 다음과 같다.

1. `research/profiles/daily_4w.json` 추가.
2. `research/data_importer` 또는 `data-harvester`에 KIS 일봉 importer 추가.
3. `research/core/signals.py`에 전략 후보별 신호 builder 추가.
4. `research/core/backtest.py`의 체결 지연과 일봉 annualization 검증.
5. `research_mcp_server`는 기존 `run_pipeline`, `run_backtest`, `run_wfo`,
   `run_montecarlo`, `run_optuna`를 그대로 사용한다.

### 성과 평가 지표 정의

Research gate 이전의 비교 지표는 다음과 같다.

| 분류 | 지표 | 최소 기준 |
|---|---|---|
| 수익성 | CAGR, 총수익률, 평균 거래 수익률 | benchmark 초과 |
| 위험 | MDD, 변동성, downside deviation | MDD 20% 이하부터 후보 |
| 위험 조정 | Sharpe, Sortino, Calmar | Sharpe 양수, Calmar 양수 |
| 거래 품질 | 승률, Profit Factor, 기대값 | PF 1.1 이상부터 후보 |
| 표본 안정성 | 거래 수, 월별 거래 수, OOS window 수 | OOS 3개 이상 목표 |
| 강건성 | WFO pass rate, Monte Carlo score | MC score 70 이상 목표 |
| 실행 가능성 | turnover, 평균 보유일, 주문 실패율 | 주문 실패율 0% 목표 |
| 운영 안정성 | heartbeat stale, reconciliation failure | 장애 0건 목표 |

초기 4주 일봉은 통계적으로 약하므로 “승인”이 아니라 smoke 검증으로만 사용한다.
운영 승격 후보는 최소 6개월 이상 일봉과 3개 이상 OOS 구간을 확보한 뒤 판단한다.

### 모의투자 검증 프로세스

1. 연구 후보 생성
   - `research_mcp_server.get_project_state`
   - `run_pipeline`
   - `run_wfo`
   - `run_montecarlo`
   - `compare_strategy`

2. Paper strategy 등록
   - Research 산출물의 `strategy.json`, `manifest.json`,
     `validation_summary.json` hash 확인.
   - Supabase `strategy_versions`에 research role로 등록.
   - `paper` environment의 deployment 생성·활성화.

3. Paper Live Engine 실행
   - `KISPaperBroker`는 모의투자 URL만 허용한다.
   - `enable_order_submission=True`는 `KIS_PAPER_E2E=1` 또는 운영자가 정한
     명시 flag가 있을 때만 사용한다.
   - 주문은 1주, 낮은 위험 종목, 제한가로 시작한다.

4. 주문 검증
   - `order_cash`로 제출.
   - `inquire_daily_ccld`로 주문 상태 확인.
   - 미체결이면 `order_rvsecncl`로 취소.
   - `inquire_balance`로 잔고 반영 확인.

5. 운영 원장 검증
   - `orders`, `fills`, `positions` RPC upsert 확인.
   - `engine_events`에는 `fsm_transition` 또는 `error`만 저장.
   - `engine_heartbeats`에 `last_price`, state, strategy run id 기록.

6. 대시보드·알림 검증
   - `dashboard_*` view에서 주문, 포지션, heartbeat, 오류가 보이는지 확인.
   - Kakao는 성공 요약과 장애 요약을 각각 1회 발송해 토큰 갱신까지 검증한다.

### E2E 단계별 실패 가능성과 검증 방법

| 단계 | 실패 가능성 | 검증 방법 | 현재 실행 수단 |
|---|---|---|---|
| KIS API | 토큰 실패, rate limit, 휴장일, 응답 schema 변경 | fixture test, 재시도, `rt_cd/msg_cd` 기록, 휴장일 조회 | `data-harvester` test, KIS MCP API 정의 |
| 데이터 수집 | pagination 누락, 중복 row, 시간대 오류 | row count, 중복 key, 날짜 범위, KST 변환 검증 | `data-harvester/src/normalize.ts`, collector test |
| 데이터 저장 | Parquet 손상, hash 불일치, R2 업로드 실패 | SHA-256, manifest, atomic write, R2 재검증 | `DatasetSink`, manifest test |
| 전략 실행 | 데이터 부족, config 불일치, hash mismatch | Research config validation, `verify.py`, run manifest | `research_mcp_server.run_pipeline` |
| 종목 선별 | universe 부족, ETF/관리종목 포함 | 거래대금 순위 수량 검증, 종목 기본 정보 filter | `UniverseSelector`, `search_stock_info` 추가 |
| 매수 신호 생성 | lookahead bias, 중복 신호 | D+1 체결 규칙, idempotency key, processed signal 검증 | `PaperLiveEngine.submit_signal` |
| 주문 전송 | 실전 URL 사용, 주문 flag 오작동, 거부 | paper URL 강제, `enable_order_submission`, rejected state | `KISPaperBroker`, `test_kis_paper_e2e.py` |
| 체결 확인 | 주문 조회 누락, 부분 체결 처리 오류 | `inquire_daily_ccld`, 부분 체결 FSM test | `PaperLiveEngine.poll` |
| 포지션 관리 | DB와 broker 불일치, 재시작 복구 실패 | broker position reconcile, snapshot restore test | `test_operational_live_engine.py` |
| 성과 분석 | 체결 원장 누락, 손익 계산 오류 | fills 기반 realized PnL, heartbeat last price 기반 unrealized PnL | dashboard read model |
| 대시보드 반영 | 권한 오류, stale heartbeat, secret 노출 | dashboard JWT, allowlist view, stale 표시 test | `dashboard npm run check` |
| 카카오톡 알림 | token 만료, refresh 실패, 메시지 과다 | OAuth auth, refresh path, 실패 알림 test double | `orchestrator.kakao` |
| 로그 저장 | secret 유출, debug payload 저장 | quarantine allowlist, engine event payload 제한 | harvester quarantine, Supabase check |

### 현재 MCP와 시스템으로 실행하는 순서

#### 0단계: 로컬 무자격증명 검증

```powershell
cd C:\trading_system\data-harvester
npm test
npm run build

cd C:\trading_system\research
python -m pytest

cd C:\trading_system\dashboard
npm run check
```

목표는 기존 수집, 연구, live engine, dashboard 계약이 깨지지 않았는지 확인하는 것이다.

#### 1단계: KIS API 범위 확정

KIS MCP에서 다음 function을 기준으로 실제 예제 코드를 확인한다.

```text
inquire_daily_itemchartprice
inquire_daily_price
inquire_price
volume_rank
search_stock_info
investor_trade_by_stock_daily
order_cash
inquire_daily_ccld
inquire_balance
order_rvsecncl
```

필요하면 `read_source_code`로 예제 코드를 가져와 현재 adapter에 맞게 이식한다.

#### 2단계: 일봉 데이터 수집 smoke

작업 단위:

1. 10개 종목에 대해 `inquire_daily_itemchartprice` 1년치를 수집한다.
2. raw와 canonical Parquet을 저장한다.
3. manifest에 종목별 row count, 날짜 범위, hash를 기록한다.
4. 실패 종목은 quarantine으로 격리한다.
5. `research/data/kis_daily/{symbol}/1d.parquet`를 생성한다.

완료 기준:

- 각 종목의 거래일 row가 180개 이상.
- 중복 `symbol/date` 없음.
- OHLC 관계 `low <= open/close <= high` 통과.
- volume 음수 없음.
- manifest hash 재계산 일치.

#### 3단계: 일봉 Research profile 실행

작업 단위:

1. `daily_4w` 또는 `daily_1y` profile을 만든다.
2. `timeframe=1d`, `annualization_periods=252`로 설정한다.
3. OHLCV only 전략 1번과 2번을 먼저 실행한다.
4. Research MCP로 `run_pipeline`, `run_wfo`, `run_montecarlo`를 실행한다.

완료 기준:

- `outputs/runs/{run_id}/strategy.json` 생성.
- `validation_summary.json` 생성.
- synthetic source가 아닌 `historical_real` profile로 실행.
- 데이터 부족이면 명확히 `insufficient_data`로 종료.

#### 4단계: Paper Live dry run

작업 단위:

1. FakeBroker로 신호 1건을 제출한다.
2. 주문 제출, 부분 체결, 전체 체결, 취소, 포지션 reconcile을 재생한다.
3. Supabase 없이 `MemoryOperationalStore`로 FSM과 원장을 검증한다.

완료 기준:

- `SIGNAL_DETECTED -> ORDER_SUBMITTED -> FILLED` 전이 기록.
- `orders`, `fills`, `positions`, `heartbeats`가 모두 생성.
- rejected와 reconciliation failure가 서로 다른 error code로 기록.

#### 5단계: KIS 모의투자 E2E

환경변수:

```powershell
$env:KIS_PAPER_E2E='1'
$env:KIS_APP_KEY='...'
$env:KIS_APP_SECRET='...'
$env:KIS_ACCOUNT_NUMBER='...'
$env:KIS_ACCOUNT_PRODUCT_CODE='...'
$env:KIS_PAPER_E2E_SYMBOL='005930'
$env:KIS_PAPER_E2E_LIMIT_PRICE='가격'
```

실행:

```powershell
cd C:\trading_system\research
python -m pytest tests\test_kis_paper_e2e.py
```

완료 기준:

- token 발급 성공.
- 주문 제출 성공 또는 broker 거부 사유 저장.
- 주문 조회 성공.
- 미체결 주문 취소 성공.
- 잔고 조회 endpoint가 정상 응답.

#### 6단계: Supabase 운영 원장 E2E

작업 단위:

1. migration `001`부터 `004`까지 실제 project에 적용한다.
2. research, approval, live, dashboard 역할 JWT를 발급한다.
3. strategy version 등록, paper deployment 생성·활성화.
4. Paper Live Engine이 live role JWT로 order, fill, position, event,
   heartbeat를 기록한다.
5. dashboard role JWT로 `dashboard_*` view만 조회한다.

완료 기준:

- browser bundle에 secret이 없다.
- `dashboard_orders`, `dashboard_positions`, `dashboard_engine_status` 조회 성공.
- base table write는 dashboard role에서 실패.

#### 7단계: Kakao 알림 E2E

작업 단위:

1. `python -m orchestrator.cli kakao-auth`로 token을 저장한다.
2. 성공 요약 1건과 실패 알림 1건을 발송한다.
3. access token 만료 상황을 mock 또는 실제 refresh로 검증한다.

완료 기준:

- 관리자 알림 수신.
- token refresh 성공.
- 알림 실패가 Research 산출물 생성을 되돌리지 않음.

#### 8단계: 일간 자동화

실행:

```powershell
cd C:\trading_system\research
python -m orchestrator.cli daily --date YYYY-MM-DD
```

완료 기준:

- KIS 수급 조회.
- KRX 교차 검증.
- feature dataset 생성.
- R2 archive 업로드.
- Research 실행.
- QA 실패 시 Kakao 경고.
- QA 통과와 Research 준비 완료 시 Paper Champion 검토.

## 4. 주의사항

- 4주 이하 일봉 데이터는 전략 검증이 아니라 파이프라인 smoke 검증에만 사용한다.
- KIS 당일 1분봉 API는 장기 historical 분봉을 제공하지 않으므로, 일봉 수집과
  1분봉 수집은 별도 데이터 계층으로 관리한다.
- Research MCP는 주문·승인·배포 권한을 갖지 않는다. 주문 검증은 반드시
  `live_engine`과 KIS 모의투자 adapter에서 수행한다.
- KIS 모의투자 주문은 기본 비활성이다. `enable_order_submission=True`와
  `KIS_PAPER_E2E=1` 같은 명시 flag 없이는 주문을 보내지 않는다.
- `production` 배포는 Research gate 통과, 승인자, `market_data_mode=live`가
  모두 필요하다. 이번 계획의 산출물은 `paper`까지만 대상으로 한다.
- Dashboard에는 KIS key, Supabase service role key, raw event payload,
  broker account 정보를 노출하지 않는다.
- Kakao token, KIS key, Supabase JWT, R2 secret은 git에 커밋하지 않는다.
- 성공 기준은 “전략 수익”보다 “데이터와 주문 원장이 재현 가능하게 남는지”를
  우선한다.
