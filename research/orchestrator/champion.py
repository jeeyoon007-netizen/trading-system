"""연구 Champion 포인터와 Paper 활성 배포 전환."""

from __future__ import annotations

import hashlib
import json
import math
import os
import time
from pathlib import Path
from typing import Any

from live_engine.operational import (
    DeploymentEnvironment,
    SupabaseOperationalStore,
)


class ChampionManager:
    def __init__(
        self,
        *,
        research_root: Path,
        supabase_url: str | None = None,
        supabase_api_key: str | None = None,
        research_jwt: str | None = None,
        approval_jwt: str | None = None,
    ) -> None:
        self.research_root = research_root.resolve()
        self.pointer_path = self.research_root / "outputs" / "research_champion.json"
        self.research_store = (
            SupabaseOperationalStore(
                url=supabase_url,
                api_key=supabase_api_key,
                access_token=research_jwt,
            )
            if supabase_url and supabase_api_key and research_jwt
            else None
        )
        self.approval_store = (
            SupabaseOperationalStore(
                url=supabase_url,
                api_key=supabase_api_key,
                access_token=approval_jwt,
            )
            if supabase_url and supabase_api_key and approval_jwt
            else None
        )

    def consider(self, run_dir: Path) -> dict[str, Any]:
        run_dir = run_dir.resolve()
        strategy_path = run_dir / "strategy.json"
        manifest_path = run_dir / "manifest.json"
        strategy = json.loads(strategy_path.read_text(encoding="utf-8"))
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        validation = manifest.get("validation", {})
        if not validation.get("research_gate_passed", False):
            return {"promoted": False, "reason": "research_gate_failed"}
        score = _score(validation)
        current = self._read_pointer()
        if current and score <= float(current.get("score", -math.inf)) + 0.05:
            return {"promoted": False, "reason": "improvement_not_significant"}
        payload = {
            "schema_version": "1.0.0",
            "run_id": strategy["run_id"],
            "strategy_path": strategy_path.relative_to(
                self.research_root
            ).as_posix(),
            "manifest_path": manifest_path.relative_to(
                self.research_root
            ).as_posix(),
            "sha256": hashlib.sha256(strategy_path.read_bytes()).hexdigest(),
            "score": score,
            "paper_deployment_id": None,
        }
        if self.research_store and self.approval_store:
            version = self.research_store.get_strategy_version_by_run_id(
                strategy["run_id"]
            )
            if version is None:
                version = self.research_store.register_strategy_version(
                    {
                        "run_id": strategy["run_id"],
                        "artifact_path": payload["strategy_path"],
                        "sha256": payload["sha256"],
                        "schema_version": strategy["schema_version"],
                        "code_version": strategy["code_version"],
                        "market_data_mode": strategy["market_data_mode"],
                        "research_gate_passed": True,
                        "validation_result": validation,
                    }
                )
            active = _matching_paper_deployment(
                self.approval_store,
                version["id"],
            )
            if active is None:
                deployment = self.approval_store.create_deployment(
                    environment=DeploymentEnvironment.PAPER,
                    strategy_version_id=version["id"],
                    reason="Champion-Challenger 자동 연구 승격",
                )
                active = self.approval_store.activate_deployment(
                    deployment_id=deployment["id"],
                    activated_by="stockpulse-orchestrator",
                )
            payload["paper_deployment_id"] = active["id"]
        self.pointer_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.pointer_path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        _replace_file(temporary, self.pointer_path)
        return {"promoted": True, **payload}

    def _read_pointer(self) -> dict[str, Any] | None:
        if not self.pointer_path.is_file():
            return None
        payload = json.loads(self.pointer_path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else None


def _score(validation: dict[str, Any]) -> float:
    performance = validation.get("performance", {})
    robustness = validation.get("robustness") or {}
    sharpe = float(performance.get("sharpe") or 0.0)
    mdd = float(performance.get("mdd") or 1.0)
    profit_factor = max(0.0, float(performance.get("profit_factor") or 0.0))
    robustness_score = float(robustness.get("score") or 0.0) / 100.0
    return sharpe - 2.0 * mdd + 0.25 * math.log1p(profit_factor) + robustness_score


def _matching_paper_deployment(
    store: SupabaseOperationalStore,
    strategy_version_id: str,
) -> dict[str, Any] | None:
    try:
        active = store.get_active_deployment(DeploymentEnvironment.PAPER)
    except LookupError:
        return None
    if active.strategy_version_id != strategy_version_id:
        return None
    return {"id": active.deployment_id}


def _replace_file(source: Path, target: Path) -> None:
    for attempt in range(5):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == 4:
                target.write_bytes(source.read_bytes())
                try:
                    source.unlink(missing_ok=True)
                except PermissionError:
                    pass
                return
            time.sleep(0.05 * (attempt + 1))
