import assert from "node:assert/strict";
import fs from "node:fs/promises";
import path from "node:path";
import test from "node:test";

import {
  canonicalDatasetKey,
  rawDatasetKey,
  validateStorageKey
} from "../src/dataset-keys.js";

interface KeyFixture {
  valid: Array<{
    kind: "raw" | "canonical" | "artifact";
    args: string[];
    key: string;
  }>;
  invalid: string[];
}

test("TypeScript dataset key가 공용 fixture와 일치한다", async () => {
  const fixturePath = path.resolve(
    import.meta.dirname,
    "../../../storage_key_fixtures.json"
  );
  const fixture = JSON.parse(
    await fs.readFile(fixturePath, "utf8")
  ) as KeyFixture;

  for (const item of fixture.valid) {
    let actual = item.key;
    if (item.kind === "raw") {
      actual = rawDatasetKey(
        item.args[0]!,
        item.args[1]!,
        item.args[2]!,
        item.args[3]!
      );
    } else if (item.kind === "canonical") {
      actual = canonicalDatasetKey(item.args[0]!, item.args[1]!);
    }
    assert.equal(actual, item.key);
    assert.equal(validateStorageKey(item.key), item.key);
  }
  for (const key of fixture.invalid) {
    assert.throws(() => validateStorageKey(key), /storage key/);
  }
});

test("dataset key 생성기는 traversal segment를 차단한다", () => {
  assert.throws(
    () => canonicalDatasetKey("../005930", "15m"),
    /storage key/
  );
  assert.throws(
    () => rawDatasetKey("KIS_OPEN_API", "005930", "1m", "../2026-06-11"),
    /dataset 날짜/
  );
});
