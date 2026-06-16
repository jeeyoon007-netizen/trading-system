import fs from "node:fs/promises";
import path from "node:path";

import { z } from "zod";

const timeSchema = z.string().regex(/^\d{6}$/);

const configSchema = z.object({
  storage: z.object({
    backend: z.enum(["local", "r2"]).default("local")
  }).default({ backend: "local" }),
  environment: z.literal("demo"),
  marketCode: z.string().min(1),
  targetStocks: z.array(z.string().regex(/^\d{6}$/)).default([]),
  universe: z.object({
    enabled: z.boolean().default(true),
    initialSize: z.number().int().min(1).max(50).default(30),
    expandedSize: z.number().int().min(1).max(50).default(50),
    stableDaysBeforeExpansion: z.number().int().min(1).default(10),
    markets: z.array(z.enum(["KOSPI", "KOSDAQ"])).min(1)
      .default(["KOSPI", "KOSDAQ"])
  }).default({
    enabled: true,
    initialSize: 30,
    expandedSize: 50,
    stableDaysBeforeExpansion: 10,
    markets: ["KOSPI", "KOSDAQ"]
  }),
  timeframeMinutes: z.number().int().positive(),
  outputDir: z.string().min(1).optional(),
  paths: z.object({
    rawDir: z.string().min(1).default("data/harvest/raw"),
    canonicalDir: z.string().min(1).optional(),
    manifestDir: z.string().min(1).default("data/harvest/manifests"),
    quarantineDir: z.string().min(1).default("data/harvest/quarantine")
  }).optional(),
  stateDir: z.string().min(1),
  pollIntervalMs: z.number().int().min(1000),
  requestIntervalMs: z.number().int().min(0),
  requestTimeoutMs: z.number().int().positive(),
  maxPagesPerStock: z.number().int().positive(),
  retry: z.object({
    maxAttempts: z.number().int().positive(),
    baseDelayMs: z.number().int().min(0),
    maxDelayMs: z.number().int().positive()
  }),
  session: z.object({
    open: timeSchema,
    close: timeSchema,
    collectionStart: timeSchema,
    collectionEnd: timeSchema
  }),
  api: z.object({
    realBaseUrl: z.url(),
    demoBaseUrl: z.url()
  })
}).superRefine((value, context) => {
  if (!value.universe.enabled && value.targetStocks.length === 0) {
    context.addIssue({
      code: "custom",
      path: ["targetStocks"],
      message: "자동 유니버스를 사용하지 않으면 targetStocks가 필요합니다."
    });
  }
  if (value.universe.expandedSize < value.universe.initialSize) {
    context.addIssue({
      code: "custom",
      path: ["universe", "expandedSize"],
      message: "expandedSize는 initialSize보다 작을 수 없습니다."
    });
  }
  if (!value.outputDir && !value.paths?.canonicalDir) {
    context.addIssue({
      code: "custom",
      path: ["paths", "canonicalDir"],
      message: "outputDir 또는 paths.canonicalDir 중 하나가 필요합니다."
    });
  }
  if (new Set(value.targetStocks).size !== value.targetStocks.length) {
    context.addIssue({
      code: "custom",
      path: ["targetStocks"],
      message: "targetStocks에 중복 종목이 있습니다."
    });
  }
  if (value.retry.baseDelayMs > value.retry.maxDelayMs) {
    context.addIssue({
      code: "custom",
      path: ["retry"],
      message: "baseDelayMs는 maxDelayMs보다 클 수 없습니다."
    });
  }
  if (value.session.open >= value.session.close) {
    context.addIssue({
      code: "custom",
      path: ["session"],
      message: "장 시작 시각은 장 종료 시각보다 빨라야 합니다."
    });
  }
});

export type HarvesterConfig = z.infer<typeof configSchema> & {
  configPath: string;
  rootDir: string;
  resolvedOutputDir: string;
  resolvedRawDir: string;
  resolvedCanonicalDir: string;
  resolvedManifestDir: string;
  resolvedQuarantineDir: string;
  resolvedStateDir: string;
  baseUrl: string;
};

export async function loadConfig(configPath: string): Promise<HarvesterConfig> {
  const resolvedConfigPath = path.resolve(configPath);
  const raw = JSON.parse(await fs.readFile(resolvedConfigPath, "utf8")) as unknown;
  const parsed = configSchema.parse(raw);
  const rootDir = path.dirname(resolvedConfigPath);
  const canonicalDir = parsed.paths?.canonicalDir ?? parsed.outputDir!;

  return {
    ...parsed,
    configPath: resolvedConfigPath,
    rootDir,
    // resolvedOutputDir은 기존 호출부와 외부 사용자를 위한 canonical 별칭입니다.
    resolvedOutputDir: path.resolve(rootDir, canonicalDir),
    resolvedRawDir: path.resolve(
      rootDir,
      parsed.paths?.rawDir ?? "data/harvest/raw"
    ),
    resolvedCanonicalDir: path.resolve(rootDir, canonicalDir),
    resolvedManifestDir: path.resolve(
      rootDir,
      parsed.paths?.manifestDir ?? "data/harvest/manifests"
    ),
    resolvedQuarantineDir: path.resolve(
      rootDir,
      parsed.paths?.quarantineDir ?? "data/harvest/quarantine"
    ),
    resolvedStateDir: path.resolve(rootDir, parsed.stateDir),
    baseUrl: parsed.api.demoBaseUrl
  };
}

export function loadCredentials(): { appKey: string; appSecret: string } {
  assertPaperOnlyEnvironment();
  const appKey = (
    process.env.KIS_PAPER_APP_KEY
    ?? process.env.KIS_MOCK_APP_KEY
  )?.trim();
  const appSecret = (
    process.env.KIS_PAPER_APP_SECRET
    ?? process.env.KIS_MOCK_APP_SECRET
  )?.trim();
  if (!appKey || !appSecret) {
    throw new Error(
      "KIS_PAPER_APP_KEY/KIS_PAPER_APP_SECRET 또는 "
      + "KIS_MOCK_APP_KEY/KIS_MOCK_APP_SECRET가 필요합니다."
    );
  }
  return { appKey, appSecret };
}

export function assertPaperOnlyEnvironment(): void {
  const forbidden = [
    "KIS_APP_KEY",
    "KIS_APP_SECRET",
    "KIS_ACCOUNT",
    "KIS_ACCOUNT_NUMBER"
  ].filter((name) => Boolean(process.env[name]?.trim()));
  if (forbidden.length > 0) {
    throw new Error(
      `실전 KIS 환경 변수가 감지되어 종료합니다: ${forbidden.join(", ")}`
    );
  }
}

export interface SupabaseCredentials {
  url: string;
  serviceRoleKey: string;
  table: string;
  batchSize: number;
}

export interface R2Credentials {
  accountId: string;
  accessKeyId: string;
  secretAccessKey: string;
  bucket: string;
  prefix: string;
}

export function loadR2Credentials(
  config: HarvesterConfig
): R2Credentials | null {
  if (config.storage.backend !== "r2") {
    return null;
  }
  const values = {
    accountId: process.env.CLOUDFLARE_R2_ACCOUNT_ID?.trim(),
    accessKeyId: process.env.CLOUDFLARE_R2_ACCESS_KEY_ID?.trim(),
    secretAccessKey: process.env.CLOUDFLARE_R2_SECRET_ACCESS_KEY?.trim(),
    bucket: process.env.CLOUDFLARE_R2_BUCKET?.trim(),
    prefix: process.env.CLOUDFLARE_R2_PREFIX?.trim() || "paper"
  };
  const missing = Object.entries(values)
    .filter(([, value]) => !value)
    .map(([name]) => name);
  if (missing.length > 0) {
    throw new Error(`R2 환경 변수가 부족합니다: ${missing.join(", ")}`);
  }
  if (!/^[A-Za-z0-9][A-Za-z0-9._/-]*$/.test(values.prefix!)) {
    throw new Error("CLOUDFLARE_R2_PREFIX 형식이 유효하지 않습니다.");
  }
  return values as R2Credentials;
}

export function loadSupabaseCredentials(): SupabaseCredentials | null {
  const url = process.env.SUPABASE_URL?.trim();
  const serviceRoleKey = process.env.SUPABASE_SERVICE_ROLE_KEY?.trim();

  if (!url && !serviceRoleKey) {
    return null;
  }
  if (!url || !serviceRoleKey) {
    throw new Error(
      "Supabase 적재에는 SUPABASE_URL과 SUPABASE_SERVICE_ROLE_KEY가 모두 필요합니다."
    );
  }

  const parsedUrl = z.url().parse(url);
  const table = process.env.SUPABASE_KIS_OHLCV_TABLE?.trim() || "kis_ohlcv";
  if (!/^[a-z_][a-z0-9_]*$/.test(table)) {
    throw new Error("SUPABASE_KIS_OHLCV_TABLE은 영문 소문자, 숫자, 밑줄만 사용할 수 있습니다.");
  }

  const rawBatchSize = process.env.SUPABASE_BATCH_SIZE?.trim() || "500";
  const batchSize = Number(rawBatchSize);
  if (!Number.isSafeInteger(batchSize) || batchSize < 1 || batchSize > 1000) {
    throw new Error("SUPABASE_BATCH_SIZE는 1 이상 1000 이하의 정수여야 합니다.");
  }

  return { url: parsedUrl, serviceRoleKey, table, batchSize };
}
