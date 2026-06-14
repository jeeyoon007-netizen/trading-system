import assert from "node:assert/strict";
import test from "node:test";

import { buildClosedPositions, enrichOpenPositions } from "../lib/pnl";
import type { EngineStatusRow, FillRow, PositionRow } from "../lib/types";

test("체결 이력으로 종료 포지션과 실현 손익을 계산한다", () => {
  const fills: FillRow[] = [
    fill("1", "buy", 10, 100, "2026-06-11T00:00:00Z"),
    fill("2", "sell", 4, 110, "2026-06-11T01:00:00Z"),
    fill("3", "sell", 6, 120, "2026-06-11T02:00:00Z"),
  ];
  const closed = buildClosedPositions(fills);
  assert.equal(closed.length, 1);
  assert.equal(closed[0].realizedPnl, 160);
  assert.equal(closed[0].averageExitPrice, 116);
});

test("heartbeat 마지막 가격으로 미실현 손익을 계산한다", () => {
  const position: PositionRow = {
    id: "position",
    deployment_id: "deployment",
    environment: "paper",
    broker: "KISPaperBroker",
    symbol: "005930",
    quantity: 10,
    average_price: 70000,
    status: "open",
    reconciled_at: "2026-06-11T00:00:00Z",
  };
  const engine: EngineStatusRow = {
    engine_id: "engine",
    deployment_id: "deployment",
    environment: "paper",
    state: "FILLED",
    broker: "KISPaperBroker",
    symbol: "005930",
    strategy_run_id: "run",
    last_price: 70500,
    heartbeat_at: "2026-06-11T00:00:00Z",
    last_event_type: null,
    last_event_state: null,
    last_error_code: null,
    last_event_message: null,
    last_event_at: null,
  };
  assert.equal(enrichOpenPositions([position], [engine])[0].unrealizedPnl, 5000);
});

function fill(
  id: string,
  side: "buy" | "sell",
  quantity: number,
  price: number,
  filledAt: string,
): FillRow {
  return {
    id,
    order_id: id,
    deployment_id: "deployment",
    environment: "paper",
    broker: "KISPaperBroker",
    symbol: "005930",
    side,
    quantity,
    price,
    filled_at: filledAt,
  };
}
