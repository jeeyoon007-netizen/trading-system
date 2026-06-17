import type { HarvesterConfig, SupabaseCredentials } from "./config.js";
import type { DatasetSink } from "./dataset-sink.js";
import { sleep } from "./time.js";
import type { OhlcvBar, StockCollectionResult } from "./types.js";

interface SupabaseStoreOptions {
  config: HarvesterConfig;
  credentials: SupabaseCredentials;
  fetchFn?: typeof fetch;
  sleepFn?: (milliseconds: number) => Promise<void>;
}

export class SupabaseStore {
  private readonly fetchFn: typeof fetch;
  private readonly sleepFn: (milliseconds: number) => Promise<void>;

  constructor(private readonly options: SupabaseStoreOptions) {
    this.fetchFn = options.fetchFn ?? fetch;
    this.sleepFn = options.sleepFn ?? sleep;
  }

  async upsertBars(stockCode: string, bars: OhlcvBar[]): Promise<void> {
    for (
      let offset = 0;
      offset < bars.length;
      offset += this.options.credentials.batchSize
    ) {
      const batch = bars.slice(
        offset,
        offset + this.options.credentials.batchSize
      );
      await this.upsertBatch(stockCode, batch);
    }
  }

  private async upsertBatch(stockCode: string, bars: OhlcvBar[]): Promise<void> {
    if (bars.length === 0) {
      return;
    }

    const { credentials, config } = this.options;
    const endpoint = new URL(
      `/rest/v1/${credentials.table}`,
      credentials.url.endsWith("/") ? credentials.url : `${credentials.url}/`
    );
    endpoint.searchParams.set(
      "on_conflict",
      "stock_code,timeframe_minutes,bar_time"
    );
    const rows = bars.map((bar) => ({
      stock_code: stockCode,
      timeframe_minutes: config.timeframeMinutes,
      bar_time: bar.timestamp.toISOString().slice(0, 19),
      open: bar.open,
      high: bar.high,
      low: bar.low,
      close: bar.close,
      volume: bar.volume,
      source: "KIS_OPEN_API",
      environment: config.environment,
      updated_at: new Date().toISOString()
    }));

    let lastError: Error | null = null;
    for (let attempt = 1; attempt <= config.retry.maxAttempts; attempt += 1) {
      let response: Response;
      const controller = new AbortController();
      const timeout = setTimeout(
        () => controller.abort(),
        config.requestTimeoutMs
      );
      try {
        response = await this.fetchFn(endpoint, {
          method: "POST",
          headers: {
            apikey: credentials.serviceRoleKey,
            authorization: `Bearer ${credentials.serviceRoleKey}`,
            "content-type": "application/json",
            prefer: "resolution=merge-duplicates,return=minimal"
          },
          body: JSON.stringify(rows),
          signal: controller.signal
        });
      } catch (error) {
        const retryable = error instanceof TypeError
          || (error instanceof Error && error.name === "AbortError");
        lastError = error instanceof Error ? error : new Error(String(error));
        if (!retryable || attempt === config.retry.maxAttempts) {
          throw error;
        }
        await this.sleepFn(this.retryDelay(attempt));
        continue;
      } finally {
        clearTimeout(timeout);
      }

      if (response.ok) {
        return;
      }

      const body = await response.text();
      const retryable = response.status === 429 || response.status >= 500;
      lastError = new Error(
        `Supabase OHLCV 적재 실패: HTTP ${response.status} ${body.slice(0, 300)}`
      );
      if (!retryable || attempt === config.retry.maxAttempts) {
        throw lastError;
      }
      await this.sleepFn(this.retryDelay(attempt));
    }

    throw lastError ?? new Error("Supabase OHLCV 적재에 실패했습니다.");
  }

  private retryDelay(attempt: number): number {
    const { retry } = this.options.config;
    return Math.min(
      retry.baseDelayMs * 2 ** (attempt - 1),
      retry.maxDelayMs
    );
  }
}

export class MirroredStore implements DatasetSink {
  constructor(
    private readonly local: DatasetSink,
    private readonly remote: SupabaseStore
  ) {}

  async readBars(stockCode: string): Promise<OhlcvBar[]> {
    return this.local.readBars(stockCode);
  }

  async mergeBars(stockCode: string, incoming: OhlcvBar[]): Promise<OhlcvBar[]> {
    // 원격 적재 후 로컬 체크포인트를 갱신해야 실패 시 다음 수집에서 다시 시도할 수 있습니다.
    await this.remote.upsertBars(stockCode, incoming);
    return this.local.mergeBars(stockCode, incoming);
  }

  async readRawBars(stockCode: string, date: string): Promise<OhlcvBar[]> {
    return this.local.readRawBars(stockCode, date);
  }

  async mergeRawBars(
    stockCode: string,
    date: string,
    incoming: OhlcvBar[],
    current?: OhlcvBar[]
  ): Promise<OhlcvBar[]> {
    return this.local.mergeRawBars(stockCode, date, incoming, current);
  }

  async hashBars(stockCode: string): Promise<string> {
    return this.local.hashBars(stockCode);
  }

  async hashRawBars(stockCode: string, date: string): Promise<string> {
    return this.local.hashRawBars(stockCode, date);
  }

  canonicalKey(stockCode: string): string {
    return this.local.canonicalKey(stockCode);
  }

  rawKey(stockCode: string, date: string): string {
    return this.local.rawKey(stockCode, date);
  }

  async writeRunManifest(
    manifest: Parameters<DatasetSink["writeRunManifest"]>[0]
  ): Promise<void> {
    await this.local.writeRunManifest(manifest);
  }

  async writeQuarantine(
    report: Parameters<DatasetSink["writeQuarantine"]>[0]
  ): Promise<void> {
    await this.local.writeQuarantine(report);
  }

  async updateManifest(results: StockCollectionResult[]): Promise<void> {
    await this.local.updateManifest(results);
  }
}
