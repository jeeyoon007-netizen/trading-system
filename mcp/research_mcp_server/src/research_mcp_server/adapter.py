"""Adapter that invokes the existing StockPulse Research Layer."""

from __future__ import annotations

import copy
import hashlib
import importlib
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

from research_mcp_server.paths import PathPolicy


@dataclass(frozen=True)
class PreparedResearch:
    config: Any
    stock_dfs: dict[str, Any]
    patterns: dict[str, dict[int, list[Any]]]
    market: dict[int, Any]


class ResearchLayerAdapter:
    """Thin, read-only invocation layer over existing research modules."""

    def __init__(self, research_root: Path) -> None:
        self.paths = PathPolicy(research_root)
        self.research_root = self.paths.research_root
        self.pipeline, self.schemas = self._load_research_modules()

    def prepare_strategy(self, strategy_path: str) -> PreparedResearch:
        path = self.paths.resolve_json(strategy_path, label="strategy_path")
        base_path = self.research_root / "config.json"
        config = self.schemas.ResearchConfig.from_file(base_path)
        strategy = self.schemas.StrategyConfig.from_artifact_json(
            path.read_text(encoding="utf-8"),
            legacy_market_data_mode=config.market_analysis.data_mode,
        )
        self._assert_read_only_config(config)
        self._verify_strategy_provenance(strategy, base_path, config)
        config = self._apply_strategy(config, strategy)
        return self.prepare_config(config)

    def prepare_config_path(self, config_path: str) -> tuple[Path, PreparedResearch]:
        path = self.paths.resolve_json(config_path, label="config_path")
        config = self.schemas.ResearchConfig.from_file(path)
        self._assert_read_only_config(config)
        return path, self.prepare_config(config)

    def prepare_config(self, config: Any) -> PreparedResearch:
        stock_dfs = self.pipeline.step_1_load_data(config)
        stock_dfs = self.pipeline.step_2_compute_indicators(stock_dfs, config)
        patterns = self.pipeline.step_3_chart_patterns(stock_dfs, config)
        market = self.pipeline.step_4_market_analysis(stock_dfs, config)
        return PreparedResearch(
            config=config,
            stock_dfs=stock_dfs,
            patterns=patterns,
            market=market,
        )

    def run_backtest(self, prepared: PreparedResearch) -> Any:
        return self.pipeline.run_portfolio_backtest(
            prepared.stock_dfs,
            prepared.patterns,
            prepared.market,
            prepared.config,
        )

    def run_wfo(self, prepared: PreparedResearch) -> Any:
        return self.pipeline.walk_forward_optimization(
            prepared.stock_dfs,
            prepared.patterns,
            prepared.market,
            prepared.config,
        )

    def run_failure_analysis(
        self,
        prepared: PreparedResearch,
        backtest_result: Any,
    ) -> Any:
        return self.pipeline.step_7_failure_analysis(
            backtest_result,
            prepared.stock_dfs,
            prepared.config,
        )

    def run_optuna(
        self,
        *,
        trials: int,
        study_name: str,
    ) -> dict[str, Any]:
        config = self.schemas.ResearchConfig.from_file(
            self.research_root / "config.json"
        )
        self._assert_read_only_config(config)
        optimizer_module = importlib.import_module("optimization.optimizer")
        module_root = Path(optimizer_module.__file__).resolve().parents[1]
        if module_root != self.research_root:
            raise ImportError(
                "Imported optimization module is not from configured "
                "Research Layer"
            )
        runner = optimizer_module.OptimizationRunner(
            research_root=self.research_root,
            pipeline_module=self.pipeline,
            schemas_module=self.schemas,
        )
        return runner.run(
            trials=trials,
            study_name=study_name,
            base_config=config,
        )

    def run_montecarlo(
        self,
        *,
        candidate_path: str,
        simulations: int,
    ) -> dict[str, Any]:
        path = self.paths.resolve_json(
            candidate_path,
            label="candidate_path",
        )
        config = self.schemas.ResearchConfig.from_file(
            self.research_root / "config.json"
        )
        self._assert_read_only_config(config)
        validation_module = importlib.import_module(
            "validation.montecarlo"
        )
        module_root = Path(validation_module.__file__).resolve().parents[1]
        if module_root != self.research_root:
            raise ImportError(
                "Imported validation module is not from configured "
                "Research Layer"
            )
        validator = validation_module.MonteCarloValidator(
            research_root=self.research_root,
            pipeline_module=self.pipeline,
            schemas_module=self.schemas,
        )
        return validator.run(
            candidate_path=path,
            simulations=simulations,
        )

    def read_project_state(self) -> dict[str, Any]:
        latest = self._read_json_if_exists(
            self.research_root / "outputs" / "latest_run.json"
        )
        current = self._read_json_if_exists(
            self.research_root / "outputs" / "current.json"
        )
        current_manifest = self._current_manifest(current)
        strategy = self._current_strategy(current)
        version = (
            self._read_state_version()
            or strategy.get("code_version")
            or strategy.get("version")
        )
        if not version:
            version = self._read_pyproject_version() or "unknown"

        gate_value = self._research_gate_value(current, current_manifest)
        gate_status = (
            "passed"
            if gate_value is True
            else "failed"
            if gate_value is False
            else "unknown"
        )
        return {
            "current_version": str(version),
            "current_phase": self._read_current_phase(),
            "research_gate_status": gate_status,
            "research_gate_passed": gate_value,
            "recent_execution_metrics": current_manifest.get("metrics", {}),
            "latest_run_id": latest.get("run_id"),
            "latest_run_status": latest.get("status"),
        }

    def _load_research_modules(self) -> tuple[ModuleType, ModuleType]:
        root_text = str(self.research_root)
        if root_text not in sys.path:
            sys.path.insert(0, root_text)
        pipeline = importlib.import_module("pipeline")
        schemas = importlib.import_module("schemas")
        pipeline_root = Path(pipeline.__file__).resolve().parent
        if pipeline_root != self.research_root:
            raise ImportError(
                "Imported pipeline module is not from configured Research Layer"
            )
        return pipeline, schemas

    def _assert_read_only_config(self, config: Any) -> None:
        if config.market_analysis.data_mode != "simulation":
            raise PermissionError(
                "Research MCP only permits market_analysis.data_mode=simulation"
            )
        data_dir = self.paths.resolve_directory(
            config.data_dir,
            label="config.data_dir",
        )
        self.paths.resolve_directory(
            config.output_dir,
            label="config.output_dir",
        )
        for stock_code in config.target_stocks:
            data_path = (
                data_dir / stock_code / f"{config.timeframe}.parquet"
            ).resolve(strict=True)
            self.paths.assert_within_root(
                data_path,
                label=f"data file for {stock_code}",
            )
            if not data_path.is_file() or data_path.suffix.lower() != ".parquet":
                raise ValueError(
                    f"data file for {stock_code} must be an existing Parquet file"
                )

    def _verify_strategy_provenance(
        self,
        strategy: Any,
        config_path: Path,
        config: Any,
    ) -> None:
        if strategy.config_hash_scheme == "resolved_config_v1":
            config_hash = self.pipeline.resolved_config_hash(config)
        elif strategy.config_hash_scheme == "file_bytes_v1":
            config_hash = self._sha256(config_path)
        else:
            raise ValueError(
                "unsupported strategy config_hash_scheme: "
                f"{strategy.config_hash_scheme}"
            )
        if strategy.config_hash.lower() != config_hash:
            raise ValueError(
                "strategy config_hash does not match the current Research "
                "Layer config.json"
            )
        _, data_hash = self.pipeline.build_data_manifest(config)
        if strategy.data_hash.lower() != data_hash.lower():
            raise ValueError(
                "strategy data_hash does not match the configured research data"
            )
        if strategy.market_data_mode != config.market_analysis.data_mode:
            raise ValueError(
                "strategy market_data_mode does not match config.json"
            )
        configured = set(config.target_stocks)
        requested = set(strategy.target_stocks)
        if not requested or not requested.issubset(configured):
            raise ValueError(
                "strategy target_stocks must be a non-empty subset of config.json"
            )

    def _apply_strategy(self, base_config: Any, strategy: Any) -> Any:
        config = copy.deepcopy(base_config)
        config.target_stocks = list(strategy.target_stocks)

        entry = strategy.entry_rules
        config.wyckoff.min_confidence = entry.wyckoff_min_confidence
        config.wyckoff.volume_spike_ratio = entry.volume_spike_ratio
        config.indicators.mfi_oversold = entry.mfi_oversold_threshold
        config.indicators.mfi_overbought = entry.mfi_overbought_threshold
        config.indicators.adx_trend_threshold = entry.adx_trend_threshold
        config.indicators.adx_sideways_threshold = entry.adx_sideways_threshold

        exit_rules = strategy.exit_rules
        config.backtest.stop_loss_atr_multiplier = (
            exit_rules.stop_loss_atr_multiplier
        )
        config.backtest.take_profit_atr_multiplier = (
            exit_rules.take_profit_atr_multiplier
        )
        config.backtest.order_timeout_bars = exit_rules.order_timeout_bars
        config.backtest.max_holding_bars = exit_rules.max_holding_bars

        veto = strategy.veto_rules
        config.market_analysis.market_macro_risk_score_limit = (
            veto.market_macro_risk_score_limit
        )
        config.market_analysis.credit_deposit_ratio_limit = (
            veto.credit_deposit_ratio_limit
        )
        config.market_analysis.confidence_boost_on_program = (
            veto.program_trading_confidence_boost
        )

        sizing = strategy.position_sizing
        config.backtest.max_position_size_ratio = sizing.max_position_size_ratio
        config.market_analysis.sector_mismatch_position_ratio = (
            sizing.sector_mismatch_ratio
        )
        config.backtest.slippage_bps = sizing.slippage_bps
        config.backtest.commission_rate = sizing.commission_rate
        config.backtest.sell_tax_rate = sizing.sell_tax_rate
        config.backtest.allow_fractional_shares = (
            sizing.allow_fractional_shares
        )
        config.backtest.allow_short_selling = sizing.allow_short_selling

        return self.schemas.ResearchConfig.model_validate(
            config.model_dump(mode="python")
        )

    def _current_strategy(self, current: dict[str, Any]) -> dict[str, Any]:
        run_path = current.get("run_path")
        if not isinstance(run_path, str):
            return {}
        try:
            path = self.paths.resolve_json(
                f"outputs/{run_path}/strategy.json",
                label="current strategy",
            )
        except (FileNotFoundError, ValueError):
            return {}
        return self._read_json_if_exists(path)

    def _current_manifest(self, current: dict[str, Any]) -> dict[str, Any]:
        manifest_path = current.get("manifest")
        if not isinstance(manifest_path, str):
            return {}
        try:
            path = self.paths.resolve_json(
                f"outputs/{manifest_path}",
                label="current manifest",
            )
        except (FileNotFoundError, ValueError):
            return {}
        return self._read_json_if_exists(path)

    def _read_state_version(self) -> str | None:
        path = self.research_root / "project_state.md"
        if not path.exists():
            return None
        metadata = self._read_state_metadata(path)
        if metadata.get("stockpulse_version"):
            return metadata["stockpulse_version"]
        lines = path.read_text(encoding="utf-8").splitlines()
        for index, line in enumerate(lines):
            if line.strip().lower() == "## version" and index + 1 < len(lines):
                return lines[index + 1].strip().strip("`")
        for line in lines:
            if "버전은 `" in line:
                value = line.split("버전은 `", 1)[1].split("`", 1)[0].strip()
                if value:
                    return value
        return None

    def _read_current_phase(self) -> str:
        path = self.research_root / "project_state.md"
        if not path.exists():
            return "unknown"
        metadata = self._read_state_metadata(path)
        if metadata.get("stockpulse_current_phase"):
            return metadata["stockpulse_current_phase"]
        lines = path.read_text(encoding="utf-8").splitlines()
        for index, line in enumerate(lines):
            if (
                line.strip().lower() == "## current phase"
                and index + 1 < len(lines)
            ):
                return (
                    lines[index + 1]
                    .strip()
                    .replace("**", "")
                    .replace("—", "-")
                )
        for line in lines:
            if line.startswith("버전은 `") and "Stage " in line:
                phase = line.split("Stage ", 1)[1].split(" ", 1)[0].strip()
                if phase:
                    return f"Stage {phase}"
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("- [") and "Stage " in stripped:
                phase = stripped.split("Stage ", 1)[1].split(" ", 1)[0].strip()
                if phase:
                    return f"Stage {phase}"
        return "unknown"

    @staticmethod
    def _read_state_metadata(path: Path) -> dict[str, str]:
        metadata: dict[str, str] = {}
        for line in path.read_text(encoding="utf-8").splitlines()[:12]:
            key, separator, value = line.partition(":")
            normalized = key.strip().lower()
            if (
                separator
                and normalized
                in {"stockpulse_version", "stockpulse_current_phase"}
                and value.strip()
            ):
                metadata[normalized] = value.strip().strip("`")
        return metadata

    def _read_pyproject_version(self) -> str | None:
        path = self.research_root / "pyproject.toml"
        if not path.exists():
            return None
        import tomllib

        with path.open("rb") as handle:
            payload = tomllib.load(handle)
        value = payload.get("project", {}).get("version")
        return str(value) if value is not None else None

    @staticmethod
    def _research_gate_value(
        current: dict[str, Any],
        manifest: dict[str, Any],
    ) -> bool | None:
        for payload in (current, manifest):
            for key in (
                "research_gate_passed",
                "deployment_approved",
                "approved",
            ):
                value = payload.get(key)
                if isinstance(value, bool):
                    return value
            metrics = payload.get("metrics", {})
            for key in ("research_gate_passed", "strategy_approved"):
                value = metrics.get(key)
                if isinstance(value, bool):
                    return value
        return None

    @staticmethod
    def _read_json_if_exists(path: Path) -> dict[str, Any]:
        if not path.is_file():
            return {}
        with path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
        return payload if isinstance(payload, dict) else {}

    @staticmethod
    def _sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
