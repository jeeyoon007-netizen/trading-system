stockpulse_version: 1.0.0
stockpulse_current_phase: Stage R2

# StockPulse Research Layer 프로젝트 상태

## 1. 결론

버전은 `1.0.0`이며 Paper 전용 Research 자동화 오케스트레이터를 추가했습니다.
KIS 모의 수급과 KRX 확정치를 검증하고 R2에 데이터·연구 산출물을 보관하며,
개선된 Champion만 Paper에 활성화합니다.

현재 Research artifact는 simulation이고 gate가 false이므로 production에
활성화할 수 없습니다. 실제 KIS 모의투자 E2E와 실제 Supabase project 적용은
자격증명 대기 상태입니다.

## 2. 근거

- `OperationalStore`와 `SupabaseOperationalStore`를 추가했습니다.
- `MemoryOperationalStore`로 재시작 후 broker와 DB 상태 재조정을 검증했습니다.
- 주문 상태 갱신은 idempotency key로 upsert하고 체결 증분만 기록합니다.
- broker position은 open/closed 상태로 재조정합니다.
- FSM 상태가 바뀔 때만 `fsm_transition` 또는 `error` event를 기록합니다.
- production loader는 승인, Research gate, live data mode를 재검증합니다.
- 완료 봉 heartbeat에 `last_price`를 기록합니다.
- 주문 거부는 `order_rejected`, 재조정 실패는 `reconciliation_failure`로
  기록합니다.

## 3. 구현 방법

### 완료된 작업

- [x] batch/incremental replay 동등성
- [x] FakeBroker FSM, snapshot, 부분 체결, timeout, cancel
- [x] KIS paper adapter 계약
- [x] active deployment와 artifact SHA-256 시작 검증
- [x] 주문·체결·포지션 운영 원장 동기화
- [x] 재시작 후 DB와 broker reconciliation
- [x] FSM 전이와 오류 event 제한
- [x] Research 전체 99개 통과, KIS credential E2E 1개 skip
- [x] MCP 20개, Harvester 25개와 build 통과
- [x] Stage 8 Dashboard heartbeat 가격과 오류 분류 계약
- [x] R2 Private 저장, KRX QA, Kakao 알림, Paper Champion 승격

### 다음 단계

- [ ] 실제 Supabase project migration과 역할 JWT 검증
- [ ] 실제 KIS 모의투자 주문·조회·취소 E2E
- [ ] 최소 3개 OOS window를 만들 실제 장기 데이터 확보
- [ ] Research gate 통과 `live` artifact 생성

## 4. 주의사항

- `service_role` key를 Dashboard나 브라우저에 제공하지 않습니다.
- local snapshot은 broker 복구 보조 수단이며 운영 원장은 Supabase입니다.
- 배포된 artifact가 변경되면 hash mismatch로 Engine 시작을 거부합니다.
- simulation strategy는 production 및 real execution에서 거부됩니다.
- evaluator는 누적 prefix 재계산 방식이므로 장시간 운영 전 성능 측정이
  필요합니다.

## 변경 이력

| 날짜 | 변경 내용 |
|---|---|
| 2026-06-11 | `0.6.0`: 저장소 계약과 local 구현 |
| 2026-06-11 | `0.7.0`: Paper Live Engine과 KIS paper adapter |
| 2026-06-11 | `0.8.0`: Supabase 배포 검증과 거래 원장 reconciliation |
| 2026-06-11 | `0.9.0`: Dashboard용 heartbeat 가격과 운영 오류 코드 분리 |
| 2026-06-12 | `1.0.0`: R2 Research 자동화와 Paper Champion 승격 |
