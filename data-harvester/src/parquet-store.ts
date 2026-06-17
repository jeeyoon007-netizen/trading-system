import { createHash } from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { tableFromArrays, tableFromIPC, tableToIPC } from "apache-arrow";
import initWasm, {
  Compression,
  readParquet,
  Table as WasmTable,
  WriterPropertiesBuilder,
  writeParquet
} from "parquet-wasm/esm";

import type { HarvesterConfig } from "./config.js";
import {
  canonicalDatasetKey,
  rawDatasetKey
} from "./dataset-keys.js";
import type { DatasetSink } from "./dataset-sink.js";
import type {
  OhlcvBar,
  QuarantineFailure,
  QuarantineReport,
  RunManifest,
  StockCollectionResult
} from "./types.js";

const MANIFEST_VERSION = "1.0.0";
let wasmInitialization: Promise<unknown> | null = null;

export class OhlcvValidationError extends Error {
  constructor(
    readonly failures: QuarantineFailure[],
    readonly validBars: OhlcvBar[]
  ) {
    super("OHLCV 검증에 실패했습니다.");
    this.name = "OhlcvValidationError";
  }
}

async function ensureWasm(): Promise<void> {
  if (!wasmInitialization) {
    const wasmUrl = import.meta.resolve(
      "parquet-wasm/esm/parquet_wasm_bg.wasm"
    );
    wasmInitialization = fs.readFile(fileURLToPath(wasmUrl))
      .then((bytes) => initWasm({ module_or_path: bytes }));
  }
  await wasmInitialization;
}

export class LocalDatasetStore implements DatasetSink {
  constructor(private readonly config: HarvesterConfig) {}

  async readBars(stockCode: string): Promise<OhlcvBar[]> {
    return this.readParquetFile(this.canonicalFilePath(stockCode));
  }

  async mergeBars(stockCode: string, incoming: OhlcvBar[]): Promise<OhlcvBar[]> {
    return this.mergeParquetFile(this.canonicalFilePath(stockCode), incoming);
  }

  async readRawBars(stockCode: string, date: string): Promise<OhlcvBar[]> {
    return this.readParquetFile(this.rawFilePath(stockCode, date));
  }

  async mergeRawBars(
    stockCode: string,
    date: string,
    incoming: OhlcvBar[],
    current?: OhlcvBar[]
  ): Promise<OhlcvBar[]> {
    return this.mergeParquetFile(
      this.rawFilePath(stockCode, date),
      incoming,
      current
    );
  }

  async hashBars(stockCode: string): Promise<string> {
    return this.hashFile(this.canonicalFilePath(stockCode));
  }

  async hashRawBars(stockCode: string, date: string): Promise<string> {
    return this.hashFile(this.rawFilePath(stockCode, date));
  }

  canonicalKey(stockCode: string): string {
    const tf = this.config.timeframeMinutes === 1440 ? "1d" : `${this.config.timeframeMinutes}m`;
    return canonicalDatasetKey(stockCode, tf);
  }

  rawKey(stockCode: string, date: string): string {
    const tf = this.config.timeframeMinutes === 1440 ? "1d" : "1m";
    return rawDatasetKey("KIS_OPEN_API", stockCode, tf, date);
  }

  canonicalPath(stockCode: string): string {
    return this.canonicalKey(stockCode);
  }

  rawPath(stockCode: string, date: string): string {
    return this.rawKey(stockCode, date);
  }

  async writeRunManifest(manifest: RunManifest): Promise<void> {
    const manifestPath = path.join(
      this.config.resolvedManifestDir,
      `${manifest.run_id}.json`
    );
    await this.writeJsonSafely(manifestPath, manifest);
  }

  async writeQuarantine(report: QuarantineReport): Promise<void> {
    const reportPath = path.join(
      this.config.resolvedQuarantineDir,
      report.run_id,
      report.stock_code,
      "reason.json"
    );
    await this.writeJsonSafely(reportPath, report);
  }

  async updateManifest(results: StockCollectionResult[]): Promise<void> {
    const manifestPath = path.join(
      this.config.resolvedCanonicalDir,
      "_manifest.json"
    );
    const tf = this.config.timeframeMinutes === 1440 ? "1d" : `${this.config.timeframeMinutes}m`;
    const payload = {
      schema_version: MANIFEST_VERSION,
      source: "KIS_OPEN_API",
      environment: this.config.environment,
      market_code: this.config.marketCode,
      timeframe: tf,
      timezone: "Asia/Seoul",
      timestamp_semantics: "timezone-naive market wall clock",
      updated_at: new Date().toISOString(),
      stocks: Object.fromEntries(results.map((result) => [
        result.stockCode,
        {
          path: `${result.stockCode}/${tf}.parquet`,
          stored_bars: result.storedBars,
          latest_timestamp: result.latestTimestamp
        }
      ]))
    };
    await this.writeJsonSafely(manifestPath, payload);
  }

  private canonicalFilePath(stockCode: string): string {
    this.canonicalKey(stockCode);
    const tf = this.config.timeframeMinutes === 1440 ? "1d" : `${this.config.timeframeMinutes}m`;
    return path.join(
      this.config.resolvedCanonicalDir,
      stockCode,
      `${tf}.parquet`
    );
  }

  private rawFilePath(stockCode: string, date: string): string {
    this.rawKey(stockCode, date);
    const tf = this.config.timeframeMinutes === 1440 ? "1d" : "1m";
    return path.join(
      this.config.resolvedRawDir,
      stockCode,
      tf,
      `${date}.parquet`
    );
  }

  private async readParquetFile(filePath: string): Promise<OhlcvBar[]> {
    await ensureWasm();
    await this.recoverInterruptedReplace(filePath);
    try {
      const bytes = await fs.readFile(filePath);
      const wasmTable = readParquet(bytes);
      const table = tableFromIPC(wasmTable.intoIPCStream());
      const bars = table.toArray().map((row) => {
        const value = row.toJSON() as Record<string, unknown>;
        return this.recordToBar(value);
      }).sort((left, right) => (
        left.timestamp.getTime() - right.timestamp.getTime()
      ));
      this.validateBars(bars);
      return bars;
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === "ENOENT") {
        return [];
      }
      throw error;
    }
  }

  private async mergeParquetFile(
    filePath: string,
    incoming: OhlcvBar[],
    currentSnapshot?: OhlcvBar[]
  ): Promise<OhlcvBar[]> {
    if (incoming.length === 0) {
      return currentSnapshot ?? this.readParquetFile(filePath);
    }
    const current = currentSnapshot ?? await this.readParquetFile(filePath);
    this.validateBars(incoming);
    const merged = new Map<number, OhlcvBar>();
    for (const bar of [...current, ...incoming]) {
      merged.set(bar.timestamp.getTime(), bar);
    }
    const bars = [...merged.values()].sort(
      (left, right) => left.timestamp.getTime() - right.timestamp.getTime()
    );
    if (!this.barsEqual(current, bars)) {
      await this.writeSafely(filePath, bars);
    }
    return bars;
  }

  private async writeSafely(filePath: string, bars: OhlcvBar[]): Promise<void> {
    await ensureWasm();
    this.validateBars(bars);
    await fs.mkdir(path.dirname(filePath), { recursive: true });
    const table = tableFromArrays({
      timestamp: bars.map((bar) => bar.timestamp),
      open: Float64Array.from(bars, (bar) => bar.open),
      high: Float64Array.from(bars, (bar) => bar.high),
      low: Float64Array.from(bars, (bar) => bar.low),
      close: Float64Array.from(bars, (bar) => bar.close),
      volume: BigInt64Array.from(bars, (bar) => BigInt(bar.volume))
    });
    const wasmTable = WasmTable.fromIPCStream(tableToIPC(table, "stream"));
    const writerProperties = new WriterPropertiesBuilder()
      .setCompression(Compression.ZSTD)
      .build();
    const bytes = writeParquet(wasmTable, writerProperties);

    const temporary = `${filePath}.${process.pid}.${Date.now()}.tmp`;
    const expectedHash = createHash("sha256").update(bytes).digest("hex");
    await fs.writeFile(temporary, bytes);
    await this.validateWrittenFile(temporary, bars.length);
    await this.replaceFile(temporary, filePath, expectedHash);
  }

  private async writeJsonSafely(
    filePath: string,
    payload: unknown
  ): Promise<void> {
    await fs.mkdir(path.dirname(filePath), { recursive: true });
    const temporary = `${filePath}.${process.pid}.${Date.now()}.tmp`;
    const data = JSON.stringify(payload, null, 2);
    const expectedHash = createHash("sha256").update(data, "utf8").digest("hex");
    await fs.writeFile(temporary, data, "utf8");
    await this.replaceFile(temporary, filePath, expectedHash);
  }

  private async hashFile(filePath: string): Promise<string> {
    const bytes = await fs.readFile(filePath);
    return createHash("sha256").update(bytes).digest("hex");
  }

  private async validateWrittenFile(
    filePath: string,
    expectedRows: number
  ): Promise<void> {
    const bytes = await fs.readFile(filePath);
    const wasmTable = readParquet(bytes);
    const table = tableFromIPC(wasmTable.intoIPCStream());
    if (table.numRows !== expectedRows) {
      throw new Error(
        `Parquet 쓰기 검증 실패: expected=${expectedRows}, actual=${table.numRows}`
      );
    }
  }

  private async replaceFile(
    temporary: string,
    target: string,
    expectedHash: string
  ): Promise<void> {
    const backup = `${target}.bak`;
    await fs.rm(backup, { force: true });
    let movedOriginal = false;
    let installedTemporary = false;
    try {
      try {
        await fs.rename(target, backup);
        movedOriginal = true;
      } catch (error) {
        if ((error as NodeJS.ErrnoException).code !== "ENOENT") {
          throw error;
        }
      }
      await fs.rename(temporary, target);
      installedTemporary = true;
      if (await this.hashFile(target) !== expectedHash) {
        throw new Error("로컬 저장 SHA-256 검증에 실패했습니다.");
      }
      await fs.rm(backup, { force: true });
    } catch (error) {
      await fs.rm(temporary, { force: true });
      if (movedOriginal) {
        try {
          if (installedTemporary) {
            await fs.rm(target, { force: true });
          }
          await fs.rename(backup, target);
        } catch {
          // 다음 시작 시 backup 파일에서 복구합니다.
        }
      } else if (installedTemporary) {
        await fs.rm(target, { force: true });
      }
      throw error;
    }
  }

  private async recoverInterruptedReplace(target: string): Promise<void> {
    const backup = `${target}.bak`;
    try {
      await fs.access(target);
      await fs.rm(backup, { force: true });
    } catch {
      try {
        await fs.rename(backup, target);
      } catch (error) {
        if ((error as NodeJS.ErrnoException).code !== "ENOENT") {
          throw error;
        }
      }
    }
  }

  private recordToBar(record: Record<string, unknown>): OhlcvBar {
    const rawTimestamp = record.timestamp;
    const timestamp = rawTimestamp instanceof Date
      ? rawTimestamp
      : new Date(Number(rawTimestamp));
    return {
      timestamp,
      open: Number(record.open),
      high: Number(record.high),
      low: Number(record.low),
      close: Number(record.close),
      volume: Number(record.volume)
    };
  }

  private validateBars(bars: OhlcvBar[]): void {
    const failures: QuarantineFailure[] = [];
    const validBars: OhlcvBar[] = [];
    for (const [rowIndex, bar] of bars.entries()) {
      const failure = this.validateBar(bar, rowIndex);
      if (failure) {
        failures.push(failure);
      } else {
        validBars.push(bar);
      }
    }
    if (failures.length > 0) {
      throw new OhlcvValidationError(failures, validBars);
    }
  }

  private barsEqual(left: OhlcvBar[], right: OhlcvBar[]): boolean {
    return left.length === right.length && left.every((bar, index) => {
      const other = right[index];
      return other !== undefined
        && bar.timestamp.getTime() === other.timestamp.getTime()
        && bar.open === other.open
        && bar.high === other.high
        && bar.low === other.low
        && bar.close === other.close
        && bar.volume === other.volume;
    });
  }

  private validateBar(
    bar: OhlcvBar,
    rowIndex: number
  ): QuarantineFailure | null {
    if (Number.isNaN(bar.timestamp.getTime())) {
      return {
        row_index: rowIndex,
        field: "timestamp",
        code: "INVALID_TIMESTAMP",
        message: "유효하지 않은 timestamp입니다."
      };
    }
    if (
      ![bar.open, bar.high, bar.low, bar.close].every(
        (value) => Number.isFinite(value) && value > 0
      )
      || !Number.isSafeInteger(bar.volume)
      || bar.volume < 0
      || bar.low > bar.high
      || bar.open < bar.low
      || bar.open > bar.high
      || bar.close < bar.low
      || bar.close > bar.high
    ) {
      return {
        row_index: rowIndex,
        code: "INVALID_OHLCV",
        message: "OHLCV 값 또는 범위가 유효하지 않습니다."
      };
    }
    return null;
  }
}

export { LocalDatasetStore as ParquetStore };
