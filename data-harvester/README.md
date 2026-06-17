# KIS API 데이터 수집기

## 1. 결론

KIS 모의투자 API의 당일 1분봉을 수집해 날짜별 raw Parquet으로 저장하고,
같은 raw에서 완료된 15분봉 canonical 데이터를 생성합니다. KOSPI·KOSDAQ
거래대금 상위 30종목으로 시작하고 안정 운전 10일 후 50종목으로 확장합니다.

기존 Research 호환 canonical 출력은 `../research/data/kis/{종목코드}/15m.parquet`에 유지됩니다. Supabase 환경 변수가 설정된 경우 기존과 동일하게 완료된 canonical 봉을 함께 upsert합니다.

수집 로직은 `DatasetSink`에만 의존하며 기본 구현은
`LocalDatasetStore`입니다. 기존 `ParquetStore` 이름은 import 호환 별칭으로
유지됩니다. 로컬 원자적 저장 후 Cloudflare R2 Private 버킷에 raw,
canonical, manifest, quarantine을 업로드하고 SHA-256을 재검증합니다.

기본 계보 산출물은 다음 경로에 저장됩니다.

```text
../data/harvest/raw/{symbol}/1m/{YYYY-MM-DD}.parquet
../research/data/kis/{symbol}/15m.parquet
../data/harvest/manifests/{run_id}.json
../data/harvest/quarantine/{run_id}/{symbol}/reason.json
```

## 2. 근거

- OAuth 토큰 캐시, 재시도, 요청 간격 제어와 KIS pagination을 기존 구현 그대로 사용합니다.
- KIS 응답은 timestamp 기준으로 정규화하고 중복 timestamp는 최신 값으로 병합합니다.
- polling 중에는 페이지 결과를 메모리에 모은 뒤 날짜별 raw 파일을 최대 한 번만 갱신합니다.
- `rebuildCanonicalFromRaw` 순수 함수가 raw 1분봉에서 canonical을 재생성합니다.
- 기존 완료 봉 규칙을 유지하며, 진행 중인 15분봉은 저장하지 않고 15:30 체결은 15:15 봉에 포함합니다.
- Parquet 파일 바이트의 SHA-256을 run manifest에 기록합니다.
- quarantine은 KIS 전체 응답을 저장하지 않고 허용된 OHLCV 필드, 실패 위치와 오류 코드만 기록합니다.

KIS 시세 조회 엔드포인트:

- 경로: `/uapi/domestic-stock/v1/quotations/inquire-time-itemchartprice`
- 거래 ID: `FHKST03010200`
- 공식 자료: [KIS Open Trading API](https://github.com/koreainvestment/open-trading-api)

## 3. 구현 방법

### 환경 변수

```dotenv
KIS_PAPER_APP_KEY=모의투자_앱키
KIS_PAPER_APP_SECRET=모의투자_앱시크릿
KIS_HARVESTER_CONFIG=./config.json

CLOUDFLARE_R2_ACCOUNT_ID=
CLOUDFLARE_R2_ACCESS_KEY_ID=
CLOUDFLARE_R2_SECRET_ACCESS_KEY=
CLOUDFLARE_R2_BUCKET=
CLOUDFLARE_R2_PREFIX=paper

# 선택 사항: Supabase canonical mirror
SUPABASE_URL=https://프로젝트.supabase.co
SUPABASE_SERVICE_ROLE_KEY=service_role_key
SUPABASE_KIS_OHLCV_TABLE=kis_ohlcv
SUPABASE_BATCH_SIZE=500
```

### 경로 설정

```json
{
  "storage": {
    "backend": "r2"
  },
  "paths": {
    "rawDir": "../data/harvest/raw",
    "canonicalDir": "../research/data/kis",
    "manifestDir": "../data/harvest/manifests",
    "quarantineDir": "../data/harvest/quarantine"
  }
}
```

`storage.backend=r2`이면 로컬 저장 후 R2에 미러링합니다.
논리 dataset key와 원자적 쓰기 계약은 루트의 `저장소_계약.md`를 따릅니다.

기존 `outputDir`만 있는 설정도 계속 지원하며 해당 값을 canonical 경로로 해석합니다. `outputDir`과 `paths.canonicalDir`이 모두 없으면 migration 오류를 발생시킵니다.

### run manifest

각 수집 실행은 다음 정보를 기록합니다.

- `run_id`, `environment`, `status`, `started_at`, `finished_at`
- 종목별 `stock_code`, `query_range`, `fetched_rows`, `completed_bars`
- `raw_path`, `raw_hash`, `canonical_path`, `canonical_hash`
- 종목별 `status`와 안전한 `failure`
- 실행 전체의 `failure` 또는 `null`

`status`는 전체 성공이면 `success`, 첫 종목부터 실패하면 `failed`, 일부 종목
완료 후 실패하면 `partial`입니다. 파일 생성 전 실패한 hash는 빈 문자열 대신
`null`로 기록합니다. 종목별 실패는 격리하고 나머지 종목 수집을 계속합니다.

### 실행과 검증

```powershell
npm install
npm test
npm run build
npm run start:once
```

`npm test`에는 fixture 기반 하루치 1분봉 재생, raw 재로딩, canonical 동등성,
재수집 멱등성, manifest hash, 원본 보존, traversal 차단, Python과 공유하는
key fixture, quarantine 비밀값 제외, Supabase 선택 동작 검증이 포함됩니다.

PM2 실행:

```powershell
npm run build
pm2 start ecosystem.config.cjs
pm2 save
```

## 4. 주의사항

- `.env`, `.state/token.json`, R2 secret, Supabase role key를 커밋하지 않습니다.
- 실전 KIS 자격 증명이 감지되면 수집기 시작을 거부합니다.
- quarantine에는 원본 KIS 응답이나 임의의 추가 필드를 기록하지 않습니다.
- 당일 1분봉 API만으로 장기 WFO 이력을 채울 수 없으므로 과거 데이터 공급원은 별도로 필요합니다.
- Supabase mirror 실패 시 local canonical 체크포인트를 갱신하지 않아 다음 수집에서 같은 완료 봉을 재시도합니다.
- R2 버킷의 Public Access를 활성화하지 않습니다.
- run manifest에는 app key, secret, access token, Authorization header,
  Supabase service role key를 기록하지 않습니다.
