# StockPulse Research MCP Server

## 1. 결론

`research_mcp_server`는 기존 Research Layer를 호출하는 연구 전용 MCP
서버입니다. 지표, 신호, backtest, WFO, 실패 분석과 최적화 계산을 다시
구현하지 않습니다.

서버는 Research root 내부 JSON만 읽고 `market_analysis.data_mode=simulation`
실행만 허용합니다. KIS 주문, 운영 배포 승인, 실거래 credential 접근은
지원하지 않습니다.

## 2. 근거

`outputs/current.json`은 active deployment가 아니라 최신 성공 Research
실행 포인터입니다. `get_project_state`도 Research gate만 반환하며 deployment
상태를 추측하거나 응답에 추가하지 않습니다.

strategy provenance는 다음 계약으로 검증합니다.

- `resolved_config_v1`: 상속 적용 후 `ResearchConfig` 전체의 canonical JSON hash
- `file_bytes_v1`: 구형 `config.json` 파일 바이트 hash
- `config_hash_scheme`이 없는 구형 artifact: `file_bytes_v1`

신규 scheme 계산은 MCP에 복제하지 않고 Research Layer의
`pipeline.resolved_config_hash()`를 호출합니다. 어떤 scheme에서도 mismatch를
허용하지 않습니다.

한국어 `project_state.md`에는 다음 안정적 metadata를 사용할 수 있습니다.

```text
stockpulse_version: 0.4.0
stockpulse_current_phase: Stage 3
```

과거 `## Version`, `## Current Phase` 형식도 계속 읽습니다.

## 3. 구현 방법

설치:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
```

다른 Research 경로를 사용할 때:

```powershell
$env:STOCKPULSE_RESEARCH_ROOT = "C:\path\to\trading_system\research"
```

stdio 실행:

```powershell
stockpulse-research-mcp
```

MCP Inspector:

```powershell
mcp dev src\research_mcp_server\app.py:mcp --with-editable .
```

제공 도구:

- `run_backtest`
- `run_wfo`
- `run_pipeline`
- `run_failure_analysis`
- `run_optuna`
- `run_montecarlo`
- `compare_strategy`
- `get_project_state`
- `run_research_experiment`

최신 current strategy 준비 예시:

```python
import json
from pathlib import Path

from research_mcp_server.adapter import ResearchLayerAdapter

root = Path("../../research").resolve()
current = json.loads(
    (root / "outputs/current.json").read_text(encoding="utf-8")
)
strategy_path = f"outputs/{current['run_path']}/strategy.json"
prepared = ResearchLayerAdapter(root).prepare_strategy(strategy_path)
```

테스트:

```powershell
python -m pytest
```

## 4. 주의사항

- `market_data_mode=simulation` strategy를 운영 배포 승인으로 해석하지 않습니다.
- `deployment_approved`, `approved`, `strategy_approved`는 구형 artifact 읽기
  호환에만 사용합니다.
- `run_pipeline`은 메모리에서 계산하며 `pipeline.main()`의 publish 단계를
  호출하지 않습니다.
- Optuna와 Monte Carlo 산출물은 연구용이며 자동 승인이나 배포를 수행하지
  않습니다.
- strategy의 `config_hash`, `data_hash`, `market_data_mode`, 종목 부분집합이
  현재 Research 설정과 맞지 않으면 실행을 거부합니다.
