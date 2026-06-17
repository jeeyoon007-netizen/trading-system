import fs from "node:fs/promises";
import path from "node:path";

import { z } from "zod";

import type { HarvesterConfig } from "./config.js";
import {
  KisNormalizationError,
  normalizeKisMinuteRows,
  normalizeKisDailyRows
} from "./normalize.js";
import { sleep } from "./time.js";
import type { KisMinutePage, KisDailyPage } from "./types.js";

const tokenResponseSchema = z.object({
  access_token: z.string().min(1),
  expires_in: z.coerce.number().positive().optional(),
  access_token_token_expired: z.string().optional()
}).loose();

const tokenCacheSchema = z.object({
  accessToken: z.string().min(1),
  expiresAt: z.string().datetime()
});

const minuteResponseSchema = z.object({
  rt_cd: z.string(),
  msg_cd: z.string().default(""),
  msg1: z.string().default(""),
  output2: z.array(z.unknown()).default([])
}).loose();

interface TokenCache {
  accessToken: string;
  expiresAt: string;
}

interface KisClientOptions {
  config: HarvesterConfig;
  appKey: string;
  appSecret: string;
  fetchFn?: typeof fetch;
  sleepFn?: (milliseconds: number) => Promise<void>;
}

export interface UniverseStock {
  stockCode: string;
  market: "KOSPI" | "KOSDAQ";
  tradeAmount: number;
}

export class KisApiError extends Error {
  constructor(
    message: string,
    readonly status?: number,
    readonly code?: string,
    readonly retryable = false
  ) {
    super(message);
  }
}

export class KisClient {
  private readonly fetchFn: typeof fetch;
  private readonly sleepFn: (milliseconds: number) => Promise<void>;
  private readonly tokenPath: string;
  private token: TokenCache | null = null;
  private lastRequestAt = 0;

  constructor(private readonly options: KisClientOptions) {
    this.fetchFn = options.fetchFn ?? fetch;
    this.sleepFn = options.sleepFn ?? sleep;
    this.tokenPath = path.join(options.config.resolvedStateDir, "token.json");
  }

  async fetchMinuteBars(stockCode: string, inputHour: string): Promise<KisMinutePage> {
    const params = new URLSearchParams({
      FID_COND_MRKT_DIV_CODE: this.options.config.marketCode,
      FID_INPUT_ISCD: stockCode,
      FID_INPUT_HOUR_1: inputHour,
      FID_PW_DATA_INCU_YN: "Y",
      FID_ETC_CLS_CODE: ""
    });
    const endpoint = "/uapi/domestic-stock/v1/quotations/inquire-time-itemchartprice";

    const payload = await this.requestJson(
      `${this.options.config.baseUrl}${endpoint}?${params.toString()}`,
      {
        method: "GET",
        headers: {
          authorization: `Bearer ${await this.getAccessToken()}`,
          appkey: this.options.appKey,
          appsecret: this.options.appSecret,
          tr_id: "FHKST03010200",
          custtype: "P"
        }
      },
      true
    );
    const parsedResponse = minuteResponseSchema.safeParse(payload);
    if (!parsedResponse.success) {
      throw new KisNormalizationError(
        parsedResponse.error.issues.map((issue) => ({
          field: issue.path.join(".") || undefined,
          code: "INVALID_KIS_RESPONSE_SCHEMA",
          message: issue.message
        })),
        []
      );
    }
    const response = parsedResponse.data;
    if (response.rt_cd !== "0") {
      throw new KisApiError(
        `KIS 분봉 조회 실패: ${response.msg_cd} ${response.msg1}`,
        200,
        response.msg_cd,
        this.isRetryableCode(response.msg_cd)
      );
    }

    return {
      bars: normalizeKisMinuteRows(response.output2),
      responseCode: response.msg_cd,
      message: response.msg1
    };
  }

  async fetchDailyBars(stockCode: string, startDate: string, endDate: string): Promise<KisDailyPage> {
    const params = new URLSearchParams({
      FID_COND_MRKT_DIV_CODE: this.options.config.marketCode,
      FID_INPUT_ISCD: stockCode,
      FID_INPUT_DATE_1: startDate,
      FID_INPUT_DATE_2: endDate,
      FID_PERIOD_DIV_CODE: "D",
      FID_ORG_ADJ_PRC: "0"
    });
    const endpoint = "/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice";

    const payload = await this.requestJson(
      `${this.options.config.baseUrl}${endpoint}?${params.toString()}`,
      {
        method: "GET",
        headers: {
          authorization: `Bearer ${await this.getAccessToken()}`,
          appkey: this.options.appKey,
          appsecret: this.options.appSecret,
          tr_id: "FHKST03010100",
          custtype: "P"
        }
      },
      true
    );
    const parsedResponse = minuteResponseSchema.safeParse(payload);
    if (!parsedResponse.success) {
      throw new KisNormalizationError(
        parsedResponse.error.issues.map((issue) => ({
          field: issue.path.join(".") || undefined,
          code: "INVALID_KIS_RESPONSE_SCHEMA",
          message: issue.message
        })),
        []
      );
    }
    const response = parsedResponse.data;
    if (response.rt_cd !== "0") {
      throw new KisApiError(
        `KIS 일봉 조회 실패: ${response.msg_cd} ${response.msg1}`,
        200,
        response.msg_cd,
        this.isRetryableCode(response.msg_cd)
      );
    }

    return {
      bars: normalizeKisDailyRows(response.output2),
      responseCode: response.msg_cd,
      message: response.msg1
    };
  }

  async fetchVolumeRank(
    market: "KOSPI" | "KOSDAQ"
  ): Promise<UniverseStock[]> {
    const params = new URLSearchParams({
      FID_COND_MRKT_DIV_CODE: "J",
      FID_COND_SCR_DIV_CODE: "20171",
      FID_INPUT_ISCD: market === "KOSPI" ? "0001" : "1001",
      FID_DIV_CLS_CODE: "1",
      FID_BLNG_CLS_CODE: "3",
      FID_TRGT_CLS_CODE: "111111111",
      FID_TRGT_EXLS_CLS_CODE: "1111111111",
      FID_INPUT_PRICE_1: "",
      FID_INPUT_PRICE_2: "",
      FID_VOL_CNT: "",
      FID_INPUT_DATE_1: ""
    });
    const endpoint = "/uapi/domestic-stock/v1/quotations/volume-rank";
    const payload = await this.requestJson(
      `${this.options.config.baseUrl}${endpoint}?${params.toString()}`,
      {
        method: "GET",
        headers: {
          authorization: `Bearer ${await this.getAccessToken()}`,
          appkey: this.options.appKey,
          appsecret: this.options.appSecret,
          tr_id: "FHPST01710000",
          custtype: "P"
        }
      },
      true
    );
    const body = payload as {
      rt_cd?: unknown;
      msg_cd?: unknown;
      msg1?: unknown;
      output?: unknown;
    };
    if (body.rt_cd !== "0" || !Array.isArray(body.output)) {
      throw new KisApiError(
        `KIS 거래대금 순위 조회 실패: ${String(body.msg_cd ?? "")} `
        + String(body.msg1 ?? ""),
        200,
        String(body.msg_cd ?? ""),
        this.isRetryableCode(String(body.msg_cd ?? ""))
      );
    }
    return body.output.flatMap((raw) => {
      if (!raw || typeof raw !== "object") {
        return [];
      }
      const row = raw as Record<string, unknown>;
      const stockCode = String(
        row.mksc_shrn_iscd ?? row.stck_shrn_iscd ?? row.pdno ?? ""
      ).trim();
      const tradeAmount = Number(
        row.acml_tr_pbmn ?? row.acml_tr_amt ?? row.acml_tr_prc ?? 0
      );
      if (!/^\d{6}$/.test(stockCode) || !Number.isFinite(tradeAmount)) {
        return [];
      }
      return [{ stockCode, market, tradeAmount }];
    });
  }

  async getAccessToken(forceRefresh = false): Promise<string> {
    if (!forceRefresh) {
      const cached = this.token ?? await this.readTokenCache();
      if (cached && Date.parse(cached.expiresAt) - Date.now() > 5 * 60_000) {
        this.token = cached;
        return cached.accessToken;
      }
    }

    const payload = await this.requestJson(
      `${this.options.config.baseUrl}/oauth2/tokenP`,
      {
        method: "POST",
        headers: {
          "content-type": "application/json",
          accept: "text/plain"
        },
        body: JSON.stringify({
          grant_type: "client_credentials",
          appkey: this.options.appKey,
          appsecret: this.options.appSecret
        })
      },
      false
    );
    const response = tokenResponseSchema.parse(payload);
    const expiresAt = this.resolveExpiration(response);
    this.token = {
      accessToken: response.access_token,
      expiresAt: expiresAt.toISOString()
    };
    await this.writeTokenCache(this.token);
    return this.token.accessToken;
  }

  private async requestJson(
    url: string,
    init: RequestInit,
    canRefreshToken: boolean
  ): Promise<unknown> {
    let refreshed = false;
    let lastError: unknown;

    for (let attempt = 1; attempt <= this.options.config.retry.maxAttempts; attempt += 1) {
      try {
        await this.applyRateLimit();
        const controller = new AbortController();
        const timeout = setTimeout(
          () => controller.abort(),
          this.options.config.requestTimeoutMs
        );
        let response: Response;
        try {
          response = await this.fetchFn(url, { ...init, signal: controller.signal });
        } finally {
          clearTimeout(timeout);
        }

        const text = await response.text();
        const payload = text ? JSON.parse(text) as unknown : {};
        if (
          canRefreshToken
          && !refreshed
          && (response.status === 401 || this.hasExpiredTokenCode(payload))
        ) {
          const accessToken = await this.getAccessToken(true);
          init = {
            ...init,
            headers: {
              ...Object.fromEntries(new Headers(init.headers).entries()),
              authorization: `Bearer ${accessToken}`
            }
          };
          refreshed = true;
          continue;
        }
        if (!response.ok) {
          throw new KisApiError(
            `KIS HTTP 오류: ${response.status} ${text.slice(0, 300)}`,
            response.status,
            undefined,
            response.status === 429 || response.status >= 500
          );
        }
        const apiError = this.retryableApiError(payload);
        if (apiError) {
          throw apiError;
        }
        return payload;
      } catch (error) {
        lastError = error;
        const retryable = error instanceof KisApiError
          ? error.retryable
          : error instanceof TypeError || (error instanceof Error && error.name === "AbortError");
        if (!retryable || attempt === this.options.config.retry.maxAttempts) {
          throw error;
        }
        await this.sleepFn(this.retryDelay(attempt));
      }
    }

    throw lastError;
  }

  private async applyRateLimit(): Promise<void> {
    const wait = this.lastRequestAt
      + this.options.config.requestIntervalMs
      - Date.now();
    if (wait > 0) {
      await this.sleepFn(wait);
    }
    this.lastRequestAt = Date.now();
  }

  private retryDelay(attempt: number): number {
    const exponential = this.options.config.retry.baseDelayMs * 2 ** (attempt - 1);
    const jitter = Math.floor(Math.random() * 501);
    return Math.min(exponential + jitter, this.options.config.retry.maxDelayMs);
  }

  private isRetryableCode(code: string): boolean {
    return code === "EGW00123" || code.startsWith("EGW");
  }

  private hasExpiredTokenCode(payload: unknown): boolean {
    if (!payload || typeof payload !== "object") {
      return false;
    }
    return (payload as { msg_cd?: unknown }).msg_cd === "EGW00123";
  }

  private retryableApiError(payload: unknown): KisApiError | null {
    if (!payload || typeof payload !== "object") {
      return null;
    }
    const body = payload as {
      rt_cd?: unknown;
      msg_cd?: unknown;
      msg1?: unknown;
    };
    const code = typeof body.msg_cd === "string" ? body.msg_cd : "";
    if (body.rt_cd === "0" || !this.isRetryableCode(code)) {
      return null;
    }
    return new KisApiError(
      `KIS 일시 오류: ${code} ${String(body.msg1 ?? "")}`,
      200,
      code,
      true
    );
  }

  private resolveExpiration(response: z.infer<typeof tokenResponseSchema>): Date {
    if (response.access_token_token_expired) {
      const normalized = response.access_token_token_expired.replace(" ", "T");
      const parsed = new Date(`${normalized}+09:00`);
      if (!Number.isNaN(parsed.getTime())) {
        return parsed;
      }
    }
    return new Date(Date.now() + (response.expires_in ?? 86_400) * 1000);
  }

  private async readTokenCache(): Promise<TokenCache | null> {
    try {
      const payload = JSON.parse(await fs.readFile(this.tokenPath, "utf8")) as unknown;
      return tokenCacheSchema.parse(payload);
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === "ENOENT") {
        return null;
      }
      return null;
    }
  }

  private async writeTokenCache(token: TokenCache): Promise<void> {
    await fs.mkdir(path.dirname(this.tokenPath), { recursive: true });
    const temporary = `${this.tokenPath}.tmp`;
    await fs.writeFile(temporary, JSON.stringify(token, null, 2), "utf8");
    await fs.rm(this.tokenPath, { force: true });
    await fs.rename(temporary, this.tokenPath);
  }
}
