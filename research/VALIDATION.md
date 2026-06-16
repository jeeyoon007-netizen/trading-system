# Research 검증 체계

## 1. 결론

검증 체계는 후보 전략의 Monte Carlo 검증과 실행 profile 기반 Research
gate를 제공합니다. 두 경로 모두 자동 배포 승인을 수행하지 않습니다.

## 2. 근거

Research gate는 다음 결과를 하나의 `validation_summary.json`으로 연결합니다.

- 데이터 source, adjustment, date range, SHA-256
- WFO window와 window별 최소 거래 수
- 전체 거래 수, Sharpe, MDD, Profit Factor
- Monte Carlo 분포와 손실 확률
- commission, slippage, 진입 지연 stress
- gate 차단 사유와 다음 단계 진행 가능 여부

합성 profile, synthetic source, simulation market proxy, 기간 부족, OOS 부족,
거래 수 부족, WFO 실패, robustness 점수 미달은 각각 별도 사유로 기록됩니다.

## 3. 구현 방법

profile:

```text
profiles/simulation.json
profiles/historical_real.json
```

주요 산출물:

```text
outputs/runs/{run_id}/manifest.json
outputs/runs/{run_id}/validation_summary.json
outputs/current.json
outputs/latest_run.json
```

strategy와 run manifest는 `config_hash_scheme`을 함께 기록합니다. 신규
artifact는 `resolved_config_v1`, scheme이 없는 구형 artifact는
`file_bytes_v1`로 검증합니다. `verify.py`는 strategy, manifest,
latest run의 scheme과 hash 일치를 확인합니다.

후보 Monte Carlo 검증은 기존 `MonteCarloValidator`를 사용하며, Research
pipeline은 동일한 Monte Carlo 엔진과 stress 함수를 통합 요약에 사용합니다.

## 4. 주의사항

- `pass`는 Research 검토 결과이며 운영 배포 승인이 아닙니다.
- `not_run`은 실패한 성능이 아니라 검증 가능한 표본이 없다는 뜻입니다.
- `current.json`은 최신 성공 Research 실행만 가리키며, 미실행 시도는
  `latest_run.json`과 해당 run 디렉터리에만 남습니다.
- hash mismatch는 scheme 종류와 관계없이 검증 실패입니다.
