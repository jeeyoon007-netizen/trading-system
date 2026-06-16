# Research Optimization

The optimization subsystem discovers parameter candidates that remain robust
under the existing walk-forward optimization (WFO) engine. It is a research
workflow only. It does not approve, deploy, publish, or trade a strategy.

## Configuration

All parameter ranges come from `config.json`:

```json
{
  "optimization": {
    "search_space": {
      "indicators.mfi_period": {
        "type": "int",
        "low": 10,
        "high": 20,
        "step": 2
      },
      "backtest.stop_loss_atr_multiplier": {
        "type": "float",
        "low": 1.25,
        "high": 3.0,
        "step": 0.25
      },
      "wyckoff.trend_consecutive_count": {
        "type": "categorical",
        "choices": [2, 3, 4]
      },
      "backtest.allow_short_selling": {
        "type": "boolean"
      }
    }
  }
}
```

Supported types are `int`, `float`, `categorical`, and `boolean`. Operational
paths such as data locations, live/simulation mode, transaction costs, WFO
window definitions, and approval-related configuration cannot be optimized.
The complete Pydantic configuration is validated after every suggestion.

## Evaluation

Each trial:

1. Applies the suggested values to a validated copy of `ResearchConfig`.
2. Recomputes indicators, patterns, and market analysis with existing engines.
3. Runs the existing WFO engine with the candidate stop-loss and take-profit
   values fixed as a one-item WFO parameter grid.
4. Builds an objective from OOS Sharpe (primary), Profit Factor (secondary),
   and penalties for drawdown, insufficient trades, and failed WFO windows.
5. Computes a separate 0-100 robustness score for candidate ranking.

The robustness score weights are:

- OOS Sharpe: 30%
- Profit Factor: 20%
- Drawdown: 20%
- WFO pass rate: 20%
- Trade count stability: 10%

This score is a ranking aid, not an approval threshold.

## Persistence

Studies use SQLite and are resumed by study name:

```text
artifacts/
|-- optuna/<study_name>.sqlite3
|-- candidates/candidate_001.json ... candidate_020.json
`-- candidate_registry/records/<candidate_id>.json
```

`candidate_001.json` is the highest robustness-ranked candidate across all
completed trials in the named study. Exports contain the top 20, while the
registry retains every completed candidate. Candidate and registry JSON writes
are atomic. Records contain parameters, metrics, objective value, robustness
score, timestamp, study name, and explicit research-only metadata.

## Registry API

```python
from pathlib import Path
from candidate_registry import CandidateRegistry

registry = CandidateRegistry(Path("artifacts/candidate_registry"))
candidate = registry.get("adx_mfi_v1-000042")
top = registry.query(
    study_name="adx_mfi_v1",
    min_robustness_score=60,
    limit=20,
)
```

## Tests

```powershell
python -m pytest
```
