import path from "node:path";

import { DataCollector } from "./collector.js";
import {
  assertPaperOnlyEnvironment,
  loadConfig,
  loadCredentials,
  loadR2Credentials,
  loadSupabaseCredentials
} from "./config.js";
import { loadEnvironment } from "./environment.js";
import { KisClient } from "./kis-client.js";
import { log } from "./logger.js";
import { createStore } from "./store-factory.js";
import {
  dateKey,
  isWeekday,
  nowInSeoulWallClock,
  sleep,
  timeToSeconds,
  wallClockSeconds
} from "./time.js";
import { UniverseSelector } from "./universe.js";

async function main(): Promise<void> {
  const configPath = process.env.KIS_HARVESTER_CONFIG
    ?? path.resolve("config.json");
  const config = await loadConfig(configPath);
  const envPath = loadEnvironment();
  assertPaperOnlyEnvironment();
  const credentials = loadCredentials();
  const supabaseCredentials = loadSupabaseCredentials();
  const r2Credentials = loadR2Credentials(config);
  const client = new KisClient({ config, ...credentials });
  const store = createStore(config, supabaseCredentials, r2Credentials);
  const collector = new DataCollector({
    config,
    client,
    store,
    log: (message, fields) => log("info", message, fields)
  });
  const universe = new UniverseSelector(config, client);
  const once = process.argv.includes("--once");

  log("info", "KIS 데이터 수집기 시작", {
    environment: config.environment,
    stocks: config.universe.enabled ? "auto" : config.targetStocks.length,
    timeframe: `${config.timeframeMinutes}m`,
    rawDir: config.resolvedRawDir,
    canonicalDir: config.resolvedCanonicalDir,
    manifestDir: config.resolvedManifestDir,
    quarantineDir: config.resolvedQuarantineDir,
    envFile: envPath,
    supabaseEnabled: Boolean(supabaseCredentials),
    r2Enabled: Boolean(r2Credentials),
    mode: once ? "once" : "daemon"
  });

  if (once) {
    const selected = await universe.select();
    const results = await collector.collectAll(selected);
    if (results.length === selected.length) {
      await universe.recordSuccessfulRun(
        selected,
        dateKey(nowInSeoulWallClock())
      );
    }
    log("info", "단일 수집 완료", {
      completedBars: results.reduce((sum, result) => sum + result.completedBars, 0)
    });
    return;
  }

  while (true) {
    const wallClock = nowInSeoulWallClock();
    const seconds = wallClockSeconds(wallClock);
    const inWindow = isWeekday(wallClock)
      && seconds >= timeToSeconds(config.session.collectionStart)
      && seconds <= timeToSeconds(config.session.collectionEnd);
    if (inWindow) {
      try {
        const selected = await universe.select();
        const results = await collector.collectAll(selected);
        if (results.length === selected.length) {
          await universe.recordSuccessfulRun(selected, dateKey(wallClock));
        }
      } catch (error) {
        log("error", "수집 주기 실패", {
          error: error instanceof Error ? error.message : String(error)
        });
      }
    }
    await sleep(config.pollIntervalMs);
  }
}

main().catch((error) => {
  log("error", "KIS 데이터 수집기 종료", {
    error: error instanceof Error ? error.message : String(error)
  });
  process.exitCode = 1;
});
