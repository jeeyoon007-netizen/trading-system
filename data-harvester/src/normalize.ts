import { z } from "zod";

import { parseKisTimestamp, parseKisDailyDate } from "./time.js";
import type { MinuteBar, OhlcvBar, QuarantineFailure } from "./types.js";

const kisMinuteRowSchema = z.object({
  stck_bsop_date: z.string(),
  stck_cntg_hour: z.string(),
  stck_oprc: z.string(),
  stck_hgpr: z.string(),
  stck_lwpr: z.string(),
  stck_prpr: z.string(),
  cntg_vol: z.string()
}).loose();

const kisDailyRowSchema = z.object({
  stck_bsop_date: z.string(),
  stck_oprc: z.string(),
  stck_hgpr: z.string(),
  stck_lwpr: z.string(),
  stck_clpr: z.string(),
  acml_vol: z.string()
}).loose();

export class KisNormalizationError extends Error {
  constructor(
    readonly failures: QuarantineFailure[],
    readonly validBars: MinuteBar[]
  ) {
    super("KIS 1분봉 응답 정규화 또는 OHLCV 검증에 실패했습니다.");
    this.name = "KisNormalizationError";
  }
}

function positiveNumber(value: string, field: string): number {
  const parsed = Number(value);
  if (!Number.isFinite(parsed) || parsed <= 0) {
    throw new Error(`${field} 값은 양수여야 합니다.`);
  }
  return parsed;
}

function nonNegativeInteger(value: string, field: string): number {
  const parsed = Number(value);
  if (!Number.isSafeInteger(parsed) || parsed < 0) {
    throw new Error(`${field} 값은 0 이상의 정수여야 합니다.`);
  }
  return parsed;
}

export function normalizeKisMinuteRows(rows: unknown[]): MinuteBar[] {
  const byTimestamp = new Map<number, MinuteBar>();
  const failures: QuarantineFailure[] = [];

  for (const [rowIndex, raw] of rows.entries()) {
    try {
      const parsed = kisMinuteRowSchema.safeParse(raw);
      if (!parsed.success) {
        for (const issue of parsed.error.issues) {
          failures.push({
            row_index: rowIndex,
            field: issue.path.join(".") || undefined,
            code: "INVALID_KIS_ROW_SCHEMA",
            message: issue.message
          });
        }
        continue;
      }

      const row = parsed.data;
      const bar: MinuteBar = {
        timestamp: parseKisTimestamp(row.stck_bsop_date, row.stck_cntg_hour),
        open: positiveNumber(row.stck_oprc, "stck_oprc"),
        high: positiveNumber(row.stck_hgpr, "stck_hgpr"),
        low: positiveNumber(row.stck_lwpr, "stck_lwpr"),
        close: positiveNumber(row.stck_prpr, "stck_prpr"),
        volume: nonNegativeInteger(row.cntg_vol, "cntg_vol")
      };
      if (
        bar.low > bar.high
        || bar.open < bar.low
        || bar.open > bar.high
        || bar.close < bar.low
        || bar.close > bar.high
      ) {
        failures.push({
          row_index: rowIndex,
          code: "INVALID_OHLC_RANGE",
          message: "OHLC 값이 low와 high 범위를 벗어났습니다."
        });
        continue;
      }
      byTimestamp.set(bar.timestamp.getTime(), bar);
    } catch (error) {
      failures.push({
        row_index: rowIndex,
        code: "INVALID_OHLCV_VALUE",
        message: error instanceof Error ? error.message : "알 수 없는 검증 오류"
      });
    }
  }

  const bars = [...byTimestamp.values()].sort(
    (left, right) => left.timestamp.getTime() - right.timestamp.getTime()
  );
  if (failures.length > 0) {
    throw new KisNormalizationError(failures, bars);
  }
  return bars;
}

export function normalizeKisDailyRows(rows: unknown[]): OhlcvBar[] {
  const byTimestamp = new Map<number, OhlcvBar>();
  const failures: QuarantineFailure[] = [];

  for (const [rowIndex, raw] of rows.entries()) {
    try {
      const parsed = kisDailyRowSchema.safeParse(raw);
      if (!parsed.success) {
        for (const issue of parsed.error.issues) {
          failures.push({
            row_index: rowIndex,
            field: issue.path.join(".") || undefined,
            code: "INVALID_KIS_ROW_SCHEMA",
            message: issue.message
          });
        }
        continue;
      }

      const row = parsed.data;
      const bar: OhlcvBar = {
        timestamp: parseKisDailyDate(row.stck_bsop_date),
        open: positiveNumber(row.stck_oprc, "stck_oprc"),
        high: positiveNumber(row.stck_hgpr, "stck_hgpr"),
        low: positiveNumber(row.stck_lwpr, "stck_lwpr"),
        close: positiveNumber(row.stck_clpr, "stck_clpr"),
        volume: nonNegativeInteger(row.acml_vol, "acml_vol")
      };
      if (
        bar.low > bar.high
        || bar.open < bar.low
        || bar.open > bar.high
        || bar.close < bar.low
        || bar.close > bar.high
      ) {
        failures.push({
          row_index: rowIndex,
          code: "INVALID_OHLC_RANGE",
          message: "OHLC 값이 low와 high 범위를 벗어났습니다."
        });
        continue;
      }
      byTimestamp.set(bar.timestamp.getTime(), bar);
    } catch (error) {
      failures.push({
        row_index: rowIndex,
        code: "INVALID_OHLCV_VALUE",
        message: error instanceof Error ? error.message : "알 수 없는 검증 오류"
      });
    }
  }

  const bars = [...byTimestamp.values()].sort(
    (left, right) => left.timestamp.getTime() - right.timestamp.getTime()
  );
  if (failures.length > 0) {
    throw new KisNormalizationError(failures, bars);
  }
  return bars;
}
