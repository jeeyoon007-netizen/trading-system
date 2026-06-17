"""일간 데이터 검증과 연구 승격 오케스트레이션."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any

from orchestrator.champion import ChampionManager
from orchestrator.config import OrchestratorSettings
from orchestrator.features import build_feature_dataset
from orchestrator.guardrails import assert_paper_only_environment
from orchestrator.kakao import KakaoNotifier, KakaoTokenStore
from orchestrator.slack import SlackNotifier
from orchestrator.notifier import NotificationManager
from orchestrator.market_data import KisPaperSupplyClient, PyKrxSupplyClient
from orchestrator.metadata import AutomationMetadataStore
from orchestrator.r2 import R2Archive


class ResearchAutomationOrchestrator:
    def __init__(
        self,
        settings: OrchestratorSettings,
        *,
        kis_client: Any | None = None,
        krx_client: Any | None = None,
        r2: Any | None = None,
        notifier: Any | None = None,
        champion: Any | None = None,
        metadata: Any | None = None,
    ) -> None:
        self.settings = settings
        self.kis_client = kis_client or KisPaperSupplyClient(
            app_key=settings.kis_mock_app_key,
            app_secret=settings.kis_mock_app_secret,
        )
        self.krx_client = krx_client or PyKrxSupplyClient(
            krx_id=settings.krx_id,
            krx_password=settings.krx_password,
        )
        self.r2 = r2 or R2Archive(
            account_id=settings.r2_account_id,
            access_key_id=settings.r2_access_key_id,
            secret_access_key=settings.r2_secret_access_key,
            bucket=settings.r2_bucket,
            prefix=settings.r2_prefix,
        )
        token_store = KakaoTokenStore(
            settings.state_root / "kakao_tokens.json"
        )
        _seed_kakao_tokens(token_store)
        self.notifier = notifier
        if self.notifier is None:
            kakao_notifier = None
            if settings.kakao_rest_api_key:
                kakao_notifier = KakaoNotifier(
                    rest_api_key=settings.kakao_rest_api_key,
                    redirect_uri=settings.kakao_redirect_uri,
                    client_secret=settings.kakao_client_secret,
                    token_store=token_store,
                )
            slack_notifier = SlackNotifier(bot_token=settings.slack_bot_token) if settings.slack_bot_token else None
            self.notifier = NotificationManager(kakao=kakao_notifier, slack=slack_notifier)
        self.champion = champion or ChampionManager(
            research_root=settings.research_root,
            supabase_url=settings.supabase_url,
            supabase_api_key=settings.supabase_api_key,
            research_jwt=settings.supabase_research_jwt,
            approval_jwt=settings.supabase_approval_jwt,
        )
        self.metadata = metadata or (
            AutomationMetadataStore(
                url=settings.supabase_url,
                api_key=settings.supabase_api_key,
                access_token=settings.supabase_research_jwt,
            )
            if (
                settings.supabase_url
                and settings.supabase_api_key
                and settings.supabase_research_jwt
            )
            else None
        )

    def run_daily(self, business_date: date) -> dict[str, Any]:
        assert_paper_only_environment()
        stock_codes = self._stock_codes()
        metadata_run_id = (
            self.metadata.start_run(
                business_date.isoformat(),
                len(stock_codes),
            )
            if self.metadata
            else None
        )
        try:
            kis_supply = self.kis_client.fetch(
                stock_codes,
                business_date.isoformat(),
            )
            krx_supply = self.krx_client.fetch(
                business_date.isoformat(),
                stock_codes,
            )
            feature_path, manifest_path, qa = build_feature_dataset(
                business_date=business_date,
                raw_root=self.settings.research_root.parent
                / "data"
                / "harvest"
                / "raw",
                canonical_root=self.settings.data_root / "kis",
                output_root=self.settings.data_root / "features",
                stock_codes=stock_codes,
                kis_supply=kis_supply,
                krx_supply=krx_supply,
            )
            archives = [
                self.r2.upload_file(
                    feature_path,
                    f"datasets/features/{feature_path.name}",
                    content_type="application/vnd.apache.parquet",
                ),
                self.r2.upload_file(
                    manifest_path,
                    f"datasets/features/{manifest_path.name}",
                    content_type="application/json",
                ),
            ]
            if self.metadata and metadata_run_id:
                self.metadata.record_quality(
                    run_id=metadata_run_id,
                    report=qa,
                    manifest_path=archives[1]["key"],
                    manifest_sha256=archives[1]["sha256"],
                )
            research = self._run_research(stock_codes)
            research_archives = self._archive_research_run(research)
            archives.extend(research_archives)
            promotion: dict[str, Any] = {
                "promoted": False,
                "reason": "qa_failed" if not qa["qa_pass"] else "research_not_ready",
            }
            if qa["qa_pass"] and research.get("run_dir"):
                promotion = self.champion.consider(Path(research["run_dir"]))
            if not qa["qa_pass"]:
                self._alert(
                    "데이터 불일치 경고",
                    (
                        f"{business_date.isoformat()} 코드 불일치율 "
                        f"{qa['code_mismatch_rate']:.2%}, 수급 최대 오차율 "
                        f"{qa['max_supply_error_rate']:.2%}"
                    ),
                    metadata_run_id=metadata_run_id,
                    channel="#harvest",
                )
            result = {
                "status": "success",
                "business_date": business_date.isoformat(),
                "symbols": len(stock_codes),
                "qa": qa,
                "archives": archives,
                "research": research,
                "promotion": promotion,
            }
            if self.metadata and metadata_run_id:
                self.metadata.finish_run(
                    metadata_run_id,
                    status="success",
                    qa_pass=qa["qa_pass"],
                    research_run_id=research.get("run_id"),
                    promotion=promotion,
                )

            # 성공 보고 알림 발송 (보완 제안 1)
            promo_msg = "Champion 승격 성공" if promotion.get("promoted") else f"Champion 승격 미대상 ({promotion.get('reason')})"
            qa_msg = "Pass" if qa["qa_pass"] else "Fail"
            success_message = (
                f"일간 프로세스가 성공적으로 완료되었습니다.\n"
                f"- 기준일: {business_date.isoformat()}\n"
                f"- 수집 종목 수: {len(stock_codes)}개\n"
                f"- 데이터 검증(QA): {qa_msg}\n"
                f"- 전략 승격: {promo_msg}"
            )
            self._alert("일간 프로세스 완료 보고", success_message, metadata_run_id=metadata_run_id, channel="#daily-report")

            return result
        except Exception as exc:
            if self.metadata and metadata_run_id:
                self.metadata.finish_run(
                    metadata_run_id,
                    status="failed",
                    qa_pass=None,
                    research_run_id=None,
                    promotion=None,
                    error=exc,
                )
            self._alert(
                "오케스트레이터 실패",
                f"{type(exc).__name__}: {exc}",
                metadata_run_id=metadata_run_id,
                channel="#critical",
            )
            raise

    def _stock_codes(self) -> list[str]:
        state_path = (
            self.settings.research_root.parent
            / "data-harvester"
            / ".state"
            / "universe.json"
        )
        if state_path.is_file():
            payload = json.loads(state_path.read_text(encoding="utf-8"))
            selected = payload.get("selected_stocks", [])
            if isinstance(selected, list) and selected:
                return [str(code) for code in selected]
        return sorted(
            path.name
            for path in (self.settings.data_root / "kis").iterdir()
            if path.is_dir() and path.name.isdigit() and len(path.name) == 6
        )

    def _run_research(self, stock_codes: list[str]) -> dict[str, Any]:
        runtime_config = self.settings.state_root / "automation_config.json"
        runtime_config.parent.mkdir(parents=True, exist_ok=True)
        runtime_config.write_text(
            json.dumps(
                {
                    "extends": (
                        self.settings.research_root
                        / "profiles"
                        / "automation_4w.json"
                    ).as_posix(),
                    "target_stocks": stock_codes,
                    "market_analysis": {
                        "sector_map": {
                            code: "미분류" for code in stock_codes
                        },
                        "kospi_proxy_codes": stock_codes[:5],
                    },
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        env = {
            **os.environ,
            "STOCKPULSE_CONFIG_PATH": str(runtime_config),
        }
        result = subprocess.run(
            [sys.executable, "-m", "pipeline"],
            cwd=self.settings.research_root,
            env=env,
            capture_output=True,
            text=True,
            timeout=3600,
            check=False,
        )
        latest_path = self.settings.output_root / "latest_run.json"
        latest = (
            json.loads(latest_path.read_text(encoding="utf-8"))
            if latest_path.is_file()
            else {}
        )
        run_id = latest.get("run_id")
        run_dir = self.settings.output_root / "runs" / str(run_id)
        return {
            "return_code": result.returncode,
            "status": latest.get("status"),
            "run_id": run_id,
            "run_dir": str(run_dir) if run_dir.is_dir() else None,
            "stderr_tail": result.stderr[-1000:],
        }

    def _archive_research_run(
        self,
        research: dict[str, Any],
    ) -> list[dict[str, str]]:
        run_dir_value = research.get("run_dir")
        run_id = research.get("run_id")
        if not run_dir_value or not run_id:
            return []
        run_dir = Path(run_dir_value)
        archives: list[dict[str, str]] = []
        for source in sorted(path for path in run_dir.rglob("*") if path.is_file()):
            relative = source.relative_to(run_dir).as_posix()
            archives.append(
                self.r2.upload_file(
                    source,
                    f"artifacts/research/runs/{run_id}/{relative}",
                    content_type=_content_type(source),
                )
            )
        return archives

    def _alert(
        self,
        title: str,
        message: str,
        *,
        metadata_run_id: str | None = None,
        channel: str = "#ops",
    ) -> None:
        try:
            # NotificationManager._send_safe is internal, but NotificationManager routes by channel
            if channel == "#critical":
                self.notifier.notify_critical(title, message)
            elif channel == "#harvest":
                self.notifier.notify_harvest(title, message)
            elif channel == "#daily-report":
                self.notifier.notify_daily_report(title, message)
            elif channel == "#research":
                self.notifier.notify_research(title, message)
            else:
                self.notifier.notify_ops(title, message)
        except Exception as exc:
            if self.metadata and metadata_run_id:
                try:
                    self.metadata.record_event(
                        run_id=metadata_run_id,
                        event_type="alert_failure",
                        severity="warning",
                        message=f"{type(exc).__name__}: {exc}",
                        details={"alert_title": title},
                    )
                except Exception:
                    return
            # 알림 실패가 데이터와 연구 산출물 생성을 되돌리지는 않습니다.
            return


def _seed_kakao_tokens(store: KakaoTokenStore) -> None:
    if store.read():
        return
    access = os.getenv("KAKAO_ACCESS_TOKEN")
    refresh = os.getenv("KAKAO_REFRESH_TOKEN")
    if access:
        store.write(
            {
                "access_token": access,
                "refresh_token": refresh,
            }
        )


def _content_type(path: Path) -> str:
    return {
        ".json": "application/json",
        ".parquet": "application/vnd.apache.parquet",
        ".csv": "text/csv",
        ".txt": "text/plain",
    }.get(path.suffix.lower(), "application/octet-stream")
