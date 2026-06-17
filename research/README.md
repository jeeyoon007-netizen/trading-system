# StockPulse Research Layer

## 1. 결론

Research 실행은 `simulation`과 `historical_real` profile로 분리됩니다.
`historical_real`은 실제 데이터 계보, 충분한 기간, WFO 표본, Monte Carlo,
비용 및 slippage stress를 모두 통과해야만 `research_gate_passed=true`가
될 수 있습니다.

strategy schema `3.0.0`부터 `config_hash_scheme`을 기록합니다. 신규 artifact는
상속 적용 후 설정 전체를 계산하는 `resolved_config_v1`을 사용하고, scheme이
없는 구형 artifact는 `file_bytes_v1`으로 읽습니다.

저장 backend 기본값은 `local`입니다. 데이터 로드는 `DatasetStore`, strategy와
성과 산출물은 `ArtifactStore`에 의존하며 기본 구현은 각각
`LocalDatasetStore`, `LocalArtifactStore`입니다.

Stage R2 자동화는 `orchestrator` 패키지에 구현되어 있습니다. KOSPI·KOSDAQ
자동 종목군, KIS 모의 수급, KRX 교차 검증, R2 보관, Champion 비교,
Kakao 관리자 알림과 Paper 자동 활성화는 `ORCHESTRATOR.md`를 따릅니다.

Python Paper Live Engine은 `live_engine` 패키지에 있으며 완료 봉 incremental
평가, historical replay 동등성, FakeBroker FSM, snapshot/reconciliation,
KIS 모의투자 adapter를 제공합니다. 자세한 실행 방법은 `LIVE_ENGINE.md`를
따릅니다.

Stage 7 운영 계층은 Supabase의 active deployment와 artifact SHA-256을 시작
전에 검증하고 주문·체결·포지션을 broker 상태와 재조정합니다. schema와 역할
정의는 루트 `supabase/README.md`를 따릅니다.

## 2. 근거

- 합성 데이터는 기능 회귀용이며 실제 전략 검증 근거가 아닙니다.
- `historical_real`에서 `market_analysis.data_mode=simulation`이면 gate가
  차단됩니다.
- 최소 OOS window를 만들 수 없는 기간은 성능 0이 아니라
  `validation_status=not_run`으로 기록됩니다.
- 최신 성공 실행은 `outputs/current.json`, 최신 시도는
  `outputs/latest_run.json`에서 각각 확인합니다.

## 3. 구현 방법

simulation 회귀 실행:

```powershell
$env:STOCKPULSE_CONFIG_PATH = (Resolve-Path "profiles/simulation.json").Path
python pipeline.py
python verify.py
Remove-Item Env:STOCKPULSE_CONFIG_PATH
```

실제 historical gate 실행:

```powershell
$env:STOCKPULSE_CONFIG_PATH = (Resolve-Path "profiles/historical_real.json").Path
python pipeline.py
$LASTEXITCODE
Remove-Item Env:STOCKPULSE_CONFIG_PATH
```

종료 코드는 성공 `0`, 검증 미실행 `2`, 오류 `1`입니다. 각 run에는
`manifest.json`과 `validation_summary.json`이 저장됩니다.

외부 CSV/Parquet은 `data_importer`로 `data/imported` 아래에 변환합니다.
실패하면 `<symbol>/<timeframe>.failure.json`이 생성되고, 성공한 동일 설정
재실행 시 stale failure report를 삭제합니다.

논리 dataset/object key, traversal 차단, SHA-256과 원자적 교체 규칙은 루트의
`저장소_계약.md`를 따릅니다. 공용 fixture는 Python과 TypeScript가 함께
검증합니다.

## 4. 주의사항

- `profiles/historical_real.json`의 source를 합성 데이터로 변경하지 않습니다.
- 통과를 만들기 위해 `min_oos_windows`, `min_trades_per_window`,
  `min_monte_carlo_score`를 낮추지 않습니다.
- Stage 4 저장 경계는 완료했지만 실제 장기 데이터가 준비되기 전에는 Stage 6
  결과를 실거래 승인 근거로 사용하지 않습니다.
- importer는 Harvester 소유 `data/kis`와 기존 `data/raw`를 덮어쓰지
  않습니다.
- KIS 모의투자 주문은 명시적 E2E 활성화와 자격증명이 없으면 실행되지
  않습니다.
- simulation strategy와 승인되지 않은 strategy는 production에 활성화할 수
  없습니다.
- 자동 오케스트레이터는 Production deployment와 실전 주문을 생성하지 않습니다.
