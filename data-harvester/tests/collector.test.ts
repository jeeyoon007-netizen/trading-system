import assert from "node:assert/strict";
import test from "node:test";

import { DataCollector } from "../src/collector.js";
import { parseKisTimestamp } from "../src/time.js";
import type {
  MinuteBar,
  OhlcvBar,
  RunManifest,
  StockCollectionResult
} from "../src/types.js";
import { makeConfig } from "./helpers.js";

function minute(time: string, price: number): MinuteBar {
  return {
    timestamp: parseKisTimestamp("20260611", time),
    open: price,
    high: price + 10,
    low: price - 10,
    close: price + 5,
    volume: 100
  };
}

test("수집기는 완료 봉만 저장하고 manifest를 갱신한다", async () => {
  const config = makeConfig("C:\\tmp\\stockpulse-collector-test");
  const minuteBars = [
    minute("090000", 1000),
    minute("091400", 1010),
    minute("091500", 1020),
    minute("092900", 1030),
    minute("093000", 1040)
  ];
  const stored: OhlcvBar[] = [];
  const raw: OhlcvBar[] = [];
  let manifestResults: StockCollectionResult[] = [];
  let runManifest: RunManifest | null = null;
  const collector = new DataCollector({
    config,
    client: {
      fetchMinuteBars: async () => ({
        bars: minuteBars,
        responseCode: "0",
        message: "정상"
      })
    },
    store: {
      readBars: async () => stored,
      mergeBars: async (_stockCode, incoming) => {
        stored.push(...incoming);
        return stored;
      },
      readRawBars: async () => raw,
      mergeRawBars: async (_stockCode, _date, incoming) => {
        raw.push(...incoming);
        return raw;
      },
      hashBars: async () => "canonical-hash",
      hashRawBars: async () => "raw-hash",
      canonicalKey: () => "datasets/canonical/005930/15m.parquet",
      rawKey: () => "datasets/raw/KIS_OPEN_API/005930/1m/2026-06-11.parquet",
      writeRunManifest: async (manifest) => {
        runManifest = manifest;
      },
      writeQuarantine: async () => undefined,
      updateManifest: async (results) => {
        manifestResults = results;
      }
    },
    now: () => new Date("2026-06-11T00:31:00.000Z"),
    runId: () => "test-run"
  });

  const results = await collector.collectAll();

  assert.equal(results[0]?.fetchedMinutes, 5);
  assert.equal(results[0]?.completedBars, 2);
  assert.equal(stored.length, 2);
  assert.equal(stored[0]?.timestamp.toISOString(), "2026-06-11T09:00:00.000Z");
  assert.equal(stored[1]?.timestamp.toISOString(), "2026-06-11T09:15:00.000Z");
  assert.deepEqual(manifestResults, results);
  assert.ok(runManifest);
  assert.equal((runManifest as RunManifest).run_id, "test-run");
  assert.equal((runManifest as RunManifest).status, "success");
  assert.equal((runManifest as RunManifest).failure, null);
  assert.equal((runManifest as RunManifest).stocks[0]?.status, "success");
});

function missingFile(): Promise<string> {
  return Promise.reject(
    Object.assign(new Error("missing"), { code: "ENOENT" })
  );
}

test("첫 종목 API 실패도 failed run manifest를 남긴다", async () => {
  const config = makeConfig("C:\\tmp\\stockpulse-failed-run");
  let runManifest: RunManifest | null = null;
  const collector = new DataCollector({
    config,
    client: {
      fetchMinuteBars: async () => {
        throw new Error("KIS API 요청 실패");
      }
    },
    store: {
      readBars: async () => [],
      mergeBars: async () => [],
      readRawBars: async () => [],
      mergeRawBars: async () => [],
      hashBars: missingFile,
      hashRawBars: missingFile,
      canonicalKey: () => "datasets/canonical/005930/15m.parquet",
      rawKey: () => "datasets/raw/KIS_OPEN_API/005930/1m/2026-06-11.parquet",
      writeRunManifest: async (manifest) => {
        runManifest = manifest;
      },
      writeQuarantine: async () => undefined,
      updateManifest: async () => undefined
    },
    now: () => new Date("2026-06-11T00:31:00.000Z"),
    runId: () => "failed-run"
  });

  assert.deepEqual(await collector.collectAll(), []);

  assert.ok(runManifest);
  assert.equal((runManifest as RunManifest).status, "failed");
  assert.equal((runManifest as RunManifest).stocks[0]?.status, "failed");
  assert.equal((runManifest as RunManifest).stocks[0]?.raw_hash, null);
  assert.equal((runManifest as RunManifest).stocks[0]?.canonical_hash, null);
});

test("일부 종목 완료 후 pagination 실패는 partial manifest를 남긴다", async () => {
  const config = makeConfig("C:\\tmp\\stockpulse-partial-run");
  config.targetStocks = ["005930", "000660"];
  config.maxPagesPerStock = 1;
  let runManifest: RunManifest | null = null;
  const collector = new DataCollector({
    config,
    client: {
      fetchMinuteBars: async (stockCode) => {
        if (stockCode === "000660") {
          return {
            bars: [minute("093000", 1000)],
            responseCode: "0",
            message: "정상"
          };
        }
        return { bars: [], responseCode: "0", message: "정상" };
      }
    },
    store: {
      readBars: async () => [],
      mergeBars: async () => [],
      readRawBars: async () => [],
      mergeRawBars: async () => [],
      hashBars: missingFile,
      hashRawBars: missingFile,
      canonicalKey: (stockCode) => (
        `datasets/canonical/${stockCode}/15m.parquet`
      ),
      rawKey: (stockCode) => (
        `datasets/raw/KIS_OPEN_API/${stockCode}/1m/2026-06-11.parquet`
      ),
      writeRunManifest: async (manifest) => {
        runManifest = manifest;
      },
      writeQuarantine: async () => undefined,
      updateManifest: async () => undefined
    },
    now: () => new Date("2026-06-11T00:31:00.000Z"),
    runId: () => "partial-run"
  });

  const results = await collector.collectAll();
  assert.equal(results.length, 1);

  assert.ok(runManifest);
  assert.equal((runManifest as RunManifest).status, "partial");
  assert.deepEqual(
    (runManifest as RunManifest).stocks.map((stock) => stock.status),
    ["success", "failed"]
  );
  assert.equal(
    (runManifest as RunManifest).failure?.error_code,
    "MAX_PAGES_EXCEEDED"
  );
});

test("Supabase mirror 실패는 안전한 failed manifest를 남긴다", async () => {
  const config = makeConfig("C:\\tmp\\stockpulse-supabase-failed-run");
  const secret = "service-role-secret";
  process.env.SUPABASE_SERVICE_ROLE_KEY = secret;
  let runManifest: RunManifest | null = null;
  const collector = new DataCollector({
    config,
    client: {
      fetchMinuteBars: async () => ({
        bars: [
          minute("090000", 1000),
          minute("091400", 1010),
          minute("091500", 1020)
        ],
        responseCode: "0",
        message: "정상"
      })
    },
    store: {
      readBars: async () => [],
      mergeBars: async () => {
        throw new Error(`Supabase 적재 실패: ${secret}`);
      },
      readRawBars: async () => [],
      mergeRawBars: async (_stock, _date, incoming) => incoming,
      hashBars: missingFile,
      hashRawBars: async () => "raw-hash",
      canonicalKey: () => "datasets/canonical/005930/15m.parquet",
      rawKey: () => "datasets/raw/KIS_OPEN_API/005930/1m/2026-06-11.parquet",
      writeRunManifest: async (manifest) => {
        runManifest = manifest;
      },
      writeQuarantine: async () => undefined,
      updateManifest: async () => undefined
    },
    now: () => new Date("2026-06-11T00:31:00.000Z"),
    runId: () => "supabase-failed-run"
  });

  try {
    assert.deepEqual(await collector.collectAll(), []);
  } finally {
    delete process.env.SUPABASE_SERVICE_ROLE_KEY;
  }

  assert.ok(runManifest);
  assert.equal(
    (runManifest as RunManifest).failure?.error_code,
    "SUPABASE_MIRROR_FAILED"
  );
  assert.equal(JSON.stringify(runManifest).includes(secret), false);
});
