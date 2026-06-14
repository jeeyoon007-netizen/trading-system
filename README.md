# StockPulse Dashboard

## 1. 결론

`dashboard/`는 Supabase의 `dashboard_*` view만 서버에서 조회하는 독립 Next.js
읽기 전용 앱입니다. 브라우저 bundle에는 Supabase JWT, KIS API key,
`service_role` key가 포함되지 않습니다.

## 2. 근거

- Supabase 요청은 Server Component의 `SupabaseReadClient`에서 `GET`만 사용합니다.
- 조회 대상은 코드의 allowlist에 등록된 `dashboard_*` view로 제한합니다.
- 주문 거부, stale heartbeat, reconciliation failure를 서로 다른 상태로
  표시합니다.
- 원본 event payload와 broker account 정보는 view에서 제외합니다.
- 모든 시각은 `Asia/Seoul` 기준으로 표시합니다.

## 3. 구현 방법

`supabase/migrations/001_operational_schema.sql`부터
`003_auth_role_metadata.sql`까지 적용합니다. 이후 저장소 루트에서 Dashboard
전용 Supabase Auth 사용자를 생성합니다.

```powershell
python supabase/provision_dashboard_user.py
```

권한은 사용자가 직접 변경할 수 없는
`app_metadata.stockpulse_role=dashboard`에 저장됩니다. 다음 서버 환경 변수를
Vercel에 설정합니다.

```text
SUPABASE_URL
SUPABASE_ANON_KEY
SUPABASE_DASHBOARD_EMAIL
SUPABASE_DASHBOARD_PASSWORD
DASHBOARD_ENVIRONMENT=paper
DASHBOARD_STALE_SECONDS=120
```

Dashboard 서버는 로그인 후 access token을 메모리에 캐시합니다. 만료가
가까워지면 refresh token으로 자동 갱신하고, 갱신 실패 시 다시 로그인합니다.
변수 이름에 `NEXT_PUBLIC_` 접두사를 사용하지 않습니다.

기존 `SUPABASE_DASHBOARD_JWT`는 전환 기간 호환용으로만 지원합니다. 새
배포에는 설정하지 않습니다.

로컬 화면 검증은 실제 운영 데이터와 혼동되지 않도록 다음처럼 명시적
미리보기 모드로 실행할 수 있습니다.

```powershell
$env:DASHBOARD_PREVIEW_MODE='true'
npm run dev
```

미리보기 화면에는 운영 데이터가 아니라는 배너가 항상 표시됩니다.

```powershell
npm install
npm run check
```

Vercel 프로젝트의 Root Directory를 `dashboard`로 지정합니다. 별도 Cloudflare
CDN은 추가하지 않습니다.

## 4. 주의사항

- Vercel Deployment Protection 또는 조직 인증으로 Dashboard URL 접근을
  제한해야 합니다.
- Dashboard 이메일·비밀번호와 `SUPABASE_ANON_KEY`는 서버 환경 변수로만 둡니다.
- Dashboard 권한은 사용자가 수정할 수 있는 `user_metadata`에 저장하지 않습니다.
- Dashboard 역할에는 base table write policy가 없으며 승인·배포·주문 제출
  기능을 추가하지 않습니다.
- 실현 손익은 체결 원장의 포지션 cycle을 평균 단가 방식으로 계산합니다.
- 체결 원장은 페이지 단위로 전체 조회하고 화면 표에는 최근 100건만 표시합니다.
- 미실현 손익은 Live Engine heartbeat의 완료 봉 `last_price`가 있을 때만
  계산하며 가격이 없으면 `계산 대기`로 표시합니다.
