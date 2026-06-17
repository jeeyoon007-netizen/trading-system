# Research Automation Orchestrator 최종 구축 계획

- 작성 기준일: 2026-06-12
- 대상 범위: KIS 데이터 수집, 데이터 정규화, 전략 검증, 리서치 보고서 생성
- 제외 범위: 주문, 정정, 취소, 전략 승인, 운영 배포, 실거래 설정 변경

## 1. 결론

세 MCP 위에 얇은 `Research Automation Orchestrator`를 두는 구조가 적합하다.

| 구성요소 | 역할 | 사용 정책 |
|---|---|---|
| `kis_trade_paper_mcp` | 시세, 차트, 순위, 수급, 재무, ETF 데이터 조회 | 리서치 데이터 수집에 사용하는 유일한 KIS 실행 MCP |
| `kis_mcp` | KIS API 검색, 파라미터와 응답 필드 확인, 샘플 코드 조회 | API 등록, 계약 변경, 오류 분석 시 사용 |
| `research_mcp_server` | Backtest, WFO, Optuna, Monte Carlo, 실패 분석, 전략 비교 | 전략 검증과 주간 실험에 사용 |
| `kis_trade_mcp` | 실전 환경 KIS 실행 MCP | 리서치 자동화에서 사용 금지 |
| Orchestrator | 호출 순서, 변환, 검증, 일정, 재시도, 감사 기록 관리 | 위 정책을 코드 수준에서 강제 |

핵심 운영 규칙은 다음과 같다.

1. Orchestrator의 MCP client 설정에는 `kis_trade_mcp`를 등록하지 않는다.
2. KIS 데이터 호출은 반드시 `kis_trade_paper_mcp`로만 보낸다.
3. `kis_trade_paper_mcp`에서도 주문, 정정, 취소 API는 차단한다.
4. `kis_mcp`는 명세 확인용이며 시장 데이터 수집 실행에는 사용하지 않는다.
5. `research_mcp_server`의 결과는 리서치 의견으로만 보존하며 승인 상태를 바꾸지 않는다.
6. 자동화의 최종 산출물은 데이터와 보고서이며 주문이나 배포가 아니다.

현재 세 MCP는 모두 Codex에 등록되어 있다. 따라서 최초 단계는 서버 등록이 아니라 연결 검증, 도구별 계약 기록, 안전 정책 시험으로 시작한다.

## 2. 근거

### 2.1 구조 검토 결과

기존 계획의 책임 분리는 타당하다. 데이터 실행, API 명세 확인, 전략 검증을 서로 다른 MCP로 분리하면 변경 영향과 오류 원인을 추적하기 쉽다. Orchestrator는 비즈니스 로직을 새로 구현하기보다 다음 공통 기능만 담당해야 한다.

- 허용된 MCP와 API만 호출
- Raw 응답 불변 저장
- Canonical 데이터 변환과 품질 검사
- 연구 실행 순서와 checkpoint 관리
- 부분 실패, 재시도, 재시작 처리
- 보고서와 감사 로그 생성

### 2.2 실제 구현을 반영한 수정 사항

#### MCP 등록 상태

2026-06-12 확인 기준으로 `kis_mcp`, `kis_trade_mcp`, `kis_trade_paper_mcp`, `research_mcp_server`가 모두 활성화되어 있다. 기존 계획의 "`research_mcp_server` 미등록" 항목은 제거한다.

#### 모의 환경 강제 방식

`kis_trade_paper_mcp`는 전용 launcher에서 모든 호출의 `env_dv`를 `demo`로 덮어쓴다. 호출자가 `real`을 전달해도 실제 실행 직전에 `demo`로 변경된다.

다만 이것만으로 리서치 안전 정책이 완성되는 것은 아니다. KIS Trading MCP에는 `order_cash`, `order_credit`, `order_rvsecncl`, `order_resv` 같은 주문 계열 API도 포함되어 있으므로, 모의 주문도 발생하지 않도록 조회 API allowlist가 추가로 필요하다.

#### 일간 Research 호출 중복

`research_mcp_server.run_pipeline`은 내부에서 다음 작업을 이미 수행한다.

1. Backtest
2. WFO
3. 실패 분석

따라서 `run_pipeline` 뒤에 `run_backtest`, `run_wfo`, `run_failure_analysis`를 다시 호출하면 동일 계산이 중복된다. 일간 기본 경로는 `run_pipeline` 1회로 통합하고, 개별 도구는 checkpoint 기반 부분 재실행에만 사용한다.

또한 `compare_strategy`는 두 전략에 대해 Backtest와 WFO를 다시 수행한다. 매일 이전 보고서와 단순 지표 차이를 계산할 때는 이 도구를 호출하지 않고 저장된 결과를 비교한다. `compare_strategy`는 주간 후보 검증이나 전략 파일 변경 시에만 사용한다.

#### 주간 실험 예산의 의미

`run_research_experiment(objective, budget)`의 `budget`은 현재 구현에서 Optuna의 `trials` 수로 전달된다. 상위 검증 후보 수는 `sqrt(budget)`를 기준으로 최소 3개, 최대 10개이며 후보별 Monte Carlo는 1,000회다.

따라서 `budget`은 KIS API 호출 예산이 아니다. KIS 데이터는 실험 전에 한 번 수집하고 고정된 Canonical 데이터로 반복 연구해야 한다. 실행 시간, CPU, 저장공간 상한은 별도 설정으로 관리한다.

### 2.3 안전 경계

Orchestrator는 다음 불변 조건을 시작 시 검사한다.

```yaml
allowed_mcp_servers:
  - kis_mcp
  - kis_trade_paper_mcp
  - research_mcp_server

forbidden_mcp_servers:
  - kis_trade_mcp

kis_execution_server: kis_trade_paper_mcp
kis_environment: demo
orders_enabled: false
approval_enabled: false
deployment_enabled: false
```

다음 조건 중 하나라도 충족하면 실행을 즉시 중단한다.

- KIS 실행 서버 이름이 `kis_trade_paper_mcp`가 아님
- 요청 또는 최종 파라미터의 `env_dv`가 `demo`가 아님
- API가 allowlist에 없음
- API가 주문, 정정, 취소 또는 예약 주문 계열임
- Research 결과로 승인이나 배포 상태를 변경하려 함
- 실행 경로에서 `kis_trade_mcp`가 발견됨

## 3. 구현 방법

### 3.1 목표 구조

```mermaid
flowchart LR
    S["Scheduler"] --> O["Research Automation Orchestrator"]
    O --> C["kis_mcp: API 명세 확인"]
    O --> K["kis_trade_paper_mcp: demo 데이터 조회"]
    K --> G["Raw 불변 저장"]
    G --> N["Canonical 변환 및 품질 검사"]
    N --> R["research_mcp_server"]
    R --> P["일간 Pipeline / 주간 Experiment"]
    P --> D["리서치 보고서"]
    D --> H["사람 검토"]
    X["kis_trade_mcp"] -. "호출 금지" .-> O
```

### 3.2 권장 디렉터리

```text
research_automation/
  orchestrator.py
  config/
    automation.yaml
    api_allowlist.yaml
  mcp_clients/
    kis_code_client.py
    kis_paper_client.py
    research_client.py
  contracts/
    api_registry.json
    canonical_schema.json
  normalizers/
  validators/
  workflows/
    daily_research.py
    weekly_experiment.py
  reports/
  storage/
  tests/

automation/runs/{run_id}/
  manifest.json
  actions.jsonl
  raw/
  canonical/
  research/
  report.json
  report.md
```

`kis_trade_mcp`용 client는 만들지 않는다. 문자열 검색 검사와 설정 schema 검증을 통해 해당 서버 이름이 코드나 운영 설정에 들어오면 빌드 또는 시작을 실패시킨다.

### 3.3 1단계: 연결 및 안전 기반

구현 항목:

- 세 허용 MCP의 health check
- 각 도구의 입력과 출력 schema snapshot 저장
- `kis_trade_paper_mcp`의 `env_dv=demo` 강제 여부 시험
- KIS 조회 API allowlist 적용
- 주문 계열 API 거부 시험
- `kis_trade_mcp` 라우팅 거부 시험
- 오류, timeout, 재시도 응답 형식 통일

완료 조건:

- `kis_mcp`, `kis_trade_paper_mcp`, `research_mcp_server` 최소 호출 성공
- `kis_trade_mcp` 호출 시도 100% 차단
- 주문, 정정, 취소 API 호출 시도 100% 차단
- 최종 KIS 요청의 `env_dv=demo` 확인

### 3.4 2단계: API 계약 등록

`kis_mcp`로 필요한 API를 검색하고 `api_registry.json`에 고정한다.

초기 대상:

- 종목 기본정보
- 일봉과 분봉 OHLCV
- 현재가와 호가
- 거래량, 거래대금, 등락률 순위
- 투자자별 매매동향
- 재무, PER, PBR
- ETF NAV와 괴리율

API별 필수 기록:

```json
{
  "registry_version": "1.0.0",
  "function_name": "inquire_daily_itemchartprice",
  "mcp_server": "kis_trade_paper_mcp",
  "mcp_tool": "domestic_stock",
  "environment": "demo",
  "required_params": {},
  "response_schema": {},
  "nullable_fields": [],
  "market": "KRX",
  "timezone": "Asia/Seoul",
  "rate_limit_policy": {},
  "source_url": "",
  "source_commit": "",
  "source_sha256": "",
  "contract_test_fixture": ""
}
```

Orchestrator 시작 시 registry와 실제 샘플 응답을 비교한다. 필수 필드 누락, 타입 변경, 새로운 null 발생은 계약 오류로 기록하고 자동 연구 실행을 중단한다.

`kis_mcp`는 매일 호출하지 않는다. 최초 등록, KIS 코드 변경, 계약 검사 실패, 새 API 추가 시에만 사용한다.

### 3.5 3단계: 저장, 정규화, 품질 검사

저장 원칙:

- Raw 응답은 수정하지 않고 원문 그대로 저장
- Canonical 데이터는 Parquet로 저장
- 모든 파일에 SHA-256 기록
- `schema_version`과 normalizer 버전 기록
- 같은 입력의 재실행은 같은 결과를 생성
- 완료된 실행 결과는 덮어쓰지 않음

`manifest.json` 필수 항목:

- `run_id`, workflow 이름, 시작과 종료 시각
- 거래일과 데이터 기준 시각
- MCP 서버 이름과 버전
- API와 함수 이름
- 시장, 종목 universe, 행 수
- Raw와 Canonical SHA-256
- schema와 normalizer 버전
- 재시도 횟수와 오류
- freshness, 결측률, 중복률
- Research 설정과 결과 artifact 경로

품질 검사:

- 중복 key
- 필수 필드 결측
- 시간 역전과 timezone 누락
- `high < low` 같은 OHLC 오류
- 음수 가격과 거래량
- 거래일 누락
- 비정상 급변과 단위 변경
- 수정주가 적용 여부 불일치

normalizer별로 실제 Raw fixture를 사용한 단위 테스트와 schema 계약 테스트를 작성한다.

### 3.6 4단계: 일간 자동화

장 마감과 KIS 데이터 확정 시간을 고려해 실행한다.

1. 안전 정책과 MCP 상태 확인
2. `get_project_state`로 Research 상태 확인
3. `kis_trade_paper_mcp`로 allowlist 데이터 조회
4. Raw 응답 불변 저장
5. Canonical Parquet 변환
6. 계약 검사와 데이터 품질 검사
7. 입력 artifact와 설정 hash 고정
8. `run_pipeline(config_path)` 1회 실행
9. 이전 일간 결과와 저장된 지표를 직접 비교
10. 일간 보고서와 감사 로그 생성

`run_backtest`, `run_wfo`, `run_failure_analysis`는 일간 정상 경로에서 추가 호출하지 않는다. `run_pipeline` 실패 후 원인 분리를 위한 관리 명령 또는 명시적인 checkpoint 재시작에서만 사용한다.

### 3.7 5단계: 주간 실험 자동화

주말 또는 주 1회 실행한다.

1. 해당 주의 검증 완료 Canonical snapshot 선택
2. 데이터 hash와 Research 설정 고정
3. `run_research_experiment(objective, budget)` 실행
4. Optuna 상위 후보의 Monte Carlo 결과 수집
5. 호환되는 후보만 기준 전략과 `compare_strategy`
6. OOS 성능, MDD, Sharpe, Profit Factor, 안정성 순위화
7. 추천 후보와 탈락 사유 보고

초기 권장값:

- `budget`: 작은 값으로 시작해 측정 후 확대
- 후보별 Monte Carlo: 현재 구현값 1,000회 유지
- workflow timeout과 CPU 상한 별도 지정
- 동일 주간 snapshot에서는 KIS 재호출 금지

결과는 Research 후보로만 저장한다. 승인, 배포, 운영 전략 변경은 수행하지 않는다.

### 3.8 부분 실패와 재시작 정책

| 실패 지점 | 처리 |
|---|---|
| 안전 정책 검사 | 즉시 전체 실패 |
| 핵심 OHLCV 수집 | 전체 실패, Research 미실행 |
| 선택 데이터 수집 | 부분 실패 보고서 생성, 해당 데이터 의존 분석 제외 |
| 계약 또는 품질 검사 | 해당 dataset 격리, 핵심 데이터면 전체 실패 |
| `run_pipeline` | 데이터 보고서는 보존하고 Research 상태를 실패로 기록 |
| 주간 후보 1개의 Monte Carlo | 나머지 후보 계속 검증, 후보별 실패 사유 기록 |
| 보고서 생성 | 저장된 checkpoint로 보고서 단계만 재시작 |

재시도는 조회처럼 멱등성이 보장된 작업에만 적용한다. 지수 백오프와 jitter를 사용하고 `Retry-After`가 있으면 우선 적용한다. 이미 성공한 단계는 hash가 일치하면 다시 실행하지 않는다.

### 3.9 보고, 알림, 보관

보고서에는 다음을 포함한다.

- 실행 상태: `success`, `partial_success`, `failed`
- 데이터 freshness, 누락률, 중복률
- API별 호출 수, cache hit, 재시도
- Backtest, WFO, 실패 분석 핵심 지표
- 이전 실행 대비 변화
- 주간 후보 순위와 탈락 사유
- 안전 정책 위반 시도
- 사람이 검토해야 할 항목

알림은 최소한 다음 사건에 발생해야 한다.

- `kis_trade_mcp` 접근 시도
- 주문 계열 API 호출 시도
- `env_dv` 강제 검증 실패
- 데이터 계약 변경
- 핵심 데이터 누락
- Research 실행 실패
- 예정 시간 내 workflow 미완료

초기 보관 정책:

| 자료 | 보관 기간 |
|---|---|
| Raw API 응답 | 30일 |
| Canonical 데이터 | 180일 |
| manifest와 감사 로그 | 1년 이상 |
| 일간 보고서 | 1년 |
| 주간 실험 결과와 후보 artifact | 별도 승인 삭제 전까지 |

보관 기간은 저장공간 사용량과 감사 요구사항을 측정한 뒤 조정한다.

### 3.10 단계별 완료 기준

#### 단계 A: 안전성과 연결

- 세 허용 MCP 연결 성공
- 실전 MCP와 주문 API 차단 테스트 통과
- 도구별 schema snapshot 생성

#### 단계 B: 데이터 계약

- 초기 API registry 작성
- 샘플 응답 계약 테스트 통과
- Raw fixture 기반 normalizer 테스트 통과

#### 단계 C: 일간 workflow

- 동일 입력 재실행 결과 hash 일치
- 중복 KIS 호출 없음
- 중단 지점부터 재시작 가능
- 일간 보고서 자동 생성

#### 단계 D: 주간 workflow

- Optuna, Monte Carlo, 후보 비교 완료
- 예산과 timeout 준수
- 승인과 배포 상태 변경 0건

#### 단계 E: Shadow Mode

- 최소 2주 이상, 총 20회 이상의 workflow 실행
- 자동화 성공률 95% 이상
- 핵심 데이터 누락률 허용 기준 충족
- 주문 API 호출 0건
- `kis_trade_mcp` 호출 0건
- 모든 실행에 `run_id`, manifest, 감사 로그 존재
- 실패 복구 훈련 통과

## 4. 주의사항

1. `kis_trade_paper_mcp` 등록 정보에 `ENV=live`가 남아 있어도 launcher가 `env_dv=demo`를 강제하고 있다. 그러나 환경 이름의 혼동을 줄이기 위해 장기적으로는 등록 변수와 로그도 `paper` 또는 `demo` 의미가 드러나도록 정리하는 것이 좋다.
2. 실전 `kis_trade_mcp`가 Codex 전체 환경에 활성화되어 있으므로 프롬프트 지침만으로는 충분하지 않다. Orchestrator 프로세스에는 해당 서버의 endpoint, client, credential을 전달하지 않아야 한다.
3. `kis_trade_paper_mcp`는 주문 API를 포함한다. 모의 환경이라고 주문 호출을 허용하지 말고 정확한 조회 API allowlist를 적용해야 한다.
4. 일부 KIS 조회 API가 모의 환경에서 지원되지 않을 수 있다. 이 경우 실전 환경으로 fallback하지 않고 `unsupported_in_demo`로 기록한 뒤 데이터 공급 방식을 별도 검토한다.
5. KIS Trading MCP가 GitHub의 API 코드를 내려받아 실행하는 경로를 사용하므로 source commit 또는 SHA-256을 고정해야 한다. hash가 달라지면 자동 실행을 중단하고 계약을 재검증한다.
6. 시장 데이터의 날짜, timezone, 수정주가, 휴장일 기준이 일치하지 않으면 Backtest 결과가 조용히 왜곡될 수 있다. 이 항목은 품질 검사의 필수 조건으로 둔다.
7. `run_pipeline`, `run_failure_analysis`, `compare_strategy`는 내부적으로 Backtest를 다시 수행할 수 있다. 호출 비용과 중복 실행을 고려해 정상 workflow와 진단 workflow를 분리한다.
8. `run_research_experiment`의 `budget`은 Optuna trial 수다. KIS 호출 제한과 직접 연결하지 말고 계산 시간과 후보 수를 기준으로 설정한다.
9. 자동화 결과는 투자 판단의 보조 자료다. 최종 전략 승인, Supabase 배포 활성화, 운영 설정 변경, 실거래 주문은 별도의 사람 승인 절차로 유지한다.
