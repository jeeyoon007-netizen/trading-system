import assert from "node:assert/strict";
import test from "node:test";

import { SupabaseStore } from "../src/supabase-store.js";
import { parseKisTimestamp } from "../src/time.js";
import { makeConfig } from "./helpers.js";

test("완료 봉을 Supabase REST API에 upsert한다", async () => {
  const requests: Array<{ url: string; init?: RequestInit }> = [];
  const fetchFn: typeof fetch = async (input, init) => {
    requests.push({ url: String(input), init });
    return new Response(null, { status: 201 });
  };
  const store = new SupabaseStore({
    config: makeConfig("C:\\tmp\\stockpulse-supabase-test"),
    credentials: {
      url: "https://project.supabase.co",
      serviceRoleKey: "service-role-key",
      table: "kis_ohlcv",
      batchSize: 500
    },
    fetchFn,
    sleepFn: async () => undefined
  });

  await store.upsertBars("005930", [{
    timestamp: parseKisTimestamp("20260611", "090000"),
    open: 70000,
    high: 70500,
    low: 69900,
    close: 70400,
    volume: 1000
  }]);

  assert.equal(requests.length, 1);
  assert.match(
    requests[0]!.url,
    /\/rest\/v1\/kis_ohlcv\?on_conflict=stock_code%2Ctimeframe_minutes%2Cbar_time$/
  );
  assert.equal(requests[0]!.init?.method, "POST");
  const headers = new Headers(requests[0]!.init?.headers);
  assert.equal(headers.get("prefer"), "resolution=merge-duplicates,return=minimal");
  const rows = JSON.parse(String(requests[0]!.init?.body)) as Array<Record<string, unknown>>;
  assert.equal(rows[0]?.stock_code, "005930");
  assert.equal(rows[0]?.bar_time, "2026-06-11T09:00:00");
  assert.equal(rows[0]?.timeframe_minutes, 15);
});

test("Supabase 4xx 응답은 재시도하지 않는다", async () => {
  let attempts = 0;
  const store = new SupabaseStore({
    config: makeConfig("C:\\tmp\\stockpulse-supabase-error-test"),
    credentials: {
      url: "https://project.supabase.co",
      serviceRoleKey: "service-role-key",
      table: "kis_ohlcv",
      batchSize: 500
    },
    fetchFn: async () => {
      attempts += 1;
      return new Response("missing table", { status: 404 });
    },
    sleepFn: async () => undefined
  });

  await assert.rejects(
    store.upsertBars("005930", [{
      timestamp: parseKisTimestamp("20260611", "090000"),
      open: 70000,
      high: 70500,
      low: 69900,
      close: 70400,
      volume: 1000
    }]),
    /HTTP 404/
  );
  assert.equal(attempts, 1);
});
