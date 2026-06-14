import assert from "node:assert/strict";
import test from "node:test";

import { formatSeoulDateTime } from "../lib/format";

test("UTC 시각을 Asia/Seoul 기준으로 변환한다", () => {
  assert.equal(
    formatSeoulDateTime("2026-06-11T00:00:00.000Z"),
    "2026-06-11 09:00:00 KST",
  );
});
