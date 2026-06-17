import type {
  OhlcvBar,
  QuarantineReport,
  RunManifest,
  StockCollectionResult
} from "./types.js";

export interface DatasetSink {
  readBars(stockCode: string): Promise<OhlcvBar[]>;
  mergeBars(stockCode: string, incoming: OhlcvBar[]): Promise<OhlcvBar[]>;
  readRawBars(stockCode: string, date: string): Promise<OhlcvBar[]>;
  mergeRawBars(
    stockCode: string,
    date: string,
    incoming: OhlcvBar[],
    current?: OhlcvBar[]
  ): Promise<OhlcvBar[]>;
  hashBars(stockCode: string): Promise<string>;
  hashRawBars(stockCode: string, date: string): Promise<string>;
  canonicalKey(stockCode: string): string;
  rawKey(stockCode: string, date: string): string;
  writeRunManifest(manifest: RunManifest): Promise<void>;
  writeQuarantine(report: QuarantineReport): Promise<void>;
  updateManifest(results: StockCollectionResult[]): Promise<void>;
}
