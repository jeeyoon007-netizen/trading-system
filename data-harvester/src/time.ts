const SEOUL_OFFSET_MS = 9 * 60 * 60 * 1000;

export function parseKisTimestamp(dateValue: string, timeValue: string): Date {
  if (!/^\d{8}$/.test(dateValue) || !/^\d{6}$/.test(timeValue)) {
    throw new Error(`잘못된 KIS 시각 형식: ${dateValue} ${timeValue}`);
  }
  const year = Number(dateValue.slice(0, 4));
  const month = Number(dateValue.slice(4, 6)) - 1;
  const day = Number(dateValue.slice(6, 8));
  const hour = Number(timeValue.slice(0, 2));
  const minute = Number(timeValue.slice(2, 4));
  const second = Number(timeValue.slice(4, 6));

  // Research Layer는 timezone 없는 한국 장 시각을 사용하므로 UTC 필드에 벽시각을 보존합니다.
  return new Date(Date.UTC(year, month, day, hour, minute, second));
}

export function parseKisDailyDate(dateValue: string): Date {
  if (!/^\d{8}$/.test(dateValue)) {
    throw new Error(`잘못된 KIS 날짜 형식: ${dateValue}`);
  }
  const year = Number(dateValue.slice(0, 4));
  const month = Number(dateValue.slice(4, 6)) - 1;
  const day = Number(dateValue.slice(6, 8));

  // Research Layer는 timezone 없는 한국 장 시각을 사용하므로 UTC 필드에 벽시각을 보존합니다. (일봉의 경우 00:00:00 사용)
  return new Date(Date.UTC(year, month, day, 0, 0, 0));
}

export function nowInSeoulWallClock(now = new Date()): Date {
  return new Date(now.getTime() + SEOUL_OFFSET_MS);
}

export function formatKisDate(wallClock: Date): string {
  return [
    wallClock.getUTCFullYear().toString().padStart(4, "0"),
    (wallClock.getUTCMonth() + 1).toString().padStart(2, "0"),
    wallClock.getUTCDate().toString().padStart(2, "0")
  ].join("");
}

export function formatKisTime(wallClock: Date): string {
  return [
    wallClock.getUTCHours().toString().padStart(2, "0"),
    wallClock.getUTCMinutes().toString().padStart(2, "0"),
    wallClock.getUTCSeconds().toString().padStart(2, "0")
  ].join("");
}

export function dateKey(wallClock: Date): string {
  return formatKisDate(wallClock);
}

export function timeToSeconds(value: string): number {
  return Number(value.slice(0, 2)) * 3600
    + Number(value.slice(2, 4)) * 60
    + Number(value.slice(4, 6));
}

export function wallClockSeconds(wallClock: Date): number {
  return wallClock.getUTCHours() * 3600
    + wallClock.getUTCMinutes() * 60
    + wallClock.getUTCSeconds();
}

export function clampQueryTime(wallClock: Date, close: string): string {
  const current = formatKisTime(wallClock);
  return current > close ? close : current;
}

export function isWeekday(wallClock: Date): boolean {
  const day = wallClock.getUTCDay();
  return day >= 1 && day <= 5;
}

export function sleep(milliseconds: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}
