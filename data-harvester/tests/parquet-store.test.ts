import assert from "node:assert/strict";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";

import {
  LocalDatasetStore,
  ParquetStore
} from "../src/parquet-store.js";
import { parseKisTimestamp } from "../src/time.js";
import { makeConfig } from "./helpers.js";

test("Parquet을 저장하고 timestamp 기준으로 병합 갱신한다", async (context) => {
  const root = await fs.mkdtemp(`${os.tmpdir()}\\stockpulse-parquet-`);
  context.after(() => fs.rm(root, { recursive: true, force: true }));
  const config = makeConfig(root);
  const store = new ParquetStore(config);

  await store.mergeBars("005930", [
    {
      timestamp: parseKisTimestamp("20260611", "090000"),
      open: 70000,
      high: 70500,
      low: 69900,
      close: 70400,
      volume: 1000
    }
  ]);
  const merged = await store.mergeBars("005930", [
    {
      timestamp: parseKisTimestamp("20260611", "090000"),
      open: 70000,
      high: 70600,
      low: 69900,
      close: 70500,
      volume: 1100
    },
    {
      timestamp: parseKisTimestamp("20260611", "091500"),
      open: 70500,
      high: 71000,
      low: 70300,
      close: 70900,
      volume: 900
    }
  ]);

  assert.equal(merged.length, 2);
  assert.equal(merged[0]?.close, 70500);
  assert.equal(merged[0]?.volume, 1100);
  assert.equal(merged[1]?.timestamp.toISOString(), "2026-06-11T09:15:00.000Z");
  await fs.access(path.join(root, "data", "005930", "15m.parquet"));
  assert.ok(store instanceof LocalDatasetStore);
  assert.match(
    await store.hashBars("005930"),
    /^[a-f0-9]{64}$/
  );
  assert.equal(
    store.canonicalKey("005930"),
    "datasets/canonical/005930/15m.parquet"
  );
});

test("검증 실패 중 기존 Parquet 원본을 보존한다", async (context) => {
  const root = await fs.mkdtemp(`${os.tmpdir()}\\stockpulse-preserve-`);
  context.after(() => fs.rm(root, { recursive: true, force: true }));
  const store = new LocalDatasetStore(makeConfig(root));
  const original = {
    timestamp: parseKisTimestamp("20260611", "090000"),
    open: 70000,
    high: 70500,
    low: 69900,
    close: 70400,
    volume: 1000
  };
  await store.mergeBars("005930", [original]);
  const beforeHash = await store.hashBars("005930");

  await assert.rejects(
    store.mergeBars("005930", [{
      ...original,
      high: 69000
    }]),
    /OHLCV 검증/
  );

  assert.equal(await store.hashBars("005930"), beforeHash);
  assert.deepEqual(await store.readBars("005930"), [original]);
});

test("종목 key traversal을 차단한다", async () => {
  const store = new LocalDatasetStore(
    makeConfig("C:\\tmp\\stockpulse-key-traversal")
  );

  await assert.rejects(
    store.readBars("../outside"),
    /storage key/
  );
});
