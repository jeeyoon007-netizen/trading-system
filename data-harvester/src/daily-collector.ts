import { randomUUID } from "node:crypto";

import type { HarvesterConfig } from "./config.js";
import type { KisClient } from "./kis-client.js";
import { KisNormalizationError } from "./normalize.js";
import { OhlcvValidationError } from "./parquet-store.js";
import type { DatasetSink } from "./dataset-sink.js";
import { formatKisDate } from "./time.js";
import type {
  OhlcvBar,
  QuarantineReport,
  RunFailure,
  RunManifest,
  StockCollectionResult,
  StockRunManifest
} from "./types.js";

interface DailyCollectorOptions {
  config: HarvesterConfig;
  client: Pick<KisClient, "fetchDailyBars">;
  store: DatasetSink;
  now?: () => Date;
  runId?: () => string;
  log?: (message: string, fields?: Record<string, unknown>) => void;
}

interface StockCollection {
  result: StockCollectionResult;
  manifest: StockRunManifest;
}

export class DailyDataCollector {
  private readonly now: () => Date;
  private readonly runId: () => string;
  private readonly log: (message: string, fields?: Record<string, unknown>) => void;

  constructor(private readonly options: DailyCollectorOptions) {
    this.now = options.now ?? (() => new Date());
    this.runId = options.runId ?? randomUUID;
    this.log = options.log ?? (() => undefined);
  }

  async collectAll(
    stockCodes = this.options.config.targetStocks
  ): Promise<StockCollectionResult[]> {
    const runId = this.runId();
    const startedAt = this.now();
    const collections: StockCollection[] = [];

    let activeStockCode: string | null = null;
    let firstFailure: RunFailure | null = null;
    
    try {
      for (const stockCode of stockCodes) {
        activeStockCode = stockCode;
        try {
          const collection = await this.collectStockWithLineage(stockCode, runId);
          collections.push(collection);
          this.log("종목 일봉 수집 완료", { ...collection.result, runId });
        } catch (error) {
          const failure = this.runFailure(stockCode, error);
          firstFailure ??= failure;
          collections.push({
            result: this.result(stockCode, 0, 0, []),
            manifest: await this.failedStockManifest(stockCode, failure)
          });
          this.log("종목 일봉 수집 격리", { stockCode, runId, ...failure });
        }
      }

      activeStockCode = null;
      const successful = collections.filter(
        (collection) => collection.manifest.status === "success"
      );
      const results = successful.map((collection) => collection.result);
      
      // Daily bars don't strictly need updateManifest if it's for dashboard, but we'll do it for consistency
      await this.options.store.updateManifest(results);
      await this.options.store.writeRunManifest({
        schema_version: "1.1.0",
        run_id: runId,
        environment: this.options.config.environment,
        status: successful.length === 0 ? "failed" : firstFailure ? "partial" : "success",
        started_at: startedAt.toISOString(),
        finished_at: this.now().toISOString(),
        stocks: collections.map((collection) => collection.manifest),
        failure: firstFailure
      });
      return results;
    } catch (error) {
      const failure = this.runFailure(activeStockCode, error);
      const failedStock = activeStockCode
        ? await this.failedStockManifest(activeStockCode, failure)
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

  async collectStock(stockCode: string): Promise<StockCollectionResult> {
    const collection = await this.collectStockWithLineage(stockCode, this.runId());
    return collection.result;
  }

  private async collectStockWithLineage(
    stockCode: string,
    runId: string
  ): Promise<StockCollection> {
    const existing = await this.options.store.readBars(stockCode);
    
    // We will save the daily raw data under the current year
    const currentYear = this.now().getUTCFullYear().toString();
    const existingRaw = await this.options.store.readRawBars(stockCode, currentYear);
    
    // Target to fetch about 1 year (250 business days)
    // Actually we'll fetch exactly 1 year of calendar days back from now
    const targetStartDate = new Date(this.now().getTime() - 365 * 24 * 60 * 60 * 1000);
    const targetStartKis = formatKisDate(targetStartDate);

    let currentEndDate = this.now();
    const fetchedBarsMap = new Map<number, OhlcvBar>();

    for (let page = 0; page < 5; page++) {
      const endStr = formatKisDate(currentEndDate);
      // Let's fetch 120 calendar days per request to ensure we get up to 100 business days
      const startOfRequest = new Date(currentEndDate.getTime() - 120 * 24 * 60 * 60 * 1000);
      const startStr = startOfRequest.getTime() < targetStartDate.getTime() ? targetStartKis : formatKisDate(startOfRequest);

      let pageData;
      try {
        pageData = await this.options.client.fetchDailyBars(stockCode, startStr, endStr);
      } catch (error) {
        if (error instanceof KisNormalizationError) {
          await this.writeQuarantine(
            runId,
            stockCode,
            "KIS_RESPONSE_NORMALIZATION_FAILED",
            error,
            [...fetchedBarsMap.values(), ...error.validBars]
          );
        }
        throw error;
      }

      const bars = pageData.bars;
      if (bars.length === 0) {
        break;
      }
      
      for (const bar of bars) {
        fetchedBarsMap.set(bar.timestamp.getTime(), bar);
      }

      const oldestInPage = bars.reduce((min, b) => b.timestamp < min.timestamp ? b : min, bars[0]);
      if (oldestInPage.timestamp.getTime() <= targetStartDate.getTime()) {
        break;
      }

      // Next end date is oldest date - 1 day
      currentEndDate = new Date(oldestInPage.timestamp.getTime() - 24 * 60 * 60 * 1000);
      
      // Avoid infinite loop if dates don't decrease
      if (formatKisDate(currentEndDate) >= endStr) {
        break;
      }
    }

    const fetchedBars = [...fetchedBarsMap.values()].sort(
      (left, right) => left.timestamp.getTime() - right.timestamp.getTime()
    );

    try {
      // Daily canonical and raw are identically OHLCV bars
      const raw = fetchedBars.length > 0
        ? await this.options.store.mergeRawBars(stockCode, currentYear, fetchedBars, existingRaw)
        : existingRaw;
      
      const stored = fetchedBars.length > 0
        ? await this.options.store.mergeBars(stockCode, fetchedBars)
        : existing;

      // Extract query thresholds from the actual fetched bars for manifest
      const queryFrom = fetchedBars.length > 0 ? fetchedBars[0].timestamp : this.now();
      const queryTo = fetchedBars.length > 0 ? fetchedBars[fetchedBars.length - 1].timestamp : this.now();

      return {
        result: this.result(stockCode, fetchedBars.length, fetchedBars.length, stored),
        manifest: await this.stockManifest(
          stockCode,
          currentYear,
          queryFrom,
          queryTo,
          fetchedBars.length,
          fetchedBars.length
        )
      };
    } catch (error) {
      if (error instanceof OhlcvValidationError) {
        await this.writeQuarantine(
          runId,
          stockCode,
          "OHLCV_VALIDATION_FAILED",
          error,
          [...fetchedBarsMap.values(), ...error.validBars]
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

  private async hashOrNull(hash: () => Promise<string>): Promise<string | null> {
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
    failure: RunFailure
  ): Promise<StockRunManifest> {
    const rawDate = this.now().getUTCFullYear().toString();
    const queryFrom = new Date(this.now().getTime() - 365 * 24 * 60 * 60 * 1000);
    const queryTo = this.now();
    return {
      status: "failed",
      stock_code: stockCode,
      query_range: {
        from: queryFrom.toISOString(),
        to: queryTo.toISOString()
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

  private async hashOrUnavailable(hash: () => Promise<string>): Promise<string | null> {
    try {
      return await hash();
    } catch {
      return null;
    }
  }

  private runFailure(stockCode: string | null, error: unknown): RunFailure {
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
    validBars: OhlcvBar[]
  ): Promise<void> {
    const unique = new Map<number, OhlcvBar>();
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
}
