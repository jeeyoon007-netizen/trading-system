# Supabase 운영 schema

## 1. 결론

`migrations/001_operational_schema.sql`은 Research run, 사람 승인, 환경별 배포
상태를 분리하고 Paper Live Engine의 주문·체결·포지션·FSM 이벤트·heartbeat를
저장합니다. `migrations/002_dashboard_read_model.sql`은 Dashboard에 필요한
안전한 열만 read-only view로 노출합니다.
`migrations/003_auth_role_metadata.sql`은 Supabase Auth 사용자의
`app_metadata` 역할을 지원합니다.
`migrations/004_research_automation.sql`은 일간 자동화 실행과 KRX 교차 검증
품질 보고서를 저장합니다. 기존
`data-harvester/sql/001_create_kis_ohlcv.sql`과 `SupabaseStore`는 변경하거나
삭제하지 않습니다.

## 2. 근거

- `strategy_versions.research_gate_passed`는 자동 Research 판정입니다.
- `strategy_versions.approval_status`는 사람 승인 판정입니다.
- `deployments.status`는 운영 활성 상태입니다.
- partial unique index가 환경별 active deployment를 하나로 제한합니다.
- production 활성화 RPC는 Research gate, 승인자와 승인 시각, `live` 시장
  데이터 mode를 모두 확인합니다.
- `deployment_history`와 `previous_deployment_id`가 변경 이력과 rollback 연결을
  보존합니다.
- `engine_events`는 `fsm_transition`, `error`만 허용합니다.
- Dashboard view는 주문 거부 사유, 체결, 포지션, 안전한 heartbeat 필드,
  FSM 전이와 오류 코드를 제공합니다.
- heartbeat `details`와 event `payload` 원문은 Dashboard에 노출하지 않습니다.

## 3. 구현 방법

Supabase migration으로 SQL을 적용합니다. 역할은 기존 top-level
`stockpulse_role` claim 또는 Supabase Auth 사용자의
`app_metadata.stockpulse_role`에서 읽습니다.

```text
research
approval
live
dashboard
```

Dashboard 전용 Auth 사용자는 다음 명령으로 생성합니다.

```powershell
python supabase/provision_dashboard_user.py
```

Dashboard 서버는 이 사용자로 로그인해 Supabase가 서명한 access token을 받고,
refresh token으로 자동 갱신합니다. Legacy Secret으로 JWT를 직접 생성하지
않습니다.

Python Live Engine은 브라우저가 아닌 서버 환경에서 역할 전용 JWT를
`SupabaseOperationalStore`에 전달합니다. Research 등록, 승인, Live 실행은
서로 다른 역할 JWT를 사용해야 합니다. `service_role` key는 브라우저와
Dashboard에 제공하지 않습니다.

로컬 PostgreSQL 또는 Supabase CLI에서는 migration 적용 후
`tests/001_operational_schema_test.sql`,
`tests/002_dashboard_read_model_test.sql`,
`tests/003_auth_role_metadata_test.sql`,
`tests/004_research_automation_test.sql`을 실행해 RLS, 운영 제약, Auth 역할,
민감 정보 비노출을 검증합니다.

## 4. 주의사항

- Dashboard는 `dashboard_*` view만 읽고 write RPC는 역할 검사에서 거부됩니다.
- 권한은 `raw_user_meta_data`가 아니라 `raw_app_meta_data`에 저장합니다.
- production에는 `simulation` strategy를 활성화할 수 없습니다.
- 활성 배포 변경은 table 직접 수정이 아니라 RPC를 사용합니다.
- 주문·체결·포지션 변경도 reconciliation RPC만 사용하며 base table 직접
  쓰기 권한은 부여하지 않습니다.
- 일반 debug 로그는 애플리케이션 로그에 남기고 `engine_events`에 넣지 않습니다.
- `kis_ohlcv` 제거는 실제 소비자 확인과 별도 migration 없이는 진행하지 않습니다.
