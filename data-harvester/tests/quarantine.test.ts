import assert from "node:assert/strict";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";

import { DataCollector } from "../src/collector.js";
import { KisClient } from "../src/kis-client.js";
import { ParquetStore } from "../src/parquet-store.js";
import { makeConfig } from "./helpers.js";

test("quarantine report는 credential을 제외하고 안전한 실패 정보만 기록한다", async (context) => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "stockpulse-quarantine-"));
  context.after(() => fs.rm(root, { recursive: true, force: true }));
  const config = makeConfig(root);
  const secret = "top-secret-app-secret";
  const token = "top-secret-access-token";
  const client = new KisClient({
    config,
    appKey: "top-secret-app-key",
    appSecret: secret,
    sleepFn: async () => undefined,
    fetchFn: async (input) => {
      if (String(input).endsWith("/oauth2/tokenP")) {
        return Response.json({ access_token: token, expires_in: 3600 });
      }
      return Response.json({
        rt_cd: "0",
        msg_cd: "MCA00000",
        msg1: "정상",
        output2: [
          {
            stck_bsop_date: "20260611",
            stck_cntg_hour: "090000",
            stck_oprc: "70000",
            stck_hgpr: "70100",
            stck_lwpr: "69900",
            stck_prpr: "70050",
            cntg_vol: "100"
          },
          {
            stck_bsop_date: "20260611",
            stck_cntg_hour: "090100",
            stck_oprc: secret,
            stck_hgpr: "70100",
            stck_lwpr: "69900",
            stck_prpr: "70050",
            cntg_vol: "100",
            authorization: `Bearer ${token}`,
            appsecret: secret
          }
        ]
      });
    }
  });
  const collector = new DataCollector({
    config,
    client,
    store: new ParquetStore(config),
    now: () => new Date("2026-06-11T00:31:00.000Z"),
    runId: () => "quarantine-run"
  });

  assert.deepEqual(await collector.collectAll(), []);

  const reportPath = path.join(
    config.resolvedQuarantineDir,
    "quarantine-run",
    "005930",
    "reason.json"
  );
  const text = await fs.readFile(reportPath, "utf8");
  const report = JSON.parse(text) as {
    failures: unknown[];
    valid_rows: unknown[];
  };
  assert.equal(text.includes(secret), false);
  assert.equal(text.includes(token), false);
  assert.equal(text.includes("authorization"), false);
  assert.equal(report.failures.length, 1);
  assert.equal(report.valid_rows.length, 1);

  const manifestText = await fs.readFile(
    path.join(config.resolvedManifestDir, "quarantine-run.json"),
    "utf8"
  );
  const manifest = JSON.parse(manifestText) as {
    status: string;
    failure: { error_code: string };
  };
  assert.equal(manifest.status, "failed");
  assert.equal(
    manifest.failure.error_code,
    "KIS_RESPONSE_NORMALIZATION_FAILED"
  );
  assert.equal(manifestText.includes(secret), false);
  assert.equal(manifestText.includes(token), false);
});
