import path from "node:path";

import type { HarvesterConfig } from "../src/config.js";

export function makeConfig(rootDir: string): HarvesterConfig {
  return {
    storage: {
      backend: "local"
    },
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
    outputDir: "data",
    paths: undefined,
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
    },
    configPath: path.join(rootDir, "config.json"),
    rootDir,
    resolvedOutputDir: path.join(rootDir, "data"),
    resolvedRawDir: path.join(rootDir, "data", "harvest", "raw"),
    resolvedCanonicalDir: path.join(rootDir, "data"),
    resolvedManifestDir: path.join(rootDir, "data", "harvest", "manifests"),
    resolvedQuarantineDir: path.join(rootDir, "data", "harvest", "quarantine"),
    resolvedStateDir: path.join(rootDir, ".state"),
    baseUrl: "https://example.test"
  };
}
