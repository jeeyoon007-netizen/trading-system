import assert from "node:assert/strict";
import fs from "node:fs/promises";
import os from "node:os";
import test from "node:test";

import { KisClient } from "../src/kis-client.js";
import { makeConfig } from "./helpers.js";

test("토큰을 발급하고 일시적 HTTP 오류를 재시도한다", async (context) => {
  const root = await fs.mkdtemp(`${os.tmpdir()}\\stockpulse-kis-client-`);
  context.after(() => fs.rm(root, { recursive: true, force: true }));
  const config = makeConfig(root);
  const calls: string[] = [];
  let quoteAttempts = 0;

  const fetchFn: typeof fetch = async (input) => {
    const url = String(input);
    calls.push(url);
    if (url.endsWith("/oauth2/tokenP")) {
      return Response.json({
        access_token: "test-token",
        expires_in: 3600
      });
    }
    quoteAttempts += 1;
    if (quoteAttempts === 1) {
      return Response.json({ message: "busy" }, { status: 429 });
    }
    return Response.json({
      rt_cd: "0",
      msg_cd: "MCA00000",
      msg1: "정상처리",
      output2: [
        {
          stck_bsop_date: "20260611",
          stck_cntg_hour: "090000",
          stck_oprc: "70000",
          stck_hgpr: "70100",
          stck_lwpr: "69900",
          stck_prpr: "70050",
          cntg_vol: "100"
        }
      ]
    });
  };

  const client = new KisClient({
    config,
    appKey: "app-key",
    appSecret: "app-secret",
    fetchFn,
    sleepFn: async () => undefined
  });
  const page = await client.fetchMinuteBars("005930", "093000");

  assert.equal(calls.filter((url) => url.endsWith("/oauth2/tokenP")).length, 1);
  assert.equal(quoteAttempts, 2);
  assert.equal(page.bars.length, 1);
  assert.equal(page.bars[0]?.close, 70050);
});
