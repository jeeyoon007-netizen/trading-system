# StockPulse Agent Research Layer

## 결론

Agent Research Layer는 연구 목표를 실험 계획으로 변환하고 기존 MCP
도구를 순서대로 호출하여 후보를 검증하고 순위를 생성한다. 이 계층은
거래, 주문, 배포, 전략 승인 권한을 갖지 않는다. 모든 결과는 추천
정보이며 Research Layer가 계속 단일 진실 공급원이다.

## 근거

구성 요소는 다음과 같다.

- `agents/research_agent.py`: 전체 실험 생명주기 조정
- `agents/experiment_planner.py`: `config.json` 기반 계획 생성
- `agents/experiment_executor.py`: 허용된 MCP 도구 호출
- `agents/experiment_evaluator.py`: 통합 점수 및 순위 계산
- `agents/experiment_reporter.py`: 계획, 로그, 점수, 보고서 저장

실행기가 호출할 수 있는 도구는 다음 네 개로 제한된다.

- `get_project_state`
- `run_optuna`
- `run_montecarlo`
- `compare_strategy`

백테스트, WFO, 최적화, Monte Carlo 계산은 기존 Research Layer와 MCP
도구가 수행한다. Agent는 해당 로직을 다시 구현하지 않는다.

## 구현 방법

MCP 호출 예시는 다음과 같다.

```json
{
  "objective": "Improve robustness of ADX+MFI strategy",
  "budget": 100
}
```

`budget`은 Optuna trial 수이며 1 이상 10,000 이하이다. 파라미터 검색
공간은 항상 `config.json`의 `optimization.search_space`에서 읽는다.
실행 순서는 다음과 같다.

1. 현재 프로젝트 상태 조회
2. `run_optuna` 실행
3. 상위 후보 선택
4. 후보별 `run_montecarlo` 실행
5. 비교 가능한 전략 산출물이 있을 때 `compare_strategy` 실행
6. 통합 점수 계산
7. 최종 보고서 생성

통합 점수의 가중치는 다음과 같다.

| 구성 요소 | 가중치 |
|---|---:|
| OOS Sharpe | 25% |
| Profit Factor | 15% |
| Drawdown | 15% |
| WFO Pass Rate | 15% |
| Monte Carlo Score | 20% |
| Stability | 10% |

모든 점수는 0에서 100 사이로 정규화된다. Stability는 WFO 구간별
거래 수의 변동계수로 계산한다. 점수는 후보 순위를 위한 값이며 승인
기준이 아니다.

실험 산출물은 다음 경로에 저장된다.

```text
artifacts/experiments/<experiment_id>/
|-- experiment_plan.json
|-- experiment_score.json
|-- experiment_report.json
`-- actions.jsonl
```

`actions.jsonl`은 도구 호출 시작, 성공, 실패, 비교 건너뜀을 시간순으로
기록한다. JSON 산출물은 임시 파일을 사용해 원자적으로 교체한다.

## 주의사항

Optuna 후보 파일은 파라미터 후보 JSON이며 `StrategyConfig`가 아니다.
기존 `compare_strategy`는 유효한 전략 JSON 두 개만 받으므로 후보에
`strategy_path`가 있고 기준 전략 경로도 제공된 경우에만 호출한다.
호환 경로가 없으면 비교를 건너뛰고
`comparable_strategy_path_unavailable` 사유를 로그와 보고서에 남긴다.
후보 파일을 전략 파일로 가장하거나 기존 비교 도구의 계약을 변경하지
않는다.

보고서와 응답은 항상 다음 안전 상태를 유지한다.

```json
{
  "research_only": true,
  "recommendation_only": true,
  "automatic_approval": false,
  "approval_state_changed": false,
  "deployment_triggered": false,
  "orders_placed": false
}
```

테스트는 다음 명령으로 실행한다.

```powershell
python -m pytest
```
