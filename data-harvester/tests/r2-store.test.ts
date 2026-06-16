import assert from "node:assert/strict";
import fs from "node:fs/promises";
import path from "node:path";
import test from "node:test";

import { LocalDatasetStore } from "../src/parquet-store.js";
import { R2MirroredDatasetStore } from "../src/r2-store.js";
import type { RunManifest } from "../src/types.js";
import { makeConfig } from "./helpers.js";

test("R2 저장은 Private 객체를 업로드하고 SHA-256 metadata를 검증한다", async () => {
  const root = path.join(
    "tests",
    "_r2_tmp",
    `stockpulse-r2-${process.pid}-${Date.now()}`
  );
  const config = makeConfig(root);
  const local = new LocalDatasetStore(config);
  const uploaded: Array<Record<string, unknown>> = [];
  let metadata: Record<string, string> = {};
  const client = {
    async send(command: { input?: Record<string, unknown> }) {
      const name = command.constructor.name;
      if (name === "PutObjectCommand") {
        uploaded.push(command.input ?? {});
        metadata = command.input?.Metadata as Record<string, string>;
        return {};
      }
      return { Metadata: metadata };
    }
  };
  const store = new R2MirroredDatasetStore(
    local,
    config,
    {
      accountId: "account",
      accessKeyId: "access",
      secretAccessKey: "secret",
      bucket: "private-bucket",
      prefix: "paper"
    },
    client
  );
  const manifest: RunManifest = {
    schema_version: "1.1.0",
    run_id: "run-1",
    environment: "demo",
    status: "success",
    started_at: "2026-06-12T00:00:00.000Z",
    finished_at: "2026-06-12T00:01:00.000Z",
    stocks: [],
    failure: null
  };

  try {
    await store.writeRunManifest(manifest);
    assert.equal(uploaded.length, 1);
    assert.equal(uploaded[0]?.Bucket, "private-bucket");
    assert.equal(
      uploaded[0]?.Key,
      "paper/artifacts/harvest/manifests/run-1.json"
    );
    assert.match(String(metadata.sha256), /^[0-9a-f]{64}$/);
    assert.equal("ACL" in (uploaded[0] ?? {}), false);
  } finally {
    await fs.rm(root, { recursive: true, force: true });
  }
});
