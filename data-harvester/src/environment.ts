import fs from "node:fs";
import path from "node:path";

import { config as loadDotenv } from "dotenv";

export function loadEnvironment(): string | null {
  const candidates = [
    process.env.ENV_FILE?.trim(),
    path.resolve(".env.paper"),
    path.resolve("research/.env.paper"),
    path.resolve("../research/.env.paper"),
    path.resolve("research/.env"),
    path.resolve("../research/.env")
  ].filter((value): value is string => Boolean(value));
  const envPath = candidates.find((candidate) => fs.existsSync(candidate));

  if (!envPath) {
    return null;
  }

  const parsed = loadDotenv({
    path: envPath,
    override: false,
    quiet: true,
    processEnv: {}
  }).parsed ?? {};
  const allowed = [
    "KIS_PAPER_APP_KEY",
    "KIS_PAPER_APP_SECRET",
    "KIS_MOCK_APP_KEY",
    "KIS_MOCK_APP_SECRET",
    "SUPABASE_URL",
    "SUPABASE_SERVICE_ROLE_KEY",
    "SUPABASE_KIS_OHLCV_TABLE",
    "SUPABASE_BATCH_SIZE",
    "CLOUDFLARE_R2_ACCOUNT_ID",
    "CLOUDFLARE_R2_ACCESS_KEY_ID",
    "CLOUDFLARE_R2_SECRET_ACCESS_KEY",
    "CLOUDFLARE_R2_BUCKET",
    "CLOUDFLARE_R2_PREFIX"
  ];
  for (const name of allowed) {
    if (process.env[name] === undefined && parsed[name] !== undefined) {
      process.env[name] = parsed[name];
    }
  }
  return envPath;
}
