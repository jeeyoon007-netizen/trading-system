import assert from "node:assert/strict";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";

import { UniverseSelector } from "../src/universe.js";
import { makeConfig } from "./helpers.js";

test("거래대금 기준 30종목을 선정하고 안정일 후 50종목으로 확장한다", async (context) => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "stockpulse-universe-"));
  context.after(() => fs.rm(root, { recursive: true, force: true }));
  const config = makeConfig(root);
  config.universe.enabled = true;
  config.universe.stableDaysBeforeExpansion = 1;
  const rows = Array.from({ length: 60 }, (_, index) => ({
    stockCode: String(index + 1).padStart(6, "0"),
    market: (index % 2 === 0 ? "KOSPI" : "KOSDAQ") as "KOSPI" | "KOSDAQ",
    tradeAmount: 60 - index
  }));
  const selector = new UniverseSelector(config, {
    fetchVolumeRank: async (market) => rows.filter((row) => row.market === market)
  });

  const initial = await selector.select();
  assert.equal(initial.length, 30);
  await selector.recordSuccessfulRun(initial, "20260612");
  const expanded = await selector.select();
  assert.equal(expanded.length, 50);
  assert.equal(expanded[0], "000001");
});
