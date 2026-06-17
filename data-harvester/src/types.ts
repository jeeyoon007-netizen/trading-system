export interface MinuteBar {
  timestamp: Date;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

export interface OhlcvBar extends MinuteBar {}

export interface KisMinutePage {
  bars: MinuteBar[];
  responseCode: string;
  message: string;
}

export interface KisDailyPage {
  bars: OhlcvBar[];
  responseCode: string;
  message: string;
}

export interface StockCollectionResult {
  stockCode: string;
  fetchedMinutes: number;
  completedBars: number;
  storedBars: number;
  latestTimestamp: string | null;
}

export interface QueryRange {
  from: string;
  to: string;
}

export interface StockRunManifest {
  status: "success" | "failed";
  stock_code: string;
  query_range: QueryRange;
  fetched_rows: number;
  completed_bars: number;
  raw_path: string;
  raw_hash: string | null;
  canonical_path: string;
  canonical_hash: string | null;
  failure: RunFailure | null;
}

export interface RunFailure {
  stock_code: string | null;
  error_code: string;
  message: string;
}

export interface RunManifest {
  schema_version: "1.1.0";
  run_id: string;
  environment: "real" | "demo";
  status: "success" | "failed" | "partial";
  started_at: string;
  finished_at: string;
  stocks: StockRunManifest[];
  failure: RunFailure | null;
}

export interface QuarantineFailure {
  row_index?: number;
  field?: string;
  code: string;
  message: string;
}

export interface QuarantineReport {
  schema_version: "1.0.0";
  run_id: string;
  environment: "real" | "demo";
  stock_code: string;
  reason: string;
  recorded_at: string;
  failures: QuarantineFailure[];
  valid_rows: Array<{
    timestamp: string;
    open: number;
    high: number;
    low: number;
    close: number;
    volume: number;
  }>;
}
