# Python Paper Live Engine

## 1. 결론

`live_engine`은 완료된 OHLCV 봉을 한 개씩 입력받아 기존 Research의 지표,
패턴, 시장 분석, signal 함수를 그대로 호출합니다. TypeScript에는 MFI, ATR,
ADX, Wyckoff 또는 signal 계산을 추가하지 않았습니다.

FakeBroker와 historical replay는 기본 테스트에 포함됩니다. KIS adapter는
모의투자 URL과 TR ID만 지원하며 주문 제출은 기본 비활성입니다.

운영 시작 경로는 Supabase의 active deployment를 읽고 배포 row가 지정한
artifact path와 SHA-256을 검증합니다. 검증 후 snapshot을 복구하고 broker
주문과 포지션을 조회해 Supabase 원장을 갱신합니다.

## 2. 근거

- `IncrementalSignalEvaluator`는 공통 timestamp가 완료된 시점에 누적 prefix를
  기존 `compute_all_indicators`, `ChartPatternEngine`,
  `MarketAnalysisEngine`, `evaluate_entry_conditions`로 평가합니다.
- `compute_batch_signals`와 같은 입력을 replay해 신호 시각, 방향, 패턴,
  강도를 비교합니다.
- historical replay는 원본 Parquet schema를 evaluator에 전달해 `Float32`와
  `Float64` 차이로 인한 계산 오차도 방지합니다.
- broker의 주문 상태와 engine FSM 상태를 분리하며 부분 체결 후 취소된 수량은
  broker position으로 보존합니다.
- snapshot은 UTF-8 JSON 임시 파일을 원자적으로 교체하고 재시작 시 broker
  주문 또는 잔고와 reconciliation합니다.
- 운영 원장은 broker order ID와 idempotency key로 주문을 upsert하고 체결
  수량 증가분만 `fills`에 기록합니다.
- Engine event는 FSM 전이와 오류만 저장합니다.
- 완료 봉 처리 시 마지막 종가를 heartbeat의 `last_price`로 기록합니다.
- 주문 거부와 broker reconciliation 실패는 각각 `order_rejected`,
  `reconciliation_failure` 오류 코드로 구분합니다.

## 3. 구현 방법

기본 검증:

```powershell
cd research
python -m pytest tests/test_live_evaluator.py tests/test_live_engine.py tests/test_kis_paper.py -q
```

KIS 모의투자 E2E는 `.env.paper.example`의 변수를 실제 환경변수로 설정하고
`KIS_PAPER_E2E=1`인 경우에만 실행합니다.

```powershell
python -m pytest tests/test_kis_paper_e2e.py -q
```

E2E는 지정가 매수 1주를 제출하고 주문 조회 후 취소합니다. 체결 가능성이 낮은
가격을 `KIS_PAPER_E2E_LIMIT_PRICE`로 명시해야 합니다.

Supabase 연동 환경변수 예시는 `operational.env.example`에 있습니다.
`SupabaseOperationalStore`에는 브라우저용 key나 범용 `service_role` key가
아니라 Live 서버 전용 역할 JWT를 전달합니다.

## 4. 주의사항

- `KISPaperBroker(enable_order_submission=False)`가 기본값입니다.
- 실전 KIS base URL과 실전 TR ID는 adapter에서 지원하지 않습니다.
- `simulation` strategy artifact는 `ExecutionMode.REAL`에서 거부됩니다.
- schema `3.0.0`과 현재 Research `code_version`이 일치하지 않으면 시작하지
  않습니다. 버전 변경 후에는 strategy artifact를 다시 생성해야 합니다.
- 현재 evaluator는 동등성을 우선해 누적 prefix를 재계산합니다. 성능 최적화는
  characterization test를 유지한 상태에서 별도 수행해야 합니다.
- 실제 Supabase project에 migration을 적용하지 않은 상태에서는
  `MemoryOperationalStore` 테스트만 사용할 수 있습니다.
