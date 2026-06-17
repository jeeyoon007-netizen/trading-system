import type { MinuteBar, OhlcvBar } from "./types.js";

export interface AggregateOptions {
  timeframeMinutes: number;
  sessionOpen: string;
  sessionClose: string;
  nowWallClock: Date;
}

function sessionDateAt(timestamp: Date, hhmmss: string): Date {
  return new Date(Date.UTC(
    timestamp.getUTCFullYear(),
    timestamp.getUTCMonth(),
    timestamp.getUTCDate(),
    Number(hhmmss.slice(0, 2)),
    Number(hhmmss.slice(2, 4)),
    Number(hhmmss.slice(4, 6))
  ));
}

export function aggregateCompletedBars(
  minutes: MinuteBar[],
  options: AggregateOptions
): OhlcvBar[] {
  const buckets = new Map<number, MinuteBar[]>();
  const intervalMs = options.timeframeMinutes * 60_000;

  for (const bar of minutes) {
    const open = sessionDateAt(bar.timestamp, options.sessionOpen);
    const close = sessionDateAt(bar.timestamp, options.sessionClose);
    const timestampMs = bar.timestamp.getTime();
    if (timestampMs < open.getTime() || timestampMs > close.getTime()) {
      continue;
    }

    const adjustedMs = timestampMs === close.getTime()
      ? timestampMs - 1
      : timestampMs;
    const bucketIndex = Math.floor((adjustedMs - open.getTime()) / intervalMs);
    const bucketStart = open.getTime() + bucketIndex * intervalMs;
    const items = buckets.get(bucketStart) ?? [];
    items.push(bar);
    buckets.set(bucketStart, items);
  }

  const completed: OhlcvBar[] = [];
  for (const [bucketStart, items] of buckets) {
    const first = [...items].sort(
      (left, right) => left.timestamp.getTime() - right.timestamp.getTime()
    );
    const open = sessionDateAt(first[0]!.timestamp, options.sessionOpen);
    const close = sessionDateAt(first[0]!.timestamp, options.sessionClose);
    const bucketEnd = Math.min(bucketStart + intervalMs, close.getTime());
    if (options.nowWallClock.getTime() < bucketEnd) {
      continue;
    }

    completed.push({
      timestamp: new Date(bucketStart),
      open: first[0]!.open,
      high: Math.max(...first.map((bar) => bar.high)),
      low: Math.min(...first.map((bar) => bar.low)),
      close: first.at(-1)!.close,
      volume: first.reduce((sum, bar) => sum + bar.volume, 0)
    });
  }

  return completed.sort(
    (left, right) => left.timestamp.getTime() - right.timestamp.getTime()
  );
}

export function rebuildCanonicalFromRaw(
  rawMinutes: MinuteBar[],
  options: AggregateOptions
): OhlcvBar[] {
  return aggregateCompletedBars(rawMinutes, options);
}
