import assert from "node:assert/strict";
import test from "node:test";

import { buildDashboardData } from "../lib/dashboard-model";
import type { EngineStatusRow, OrderRow } from "../lib/types";

test("빈 운영 데이터를 empty 상태 모델로 만든다", () => {
  const data = buildDashboardData({
    environment: "paper",
    preview: false,
    now: new Date("2026-06-11T00:00:00Z"),
    staleSeconds: 120,
    deployments: [],
    engines: [],
    orders: [],
    fills: [],
    positions: [],
    events: [],
    audits: [],
  });
  assert.equal(data.activeDeployment, null);
  assert.deepEqual(data.orders, []);
  assert.deepEqual(data.openPositions, []);
  assert.deepEqual(data.closedPositions, []);
});

test("heartbeat 임계값을 넘으면 stale로 분류한다", () => {
  const engine = engineRow("2026-06-11T00:00:00Z");
  const data = buildDashboardData({
    environment: "paper",
    preview: false,
    now: new Date("2026-06-11T00:02:01Z"),
    staleSeconds: 120,
    deployments: [],
    engines: [engine],
    orders: [],
    fills: [],
    positions: [],
    events: [],
    audits: [],
  });
  assert.equal(data.engines[0].stale, true);
  assert.equal(data.engines[0].ageSeconds, 121);
});

test("rejected 주문의 오류 사유를 보존한다", () => {
  const order: OrderRow = {
    id: "order",
    deployment_id: "deployment",
    environment: "paper",
    broker: "KISPaperBroker",
    broker_order_id: "broker-order",
    symbol: "005930",
    side: "buy",
    order_type: "market",
    quantity: 1,
    limit_price: null,
    status: "rejected",
    filled_quantity: 0,
    average_fill_price: null,
    rejection_reason: "broker rejected",
    submitted_at: "2026-06-11T00:00:00Z",
    updated_at: "2026-06-11T00:00:01Z",
  };
  const data = buildDashboardData({
    environment: "paper",
    preview: false,
    now: new Date("2026-06-11T00:00:02Z"),
    staleSeconds: 120,
    deployments: [],
    engines: [],
    orders: [order],
    fills: [],
    positions: [],
    events: [],
    audits: [],
  });
  assert.equal(data.orders[0].status, "rejected");
  assert.equal(data.orders[0].rejection_reason, "broker rejected");
});

function engineRow(heartbeatAt: string): EngineStatusRow {
  return {
    engine_id: "engine",
    deployment_id: "deployment",
    environment: "paper",
    state: "IDLE",
    broker: "KISPaperBroker",
    symbol: "005930",
    strategy_run_id: "run",
    last_price: null,
    heartbeat_at: heartbeatAt,
    last_event_type: null,
    last_event_state: null,
    last_error_code: null,
    last_event_message: null,
    last_event_at: null,
  };
}
