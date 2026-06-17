import { randomUUID } from "node:crypto";

import { rebuildCanonicalFromRaw } from "./aggregate.js";
import type { HarvesterConfig } from "./config.js";
import type { KisClient } from "./kis-client.js";
import { KisNormalizationError } from "./normalize.js";
import {
  OhlcvValidationError
} from "./parquet-store.js";
import type { DatasetSink } from "./dataset-sink.js";
import {
  clampQueryTime,
  dateKey,
  formatKisTime,
  nowInSeoulWallClock,
  timeToSeconds,
  wallClockSeconds
} from "./time.js";
import type {
  MinuteBar,
  QuarantineReport,
  RunFailure,
  RunManifest,
  StockCollectionResult,
  StockRunManifest
} from "./types.js";

interface CollectorOptions {
  config: HarvesterConfig;
  client: Pick<KisClient, "fetchMinuteBars">;
  store: DatasetSink;
  now?: () => Date;
  runId?: () => string;
  log?: (message: string, fields?: Record<string, unknown>) => void;
}

interface StockCollection {
  result: StockCollectionResult;
  manifest: StockRunManifest;
}

export class DataCollector {
  private readonly now: () => Date;
  private readonly runId: () => string;
  private readonly log: (message: string, fields?: Record<string, unknown>) => void;

  constructor(private readonly options: CollectorOptions) {
    this.now = options.now ?? (() => new Date());
    this.runId = options.runId ?? randomUUID;
    this.log = options.log ?? (() => undefined);
  }

  async collectAll(
    stockCodes = this.options.config.targetStocks
  ): Promise<StockCollectionResult[]> {
    const runId = this.runId();
    const startedAt = this.now();
    const nowWallClock = nowInSeoulWallClock(startedAt);
    const collections: StockCollection[] = [];

    let activeStockCode: string | null = null;
    try {
      let firstFailure: RunFailure | null = null;
      for (const stockCode of stockCodes) {
        activeStockCode = stockCode;
        try {
          const collection = await this.collectStockWithLineage(
            stockCode,
            nowWallClock,
            runId
          );
          collections.push(collection);
          this.log("종목 수집 완료", { ...collection.result, runId });
        } catch (error) {
          const failure = this.runFailure(stockCode, error);
          firstFailure ??= failure;
          collections.push({
            result: this.result(stockCode, 0, 0, []),
            manifest: await this.failedStockManifest(
              stockCode,
              nowWallClock,
              failure
            )
          });
          this.log("종목 수집 격리", { stockCode, runId, ...failure });
        }
      }

      activeStockCode = null;
      const successful = collections.filter(
        (collection) => collection.manifest.status === "success"
      );
      const results = successful.map((collection) => collection.result);
      await this.options.store.updateManifest(results);
      await this.options.store.writeRunManifest({
        schema_version: "1.1.0",
        run_id: runId,
        environment: this.options.config.environment,
        status: successful.length === 0
          ? "failed"
          : firstFailure
          ? "partial"
          : "success",
        started_at: startedAt.toISOString(),
        finished_at: this.now().toISOString(),
        stocks: collections.map((collection) => collection.manifest),
        failure: firstFailure
      });
      return results;
    } catch (error) {
      const failure = this.runFailure(activeStockCode, error);
      const failedStock = activeStockCode
        ? await this.failedStockManifest(
          activeStockCode,
          nowWallClock,
          failure
        )
        : null;
      const manifest: RunManifest = {
        schema_version: "1.1.0",
        run_id: runId,
        environment: this.options.config.environment,
        status: collections.length > 0 ? "partial" : "failed",
        started_at: startedAt.toISOString(),
        finished_at: this.now().toISOString(),
        stocks: [
          ...collections.map((collection) => collection.manifest),
          ...(failedStock ? [failedStock] : [])
        ],
        failure
      };
      try {
        await this.options.store.writeRunManifest(manifest);
      } catch (manifestError) {
        throw new AggregateError(
          [error, manifestError],
          `${failure.message}; run manifest 기록에도 실패했습니다.`,
          { cause: error }
        );
      }
      throw error;
    }
  }

  async collectStock(
    stockCode: string,
    nowWallClock = nowInSeoulWallClock(this.now())
  ): Promise<StockCollectionResult> {
    const collection = await this.collectStockWithLineage(
      stockCode,
      nowWallClock,
      this.runId()
    );
    return collection.result;
  }

  private async collectStockWithLineage(
    stockCode: string,
    nowWallClock: Date,
    runId: string
  ): Promise<StockCollection> {
    const existing = await this.options.store.readBars(stockCode);
    const todayKey = dateKey(nowWallClock);
    const rawDate = this.rawDate(todayKey);
    const sessionOpen = this.sessionTime(
      nowWallClock,
      this.options.config.session.open
    );
    const queryTo = this.sessionTime(
      nowWallClock,
      clampQueryTime(nowWallClock, this.options.config.session.close)
    );

    if (wallClockSeconds(nowWallClock) < timeToSeconds(this.options.config.session.open)) {
      return {
        result: this.result(stockCode, 0, 0, existing),
        manifest: await this.stockManifest(
          stockCode,
          rawDate,
          sessionOpen,
          queryTo,
          0,
          0
        )
      };
    }

    const existingRaw = await this.options.store.readRawBars(stockCode, rawDate);
    const latestRaw = existingRaw.at(-1)?.timestamp;
    const queryThreshold = latestRaw ?? sessionOpen;
    const latestCanonicalToday = [...existing].reverse().find(
      (bar) => dateKey(bar.timestamp) === todayKey
    );
    const canonicalThreshold = latestCanonicalToday
      ? new Date(
        latestCanonicalToday.timestamp.getTime()
        + this.options.config.timeframeMinutes * 60_000
      )
      : sessionOpen;

    let cursor = queryTo;
    const minuteMap = new Map<number, MinuteBar>();
    let reachedThreshold = false;
    let receivedData = false;

    for (
      let pageNumber = 0;
      pageNumber < this.options.config.maxPagesPerStock;
      pageNumber += 1
    ) {
      let page;
      try {
        page = await this.options.client.fetchMinuteBars(
          stockCode,
          formatKisTime(cursor)
        );
      } catch (error) {
        if (error instanceof KisNormalizationError) {
          await this.writeQuarantine(
            runId,
            stockCode,
            "KIS_RESPONSE_NORMALIZATION_FAILED",
            error,
            [...minuteMap.values(), ...error.validBars]
          );
        }
        throw error;
      }

      const todayBars = page.bars.filter(
        (bar) => dateKey(bar.timestamp) === todayKey
      );
      if (todayBars.length === 0) {
        reachedThreshold = true;
        break;
      }
      receivedData = true;
      for (const bar of todayBars) {
        minuteMap.set(bar.timestamp.getTime(), bar);
      }
      const oldest = todayBars[0]!.timestamp;
      if (oldest.getTime() <= queryThreshold.getTime()) {
        reachedThreshold = true;
        break;
      }
      const nextCursor = new Date(oldest.getTime() - 60_000);
      if (nextCursor.getTime() >= cursor.getTime()) {
        throw new Error(`${stockCode}: KIS 1분봉 페이지 커서가 전진하지 않습니다.`);
      }
      cursor = nextCursor;
    }
    if (receivedData && !reachedThreshold) {
      throw new Error(
        `${stockCode}: maxPagesPerStock 안에 필요한 1분봉 범위에 도달하지 못했습니다.`
      );
    }

    const minutes = [...minuteMap.values()].sort(
      (left, right) => left.timestamp.getTime() - right.timestamp.getTime()
    );

    try {
      const raw = minutes.length > 0
        ? await this.options.store.mergeRawBars(
          stockCode,
          rawDate,
          minutes,
          existingRaw
        )
        : existingRaw;
      const completed = rebuildCanonicalFromRaw(raw, {
        timeframeMinutes: this.options.config.timeframeMinutes,
        sessionOpen: this.options.config.session.open,
        sessionClose: this.options.config.session.close,
        nowWallClock
      }).filter(
        (bar) => bar.timestamp.getTime() >= canonicalThreshold.getTime()
      );
      const stored = completed.length > 0
        ? await this.options.store.mergeBars(stockCode, completed)
        : existing;

      return {
        result: this.result(stockCode, minutes.length, completed.length, stored),
        manifest: await this.stockManifest(
          stockCode,
          rawDate,
          queryThreshold,
          queryTo,
          minutes.length,
          completed.length
        )
      };
    } catch (error) {
      if (error instanceof OhlcvValidationError) {
        await this.writeQuarantine(
          runId,
          stockCode,
          "OHLCV_VALIDATION_FAILED",
          error,
          [...minuteMap.values(), ...error.validBars]
        );
      }
      throw error;
    }
  }

  private async stockManifest(
    stockCode: string,
    rawDate: string,
    queryFrom: Date,
    queryTo: Date,
    fetchedRows: number,
    completedBars: number
  ): Promise<StockRunManifest> {
    return {
      status: "success",
      stock_code: stockCode,
      query_range: {
        from: queryFrom.toISOString(),
        to: queryTo.toISOString()
      },
      fetched_rows: fetchedRows,
      completed_bars: completedBars,
      raw_path: this.options.store.rawKey(stockCode, rawDate),
      raw_hash: await this.hashOrUnavailable(
        () => this.options.store.hashRawBars(stockCode, rawDate)
      ),
      canonical_path: this.options.store.canonicalKey(stockCode),
      canonical_hash: await this.hashOrNull(
        () => this.options.store.hashBars(stockCode)
      ),
      failure: null
    };
  }

  private async hashOrNull(
    hash: () => Promise<string>
  ): Promise<string | null> {
    try {
      return await hash();
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === "ENOENT") {
        return null;
      }
      throw error;
    }
  }

  private async failedStockManifest(
    stockCode: string,
    nowWallClock: Date,
    failure: RunFailure
  ): Promise<StockRunManifest> {
    const rawDate = this.rawDate(dateKey(nowWallClock));
    return {
      status: "failed",
      stock_code: stockCode,
      query_range: {
        from: this.sessionTime(
          nowWallClock,
          this.options.config.session.open
        ).toISOString(),
        to: this.sessionTime(
          nowWallClock,
          clampQueryTime(
            nowWallClock,
            this.options.config.session.close
          )
        ).toISOString()
      },
      fetched_rows: 0,
      completed_bars: 0,
      raw_path: this.options.store.rawKey(stockCode, rawDate),
      raw_hash: await this.hashOrNull(
        () => this.options.store.hashRawBars(stockCode, rawDate)
      ),
      canonical_path: this.options.store.canonicalKey(stockCode),
      canonical_hash: await this.hashOrUnavailable(
        () => this.options.store.hashBars(stockCode)
      ),
      failure
    };
  }

  private async hashOrUnavailable(
    hash: () => Promise<string>
  ): Promise<string | null> {
    try {
      return await hash();
    } catch {
      return null;
    }
  }

  private runFailure(
    stockCode: string | null,
    error: unknown
  ): RunFailure {
    const message = this.sanitizeMessage(
      error instanceof Error ? error.message : String(error)
    );
    return {
      stock_code: stockCode,
      error_code: this.errorCode(error, message),
      message
    };
  }

  private errorCode(error: unknown, message: string): string {
    if (error instanceof KisNormalizationError) {
      return "KIS_RESPONSE_NORMALIZATION_FAILED";
    }
    if (error instanceof OhlcvValidationError) {
      return "OHLCV_VALIDATION_FAILED";
    }
    if (message.includes("maxPagesPerStock")) {
      return "MAX_PAGES_EXCEEDED";
    }
    if (message.includes("페이지 커서")) {
      return "PAGINATION_STALLED";
    }
    if (message.includes("Supabase")) {
      return "SUPABASE_MIRROR_FAILED";
    }
    return "COLLECTION_FAILED";
  }

  private sanitizeMessage(message: string): string {
    let sanitized = message
      .replace(/Bearer\s+[^\s,;]+/gi, "Bearer [REDACTED]")
      .replace(
        /(authorization|app[_ -]?key|app[_ -]?secret|access[_ -]?token|service[_ -]?role[_ -]?key)\s*[:=]\s*[^\s,;]+/gi,
        "$1=[REDACTED]"
      );
    for (const name of [
      "KIS_APP_KEY",
      "KIS_APP_SECRET",
      "SUPABASE_SERVICE_ROLE_KEY"
    ]) {
      const secret = process.env[name];
      if (secret) {
        sanitized = sanitized.replaceAll(secret, "[REDACTED]");
      }
    }
    return sanitized.slice(0, 500);
  }

  private async writeQuarantine(
    runId: string,
    stockCode: string,
    reason: string,
    error: KisNormalizationError | OhlcvValidationError,
    validBars: MinuteBar[]
  ): Promise<void> {
    const unique = new Map<number, MinuteBar>();
    for (const bar of validBars) {
      unique.set(bar.timestamp.getTime(), bar);
    }
    const report: QuarantineReport = {
      schema_version: "1.0.0",
      run_id: runId,
      environment: this.options.config.environment,
      stock_code: stockCode,
      reason,
      recorded_at: this.now().toISOString(),
      failures: error.failures,
      valid_rows: [...unique.values()]
        .sort((left, right) => left.timestamp.getTime() - right.timestamp.getTime())
        .map((bar) => ({
          timestamp: bar.timestamp.toISOString(),
          open: bar.open,
          high: bar.high,
          low: bar.low,
          close: bar.close,
          volume: bar.volume
        }))
    };
    await this.options.store.writeQuarantine(report);
  }

  private result(
    stockCode: string,
    fetchedMinutes: number,
    completedBars: number,
    stored: { timestamp: Date }[]
  ): StockCollectionResult {
    return {
      stockCode,
      fetchedMinutes,
      completedBars,
      storedBars: stored.length,
      latestTimestamp: stored.at(-1)?.timestamp.toISOString() ?? null
    };
  }

  private rawDate(todayKey: string): string {
    return `${todayKey.slice(0, 4)}-${todayKey.slice(4, 6)}-${todayKey.slice(6, 8)}`;
  }

  private sessionTime(wallClock: Date, value: string): Date {
    return new Date(Date.UTC(
      wallClock.getUTCFullYear(),
      wallClock.getUTCMonth(),
      wallClock.getUTCDate(),
      Number(value.slice(0, 2)),
      Number(value.slice(2, 4)),
      Number(value.slice(4, 6))
    ));
  }
}
