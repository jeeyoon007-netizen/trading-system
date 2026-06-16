import assert from "node:assert/strict";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";

import { loadConfig } from "../src/config.js";

function baseConfig(): Record<string, unknown> {
  return {
    environment: "demo",
    marketCode: "J",
    targetStocks: ["005930"],
    universe: {
      enabled: false,
      initialSize: 30,
      expandedSize: 50,
      stableDaysBeforeExpansion: 10,
      markets: ["KOSPI", "KOSDAQ"]
    },
    timeframeMinutes: 15,
    stateDir: ".state",
    pollIntervalMs: 70_000,
    requestIntervalMs: 0,
    requestTimeoutMs: 5_000,
    maxPagesPerStock: 16,
    retry: {
      maxAttempts: 3,
      baseDelayMs: 1,
      maxDelayMs: 2
    },
    session: {
      open: "090000",
      close: "153000",
      collectionStart: "085500",
      collectionEnd: "160000"
    },
    api: {
      realBaseUrl: "https://example.test",
      demoBaseUrl: "https://demo.example.test"
    }
  };
}

async function writeConfig(
  root: string,
  payload: Record<string, unknown>
): Promise<string> {
  const configPath = path.join(root, "config.json");
  await fs.writeFile(configPath, JSON.stringify(payload), "utf8");
  return configPath;
}

test("기존 outputDir 설정을 canonical 경로로 계속 지원한다", async (context) => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "stockpulse-config-old-"));
  context.after(() => fs.rm(root, { recursive: true, force: true }));
  const config = await loadConfig(await writeConfig(root, {
    ...baseConfig(),
    outputDir: "legacy-canonical"
  }));

  assert.equal(
    config.resolvedCanonicalDir,
    path.join(root, "legacy-canonical")
  );
  assert.equal(config.resolvedOutputDir, config.resolvedCanonicalDir);
  assert.equal(
    config.resolvedRawDir,
    path.join(root, "data", "harvest", "raw")
  );
});

test("새 paths 설정은 계보 산출물 경로를 각각 분리한다", async (context) => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "stockpulse-config-new-"));
  context.after(() => fs.rm(root, { recursive: true, force: true }));
  const config = await loadConfig(await writeConfig(root, {
    ...baseConfig(),
    paths: {
      rawDir: "lineage/raw",
      canonicalDir: "research/kis",
      manifestDir: "lineage/manifests",
      quarantineDir: "lineage/quarantine"
    }
  }));

  assert.equal(config.resolvedRawDir, path.join(root, "lineage", "raw"));
  assert.equal(
    config.resolvedCanonicalDir,
    path.join(root, "research", "kis")
  );
  assert.equal(
    config.resolvedManifestDir,
    path.join(root, "lineage", "manifests")
  );
});

test("canonical 경로가 없는 설정은 명시적 migration 오류를 낸다", async (context) => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "stockpulse-config-bad-"));
  context.after(() => fs.rm(root, { recursive: true, force: true }));
  await assert.rejects(
    loadConfig(await writeConfig(root, baseConfig())),
    /outputDir 또는 paths\.canonicalDir/
  );
});
