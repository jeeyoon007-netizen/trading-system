const segmentPattern = /^[A-Za-z0-9][A-Za-z0-9._-]*$/;
const timeframePattern = /^[1-9][0-9]*[mhd]$/;
const datePattern = /^\d{4}(-\d{2}-\d{2})?$/;

export function validateStorageKey(key: string): string {
  if (!key || key.startsWith("/") || key.includes("\\")) {
    throw new Error(`잘못된 storage key입니다: ${JSON.stringify(key)}`);
  }
  const segments = key.split("/");
  if (segments.some((segment) => (
    segment === ""
    || segment === "."
    || segment === ".."
    || !segmentPattern.test(segment)
  ))) {
    throw new Error(`잘못된 storage key입니다: ${JSON.stringify(key)}`);
  }
  return key;
}

export function rawDatasetKey(
  source: string,
  symbol: string,
  timeframe: string,
  date: string
): string {
  validateTimeframe(timeframe);
  if (!datePattern.test(date)) {
    throw new Error(`잘못된 dataset 날짜입니다: ${JSON.stringify(date)}`);
  }
  return validateStorageKey(
    `datasets/raw/${source}/${symbol}/${timeframe}/${date}.parquet`
  );
}

export function canonicalDatasetKey(
  symbol: string,
  timeframe: string
): string {
  validateTimeframe(timeframe);
  return validateStorageKey(
    `datasets/canonical/${symbol}/${timeframe}.parquet`
  );
}

function validateTimeframe(timeframe: string): void {
  if (!timeframePattern.test(timeframe)) {
    throw new Error(`잘못된 timeframe입니다: ${JSON.stringify(timeframe)}`);
  }
}
