import { buildClosedPositions, enrichOpenPositions } from "./pnl";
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

export interface DashboardSource {
  environment: Environment;
  preview: boolean;
  now: Date;
  staleSeconds: number;
  deployments: DeploymentRow[];
  engines: EngineStatusRow[];
  orders: OrderRow[];
  fills: FillRow[];
  positions: PositionRow[];
  events: EngineEventRow[];
  audits: StrategyAuditRow[];
}

export function buildDashboardData(source: DashboardSource): DashboardData {
  const closedPositions = buildClosedPositions(source.fills);
  const openPositions = enrichOpenPositions(source.positions, source.engines);
  const unrealizedValues = openPositions.map((item) => item.unrealizedPnl);
  const hasUnknownUnrealized = unrealizedValues.some((value) => value === null);
  const nowMs = source.now.getTime();

  return {
    environment: source.environment,
    preview: source.preview,
    generatedAt: source.now.toISOString(),
    activeDeployment:
      source.deployments.find((item) => item.status === "active") ?? null,
    engines: source.engines.map((engine) => {
      const ageSeconds = Math.max(
        0,
        Math.floor(
          (nowMs - new Date(engine.heartbeat_at).getTime()) / 1000,
        ),
      );
      return {
        ...engine,
        ageSeconds,
        stale: ageSeconds > source.staleSeconds,
      };
    }),
    orders: source.orders,
    fills: source.fills.slice(0, 100),
    openPositions,
    closedPositions,
    events: source.events,
    audits: source.audits,
    realizedPnl: closedPositions.reduce(
      (total, item) => total + item.realizedPnl,
      0,
    ),
    unrealizedPnl: hasUnknownUnrealized
      ? null
      : openPositions.reduce(
          (total, item) => total + (item.unrealizedPnl ?? 0),
          0,
        ),
  };
}
