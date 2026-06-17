export type Environment = "development" | "paper" | "production";

export interface DeploymentRow {
  id: string;
  environment: Environment;
  status: string;
  activated_at: string | null;
  run_id: string;
  schema_version: string;
  code_version: string;
  market_data_mode: string;
}

export interface OrderRow {
  id: string;
  deployment_id: string;
  environment: Environment;
  broker: string;
  broker_order_id: string;
  symbol: string;
  side: "buy" | "sell";
  order_type: "market" | "limit";
  quantity: number;
  limit_price: number | null;
  status: string;
  filled_quantity: number;
  average_fill_price: number | null;
  rejection_reason: string | null;
  submitted_at: string;
  updated_at: string;
}

export interface FillRow {
  id: string;
  order_id: string;
  deployment_id: string;
  environment: Environment;
  broker: string;
  symbol: string;
  side: "buy" | "sell";
  quantity: number;
  price: number;
  filled_at: string;
}

export interface PositionRow {
  id: string;
  deployment_id: string;
  environment: Environment;
  broker: string;
  symbol: string;
  quantity: number;
  average_price: number | null;
  status: "open" | "closed";
  reconciled_at: string;
}

export interface EngineStatusRow {
  engine_id: string;
  deployment_id: string;
  environment: Environment;
  state: string;
  broker: string;
  symbol: string | null;
  strategy_run_id: string | null;
  last_price: number | null;
  heartbeat_at: string;
  last_event_type: "fsm_transition" | "error" | null;
  last_event_state: string | null;
  last_error_code: string | null;
  last_event_message: string | null;
  last_event_at: string | null;
}

export interface EngineEventRow {
  id: number;
  deployment_id: string;
  engine_id: string;
  symbol: string;
  event_type: "fsm_transition" | "error";
  from_state: string | null;
  to_state: string | null;
  error_code: string | null;
  message: string | null;
  created_at: string;
}

export interface StrategyAuditRow {
  id: string;
  strategy_id: string;
  version: string;
  run_id: string;
  created_at: string;
  parameters: any;
  performance_metrics: any;
  validation_status: string;
  report_url: string | null;
  heatmap_url: string | null;
}

export interface ClosedPosition {
  key: string;
  broker: string;
  symbol: string;
  direction: "long" | "short";
  quantity: number;
  averageEntryPrice: number;
  averageExitPrice: number;
  realizedPnl: number;
  openedAt: string;
  closedAt: string;
}

export interface OpenPosition extends PositionRow {
  lastPrice: number | null;
  unrealizedPnl: number | null;
}

export interface EngineStatus extends EngineStatusRow {
  stale: boolean;
  ageSeconds: number;
}

export interface DashboardData {
  environment: Environment;
  preview: boolean;
  generatedAt: string;
  activeDeployment: DeploymentRow | null;
  engines: EngineStatus[];
  orders: OrderRow[];
  fills: FillRow[];
  openPositions: OpenPosition[];
  closedPositions: ClosedPosition[];
  events: EngineEventRow[];
  audits: StrategyAuditRow[];
  realizedPnl: number;
  unrealizedPnl: number | null;
}
