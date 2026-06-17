import assert from "node:assert/strict";
import test from "node:test";

import {
  assertPaperOnlyEnvironment,
  loadCredentials
} from "../src/config.js";

test("실전 자격 증명이 있으면 모의 수집기 시작을 차단한다", () => {
  process.env.KIS_APP_KEY = "real-key";
  try {
    assert.throws(assertPaperOnlyEnvironment, /실전 KIS 환경 변수/);
  } finally {
    delete process.env.KIS_APP_KEY;
  }
});

test("모의투자 자격 증명만 로드한다", () => {
  process.env.KIS_MOCK_APP_KEY = "mock-key";
  process.env.KIS_MOCK_APP_SECRET = "mock-secret";
  try {
    assert.deepEqual(loadCredentials(), {
      appKey: "mock-key",
      appSecret: "mock-secret"
    });
  } finally {
    delete process.env.KIS_MOCK_APP_KEY;
    delete process.env.KIS_MOCK_APP_SECRET;
  }
});
