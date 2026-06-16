import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";

import fixture from "./fixtures/kis-day.json" with { type: "json" };

import { rebuildCanonicalFromRaw } from "../src/aggregate.js";
import { DataCollector } from "../src/collector.js";
import { normalizeKisMinuteRows } from "../src/normalize.js";
import { ParquetStore } from "../src/parquet-store.js";
import { parseKisTimestamp } from "../src/time.js";
import type { MinuteBar, RunManifest } from "../src/types.js";
import { makeConfig } from "./helpers.js";

function timeValue(totalMinutes: number): string {
  const hour = Math.floor(totalMinutes / 60);
  const minute = totalMinutes % 60;
  return `${hour.toString().padStart(2, "0")}${minute.toString().padStart(2, "0")}00`;
}

function fixtureBars(): MinuteBar[] {
  const startMinutes = Number(fixture.sessionOpen.slice(0, 2)) * 60
    + Number(fixture.sessionOpen.slice(2, 4));
  const endMinutes = Number(fixture.sessionClose.slice(0, 2)) * 60
    + Number(fixture.sessionClose.slice(2, 4));
  const rows = [];
  for (
    let minute = startMinutes, index = 0;
    minute <= endMinutes;
    minute += 1, index += 1
  ) {
    const open = fixture.basePrice + index;
    rows.push({
      stck_bsop_date: fixture.date,
      stck_cntg_hour: timeValue(minute),
      stck_oprc: String(open),
      stck_hgpr: String(open + 10),
      stck_lwpr: String(open - 10),
      stck_prpr: String(open + 5),
      cntg_vol: String(index + 1)
    });
  }
  return normalizeKisMinuteRows(rows);
}

async function sha256(filePath: string): Promise<string> {
  return createHash("sha256")
    .update(await fs.readFile(filePath))
    .digest("hex");
}

test("하루치 raw에서 canonical을 재생하고 재수집해도 timestamp가 중복되지 않는다", async (context) => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "stockpulse-lineage-"));
  context.after(() => fs.rm(root, { recursive: true, force: true }));
  const config = makeConfig(root);
  config.maxPagesPerStock = 16;
  const store = new ParquetStore(config);
  const allBars = fixtureBars();
  const collector = new DataCollector({
    config,
    store,
    client: {
      fetchMinuteBars: async (_stockCode, inputHour) => {
        const cursor = parseKisTimestamp(fixture.date, inputHour).getTime();
        return {
          bars: allBars
            .filter((bar) => bar.timestamp.getTime() <= cursor)
            .slice(-30),
          responseCode: "0",
          message: "정상"
        };
      }
    },
    now: () => new Date("2026-06-11T06:31:00.000Z"),
    runId: () => "fixture-day-run"
  });

  const first = await collector.collectAll();
  const raw = await store.readRawBars("005930", "2026-06-11");
  const canonical = await store.readBars("005930");
  const replayed = rebuildCanonicalFromRaw(raw, {
    timeframeMinutes: 15,
    sessionOpen: "090000",
    sessionClose: "153000",
    nowWallClock: parseKisTimestamp("20260611", "153100")
  });

  assert.equal(first[0]?.fetchedMinutes, 391);
  assert.equal(raw.length, 391);
  assert.equal(new Set(raw.map((bar) => bar.timestamp.getTime())).size, 391);
  assert.deepEqual(replayed, canonical);

  const rawFile = path.join(
    config.resolvedRawDir,
    "005930",
    "1m",
    "2026-06-11.parquet"
  );
  const canonicalFile = path.join(
    config.resolvedCanonicalDir,
    "005930",
    "15m.parquet"
  );
  const manifestFile = path.join(
    config.resolvedManifestDir,
    "fixture-day-run.json"
  );
  const manifest = JSON.parse(
    await fs.readFile(manifestFile, "utf8")
  ) as RunManifest;
  assert.equal(manifest.status, "success");
  assert.equal(manifest.failure, null);
  assert.equal(manifest.stocks[0]?.raw_hash, await sha256(rawFile));
  assert.equal(manifest.stocks[0]?.canonical_hash, await sha256(canonicalFile));

  await collector.collectAll();
  const rawAgain = await store.readRawBars("005930", "2026-06-11");
  const canonicalAgain = await store.readBars("005930");
  assert.equal(rawAgain.length, 391);
  assert.equal(new Set(rawAgain.map((bar) => bar.timestamp.getTime())).size, 391);
  assert.deepEqual(canonicalAgain, canonical);
});
