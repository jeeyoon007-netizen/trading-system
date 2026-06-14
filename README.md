# StockPulse Dashboard

## 1. 결론

`dashboard/`는 Supabase의 `dashboard_*` view만 서버에서 조회하는 독립 Next.js
읽기 전용 앱입니다. Dashboard 인증은 `stockpulse_role=dashboard` claim을 가진
고정 역할 JWT를 사용합니다.

브라우저 bundle에는 `SUPABASE_DASHBOARD_JWT`, KIS API key, `service_role` key가
포함되지 않습니다.

## 2. 근거

- Supabase 요청은 Server Component의 `SupabaseReadClient`에서 `GET`만 사용합니다.
- 조회 대상은 코드 allowlist에 등록된 `dashboard_*` view로 제한합니다.
- Dashboard 역할에는 base table write policy가 없습니다.
- 주문 거부, stale heartbeat, reconciliation failure를 서로 다른 상태로 표시합니다.
- 원본 event payload와 broker account 정보는 view에서 제외합니다.
- 모든 시각은 `Asia/Seoul` 기준으로 표시합니다.

## 3. 구현 방법

`supabase/migrations/001_operational_schema.sql`부터
`supabase/migrations/004_research_automation.sql`까지 적용합니다.

Vercel 서버 환경변수에는 다음 값만 설정합니다.

```text
SUPABASE_URL
SUPABASE_ANON_KEY
SUPABASE_DASHBOARD_JWT
DASHBOARD_ENVIRONMENT=paper
DASHBOARD_STALE_SECONDS=120
DASHBOARD_PREVIEW_MODE=false
```

`SUPABASE_DASHBOARD_JWT`는 다음 claim을 가진 서버 전용 JWT입니다.

```json
{
  "role": "authenticated",
  "stockpulse_role": "dashboard",
  "iss": "supabase"
}
```

JWT는 Supabase 프로젝트의 JWT signing secret 또는 별도로 관리하는 signing key로
발급합니다. `SUPABASE_SERVICE_ROLE_KEY`를 JWT signing secret으로 사용하지 않습니다.

로컬 화면 검증은 실제 운영 데이터와 혼동되지 않도록 명시적 미리보기 모드로
실행할 수 있습니다.

```powershell
$env:DASHBOARD_PREVIEW_MODE='true'
npm run dev
```

검사는 다음 명령으로 실행합니다.

```powershell
npm install
npm run check
```

Vercel 프로젝트의 Root Directory는 `dashboard`로 지정합니다.

## 4. 주의사항

- `SUPABASE_DASHBOARD_JWT`와 JWT signing secret은 서버 환경변수로만 관리합니다.
- 환경변수 이름에 `NEXT_PUBLIC_` 접두사를 사용하지 않습니다.
- JWT signing secret과 `SUPABASE_SERVICE_ROLE_KEY`를 Git에 커밋하지 않습니다.
- `exp`가 없는 JWT는 signing key를 폐기하거나 교체하기 전까지 유효합니다.
- 고정 JWT가 유출되면 즉시 signing key를 회전하고 JWT를 재발급해야 합니다.
- Vercel Deployment Protection 또는 조직 인증으로 Dashboard URL 접근을 제한합니다.
- 실현 손익은 체결 원장의 포지션 cycle을 평균 단가 방식으로 계산합니다.
- 체결 원장은 전체 조회하고 화면 표에는 최근 100건만 표시합니다.
- 미실현 손익은 heartbeat의 완료 봉 `last_price`가 있을 때만 계산합니다.
