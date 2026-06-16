import assert from "node:assert/strict";
import test from "node:test";

import { MirroredStore } from "../src/supabase-store.js";
import { LocalDatasetStore } from "../src/parquet-store.js";
import { createStore } from "../src/store-factory.js";
import { makeConfig } from "./helpers.js";

test("Supabase credential이 없으면 LocalDatasetStore만 사용한다", () => {
  const store = createStore(makeConfig("C:\\tmp\\stockpulse-local-store"), null);
  assert.ok(store instanceof LocalDatasetStore);
});

test("Supabase credential이 있으면 MirroredStore를 사용한다", () => {
  const store = createStore(
    makeConfig("C:\\tmp\\stockpulse-mirrored-store"),
    {
      url: "https://project.supabase.co",
      serviceRoleKey: "service-role-key",
      table: "kis_ohlcv",
      batchSize: 500
    }
  );
  assert.ok(store instanceof MirroredStore);
});
