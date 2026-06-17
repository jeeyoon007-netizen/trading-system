# 트레이딩 시스템 계획서 v2 실행본

## 1. 결론

이 실행본은 `C:\Users\jeeyo\Downloads\trading_system_plan_v2.md`를 기준으로
현재 저장소에서 바로 실행 가능한 항목과 추가 구현이 필요한 항목을 분리한다.

Phase 1은 시스템 검증이다. 전략 성과를 보지 않고 주문, 체결, 원장, 대시보드,
알림, 로그가 순환하는지만 본다.

Phase 2는 일봉 가설 생성이다. 일봉 백테스트는 분봉 검증 후보를 만들기 위한
참고 자료이며, 운영 승격 근거로 사용하지 않는다.

## 2. 근거

이번 실행본에서 반영한 변경 사항은 다음과 같다.

- Dashboard `npm run check`에 secret scan을 추가했다.
- Kakao 알림 실패를 `research_automation_events`에 기록할 수 있도록
  Supabase migration과 metadata method를 추가했다.
- 일봉 연구용 `daily_4w`, `daily_1y` profile을 추가했다.
- D일 신호가 D+1 봉 open으로 체결되는지 검증하는 Lookahead 회귀 테스트를
  추가했다.

현재 남은 구현 항목은 다음과 같다.

- KIS 일봉 importer.
- `research/data/kis_daily/{symbol}/1d.parquet` 생성 자동화.
- parameter stability map 산출물.
- KIS 모의투자 체결 완료와 잔고 반영을 포함하는 별도 E2E.
- Supabase 실제 project migration 적용과 역할 JWT 발급.
- Kakao 실제 OAuth token 발급과 수신 검증.

## 3. 구현 방법

### Phase 1 실행 순서

1. 로컬 회귀 검증

```powershell
cd C:\trading_system\data-harvester
npm test
npm run build

cd C:\trading_system\research
python -m pytest

cd C:\trading_system\dashboard
npm run check
```

2. FakeBroker dry run

현재 `research/tests/test_operational_live_engine.py`가 다음을 검증한다.

- active deployment hash mismatch 차단.
- 주문, 부분 체결, 전체 체결 후 재시작 reconcile.
- production deployment의 승인 조건.
- heartbeat의 완료 봉 가격 기록.
- `order_rejected`와 `reconciliation_failure` 분리.

3. KIS 모의투자 smoke E2E

현재 테스트는 주문 제출, 주문 조회, 미체결 취소만 검증한다.

```powershell
cd C:\trading_system\research
$env:KIS_PAPER_E2E='1'
python -m pytest tests\test_kis_paper_e2e.py
```

체결 완료와 잔고 반영은 별도 테스트로 추가해야 한다.

4. Supabase 운영 원장 E2E

적용할 migration은 `001`부터 `005`까지다.

```text
supabase/migrations/001_operational_schema.sql
supabase/migrations/002_dashboard_read_model.sql
supabase/migrations/003_auth_role_metadata.sql
supabase/migrations/004_research_automation.sql
supabase/migrations/005_research_automation_events.sql
```

5. Kakao 알림 E2E

```powershell
cd C:\trading_system\research
python -m orchestrator.cli kakao-auth
python -m orchestrator.cli daily --date YYYY-MM-DD
```

알림 실패는 자동화를 중단하지 않고 `research_automation_events`에
`alert_failure`로 기록한다.

### Phase 2 실행 순서

1. KIS 일봉 API 범위 확정

우선 사용할 function은 다음과 같다.

```text
inquire_daily_itemchartprice
inquire_daily_price
volume_rank
search_stock_info
investor_trade_by_stock_daily
inquire_investor_daily_by_market
comp_program_trade_daily
```

2. 일봉 데이터 수집

목표 저장 경로는 다음과 같다.

```text
data/harvest/raw/{symbol}/1d/{YYYY}.parquet
research/data/kis_daily/{symbol}/1d.parquet
research/data/kis_daily/_manifest.json
```

완료 기준은 다음과 같다.

- 종목당 거래일 180개 이상.
- `symbol/date` 중복 없음.
- `low <= open <= high`, `low <= close <= high`.
- volume 음수 없음.
- manifest hash 재계산 일치.
- 휴장일 row 없음.
- 수정주가 기준일과 배율 기록.

3. 일봉 profile 실행

```powershell
cd C:\trading_system\research
$env:STOCKPULSE_CONFIG_PATH='C:\trading_system\research\profiles\daily_4w.json'
python -m pipeline
```

1년 이상 데이터가 준비되면 `daily_1y.json`을 사용한다.

4. 가설 등록

가설 등록 조건은 다음과 같다.

- 가설 문서 존재.
- Lookahead 테스트 통과.
- `historical_real` profile 사용.
- 수수료, 세금, slippage가 실거래 수준 이상.
- parameter stability map 통과.
- Profit Factor 1.2 이상은 참고 기준으로만 사용.

## 4. 주의사항

- Phase 1 완료 기준에 Sharpe, MDD, CAGR을 넣지 않는다.
- Phase 2 결과는 전략 승인 근거가 아니다.
- Research MCP는 주문, 승인, 배포 권한을 갖지 않는다.
- 모든 주문 검증은 `paper` environment와 KIS 모의투자로 제한한다.
- `production` 배포는 이 실행본 범위 밖이다.
- secret scan은 보조 안전장치이며 실제 secret 관리는 환경변수와 배포 권한으로
  통제한다.
