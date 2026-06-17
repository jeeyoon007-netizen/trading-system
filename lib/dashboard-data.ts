import "server-only";

import { buildDashboardData } from "./dashboard-model";
import { createPreviewData } from "./preview-data";
import { createSupabaseReadClient } from "./supabase";
import type {
  DashboardData,
  DeploymentRow,
  EngineEventRow,
  EngineStatusRow,
  Environment,
  FillRow,
  OrderRow,
  PositionRow,
  StrategyAuditRow,
} from "./types";

export async function loadDashboardData(): Promise<DashboardData> {
  if (process.env.DASHBOARD_PREVIEW_MODE === "true") {
    return createPreviewData();
  }

  const environment = parseEnvironment(
    process.env.DASHBOARD_ENVIRONMENT ?? "paper",
  );
  const staleSeconds = parsePositiveNumber(
    process.env.DASHBOARD_STALE_SECONDS,
    120,
  );
  const client = createSupabaseReadClient();
  const filter = `eq.${environment}`;
  const [
    deployments,
    engines,
    orders,
    fills,
    positions,
    events,
    audits,
  ] = await Promise.all([
    client.select<DeploymentRow>("dashboard_deployments", {
      environment: filter,
      status: "eq.active",
      order: "activated_at.desc",
      limit: "1",
    }),
    client.select<EngineStatusRow>("dashboard_engine_status", {
      environment: filter,
      order: "heartbeat_at.desc",
    }),
    client.select<OrderRow>("dashboard_orders", {
      environment: filter,
      order: "submitted_at.desc",
      limit: "50",
    }),
    client.selectAll<FillRow>("dashboard_fills", {
      environment: filter,
      order: "filled_at.desc",
    }),
    client.select<PositionRow>("dashboard_positions", {
      environment: filter,
      order: "reconciled_at.desc",
      limit: "100",
    }),
    client.select<EngineEventRow>("dashboard_engine_events", {
      environment: filter,
      order: "created_at.desc",
      limit: "50",
    }),
    client.select<StrategyAuditRow>("dashboard_strategy_audits", {
      order: "created_at.desc",
      limit: "20",
    }),
  ]);

  return buildDashboardData({
    environment,
    preview: false,
    now: new Date(),
    staleSeconds,
    deployments,
    engines,
    orders,
    fills,
    positions,
    events,
    audits,
  });
}

function parseEnvironment(value: string): Environment {
  if (value === "development" || value === "paper" || value === "production") {
    return value;
  }
  throw new Error(`지원하지 않는 Dashboard 환경입니다: ${value}`);
}

function parsePositiveNumber(value: string | undefined, fallback: number): number {
  if (!value) {
    return fallback;
  }
  const parsed = Number(value);
  if (!Number.isFinite(parsed) || parsed <= 0) {
    throw new Error("DASHBOARD_STALE_SECONDS는 양수여야 합니다.");
  }
  return parsed;
}
