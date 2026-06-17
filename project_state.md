# StockPulse 프로젝트 상태

## 1. 결론

버전은 `1.0.0`이며 Stage R2 Research 자동화와 Paper 전용 운영 연결을
완료했습니다.
서버 측 Dashboard JWT로 Supabase `dashboard_*` view만 조회하며 브라우저에는
Supabase JWT, KIS API key, `service_role` key를 포함하지 않습니다.

active deployment와 strategy version, heartbeat stale 상태, 주문·체결,
현재·종료 포지션, 실현·미실현 손익, 최근 ERROR와 FSM 전이를 표시합니다.
주문 거부, heartbeat stale, reconciliation failure는 서로 다른 상태로
구분합니다. 실제 Supabase project migration 적용과 KIS 자격증명 기반
모의투자 E2E는 외부 자격증명이 없어 실행하지 않았습니다.

## 2. 근거

- `strategy_versions`, `deployments`, `orders`, `fills`, `positions`,
  `engine_events`, `engine_heartbeats`를 추가했습니다.
- environment별 active deployment는 partial unique index로 하나만 허용합니다.
- production 활성화에는 `approved_by`, `approved_at`, Research gate 통과,
  `market_data_mode=live`가 필요합니다.
- deployment history와 rollback RPC를 추가했습니다.
- Research, approval, live, dashboard 역할을 RLS와 역할 검사 RPC로 분리했습니다.
- 주문, 체결, 포지션에 broker 식별자와 idempotency key를 저장합니다.
- `engine_events`는 FSM 전이와 오류만 허용하며 debug event는 거부합니다.
- 기존 `kis_ohlcv` migration과 TypeScript `SupabaseStore`는 유지했습니다.
- `dashboard/`를 독립 Next.js 앱으로 추가했습니다.
- Dashboard read-only client는 allowlist의 `dashboard_*` view에 `GET`만
  요청합니다.
- 추가 migration은 체결, 주문 거부 사유, 안전한 heartbeat 필드, 오류/FSM
  event를 제공하고 raw `details`와 `payload`를 숨깁니다.
- Live Engine은 완료 봉 가격을 heartbeat에 기록하고 `order_rejected`,
  `reconciliation_failure` 오류 코드를 분리합니다.

## 3. 구현 방법

### 완료된 작업

- [x] Stage 0 Research gate와 운영 승인 의미 분리
- [x] Stage 1 historical importer
- [x] Stage 2 Harvester 계보와 quarantine
- [x] Stage 3 실제 데이터 검증 profile과 차단 gate
- [x] Stage 4 local 저장소 계약
- [x] Stage 6 incremental evaluator, FakeBroker FSM, KIS paper adapter
- [x] Stage 7 Supabase 운영 schema와 최소 권한
- [x] active deployment 및 artifact hash 시작 검증
- [x] deployment history와 rollback
- [x] 재시작 후 DB와 broker reconciliation
- [x] Dashboard 읽기 전용 view
- [x] Stage 8 독립 Next.js Dashboard
- [x] active deployment, heartbeat, 주문·체결, 포지션, 손익, ERROR/FSM 화면
- [x] loading, empty, error 상태와 Asia/Seoul 시간 표시
- [x] Vercel `icn1` 설정과 Cloudflare CDN 비사용
- [x] Dashboard 테스트 11개와 production build

### 다음 단계

- [ ] 실제 Supabase project에 migration 001~002 적용 후 역할별 JWT 발급
- [ ] 실제 Paper Live 운영 데이터로 Dashboard 조회 E2E 확인
- [ ] KIS 모의투자 자격증명으로 주문·조회·취소 E2E 실행
- [ ] 장기 실제 historical 데이터와 실제 시장 분석 입력 확보
- [ ] Research gate를 통과한 `live` strategy artifact 생성
- [x] KOSPI·KOSDAQ 30→50 자동 종목군과 실패 격리
- [x] Cloudflare R2 Private 저장과 SHA-256 검증
- [x] KRX 교차 검증, Kakao 알림, Paper Champion 활성화
- [ ] 실제 R2·KRX·Kakao·Supabase 자격증명으로 일간 E2E 실행

## 4. 주의사항

- 현재 simulation run은 Research gate가 false이며 production 배포 대상이
  아닙니다.
- `current.json`은 최신 성공 Research 실행이지 active deployment가 아닙니다.
- Live Engine 서버에는 역할 전용 JWT만 제공하고 브라우저에 `service_role`
  key를 제공하지 않습니다.
- Dashboard는 `dashboard_*` view만 읽습니다.
- Dashboard URL은 Vercel Deployment Protection 또는 조직 인증으로 접근을
  제한해야 합니다.
- 미실현 손익은 heartbeat의 완료 봉 `last_price`가 있을 때만 계산합니다.
- 로컬 Docker 엔진이 준비되지 않아 SQL RLS 테스트 파일은 이번 작업에서 실제
  PostgreSQL에 실행하지 못했습니다.
- KIS 모의투자 주문은 기본 비활성입니다.
- 실제 Supabase와 KIS E2E를 통과하기 전에는 제한적 실거래로 진행할 수 없습니다.

## 변경 이력

| 날짜 | 변경 내용 |
|---|---|
| 2026-06-11 | `0.6.0`: local 저장소 계약과 양 언어 key 테스트 |
| 2026-06-11 | `0.7.0`: Python Paper Live Engine과 KIS paper adapter |
| 2026-06-11 | `0.8.0`: Supabase 운영 schema, RLS, 배포 rollback, DB reconciliation |
| 2026-06-11 | `0.9.0`: 읽기 전용 Next.js Dashboard와 안전한 Dashboard read model |
| 2026-06-12 | `1.0.0`: R2 Research 자동화, KRX QA, Kakao 알림, Paper 승격 |
