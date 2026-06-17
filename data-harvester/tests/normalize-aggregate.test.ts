import assert from "node:assert/strict";
import test from "node:test";

import { aggregateCompletedBars } from "../src/aggregate.js";
import { normalizeKisMinuteRows } from "../src/normalize.js";
import { parseKisTimestamp } from "../src/time.js";

function row(time: string, close: string, volume = "10") {
  return {
    stck_bsop_date: "20260611",
    stck_cntg_hour: time,
    stck_oprc: close,
    stck_hgpr: String(Number(close) + 10),
    stck_lwpr: String(Number(close) - 10),
    stck_prpr: close,
    cntg_vol: volume,
    extra_field: "허용"
  };
}

test("KIS 역순 응답을 정렬하고 같은 시각의 최신 값을 사용한다", () => {
  const bars = normalizeKisMinuteRows([
    row("090200", "1020"),
    row("090100", "1010", "5"),
    row("090100", "1015", "7"),
    row("090000", "1000")
  ]);

  assert.deepEqual(
    bars.map((bar) => bar.timestamp.toISOString()),
    [
      "2026-06-11T09:00:00.000Z",
      "2026-06-11T09:01:00.000Z",
      "2026-06-11T09:02:00.000Z"
    ]
  );
  assert.equal(bars[1]?.close, 1015);
  assert.equal(bars[1]?.volume, 7);
});

test("완료된 15분봉만 생성하고 15:30 종가를 마지막 봉에 포함한다", () => {
  const minutes = [
    { timestamp: parseKisTimestamp("20260611", "090000"), open: 100, high: 103, low: 99, close: 102, volume: 2 },
    { timestamp: parseKisTimestamp("20260611", "091400"), open: 102, high: 108, low: 101, close: 107, volume: 3 },
    { timestamp: parseKisTimestamp("20260611", "091500"), open: 107, high: 109, low: 106, close: 108, volume: 5 },
    { timestamp: parseKisTimestamp("20260611", "092900"), open: 108, high: 112, low: 107, close: 111, volume: 7 },
    { timestamp: parseKisTimestamp("20260611", "093000"), open: 111, high: 113, low: 110, close: 112, volume: 11 }
  ];
  const bars = aggregateCompletedBars(minutes, {
    timeframeMinutes: 15,
    sessionOpen: "090000",
    sessionClose: "153000",
    nowWallClock: parseKisTimestamp("20260611", "093100")
  });

  assert.equal(bars.length, 2);
  assert.deepEqual(bars[0], {
    timestamp: parseKisTimestamp("20260611", "090000"),
    open: 100,
    high: 108,
    low: 99,
    close: 107,
    volume: 5
  });
  assert.equal(bars[1]?.timestamp.toISOString(), "2026-06-11T09:15:00.000Z");

  const closing = aggregateCompletedBars([
    { timestamp: parseKisTimestamp("20260611", "151500"), open: 120, high: 122, low: 119, close: 121, volume: 13 },
    { timestamp: parseKisTimestamp("20260611", "153000"), open: 121, high: 125, low: 120, close: 124, volume: 17 }
  ], {
    timeframeMinutes: 15,
    sessionOpen: "090000",
    sessionClose: "153000",
    nowWallClock: parseKisTimestamp("20260611", "153000")
  });

  assert.equal(closing.length, 1);
  assert.equal(closing[0]?.timestamp.toISOString(), "2026-06-11T15:15:00.000Z");
  assert.equal(closing[0]?.close, 124);
  assert.equal(closing[0]?.volume, 30);
});
