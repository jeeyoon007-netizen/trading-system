import dotenv from "dotenv";
dotenv.config(); // 최상단에서 로드 (data-harvester/.env)

import path from "node:path";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { createClient } from "@supabase/supabase-js";
import { DailyDataCollector } from "./daily-collector.js";
import {
  assertPaperOnlyEnvironment,
  loadConfig,
  loadCredentials,
  loadR2Credentials,
  loadSupabaseCredentials
} from "./config.js";
import { loadEnvironment } from "./environment.js";
import { KisClient } from "./kis-client.js";
import { log } from "./logger.js";
import { createStore } from "./store-factory.js";

async function main(): Promise<void> {
  const configPath = process.env.KIS_HARVESTER_CONFIG
    ?? path.resolve("config.json");
  
  const baseConfig = await loadConfig(configPath);
  
  // Override config for daily collection
  const config = {
    ...baseConfig,
    timeframeMinutes: 1440,
    requestIntervalMs: 600, // KIS API Rate Limit 방어를 위해 600ms로 여유
    resolvedCanonicalDir: path.resolve(baseConfig.rootDir, "../research/data/kis_daily"),
    resolvedRawDir: path.resolve(baseConfig.rootDir, "data/harvest/raw_daily")
  };

  const envPath = loadEnvironment();
  assertPaperOnlyEnvironment();
  const credentials = loadCredentials();
  
  // For daily test, let's disable supabase but enable R2 uploads
  const supabaseCredentials = null;
  const r2Credentials = loadR2Credentials();
  
  const client = new KisClient({ config, ...credentials });
  const store = createStore(config, supabaseCredentials, r2Credentials);
  
  const collector = new DailyDataCollector({
    config,
    client,
    store,
    log: (message, fields) => log("info", message, fields)
  });

  log("info", "KIS 일봉 데이터 수집기 시작", {
    environment: config.environment,
    rawDir: config.resolvedRawDir,
    canonicalDir: config.resolvedCanonicalDir
  });

  let watchlists: string[] = [];
  try {
    const supabaseUrl = process.env.SUPABASE_URL?.trim();
    const supabaseKey = (process.env.SUPABASE_SERVICE_ROLE_KEY || process.env.SUPABASE_ANON_KEY)?.trim();
    if (supabaseUrl && supabaseKey) {
      const supabase = createClient(supabaseUrl, supabaseKey);
      const { data, error } = await supabase.from('watchlists').select('stock_code');
      if (!error && data) {
        watchlists = [...new Set(data.map(row => row.stock_code))];
        log("info", "Supabase 관심종목 로드 완료", { count: watchlists.length });
      } else if (error) {
        log("warn", "Supabase 관심종목 로드 실패", { error: error.message });
      }
    } else {
      log("warn", "Supabase 자격증명이 없어 관심종목 조회를 건너뜁니다.");
    }
  } catch (err: any) {
    log("error", "Supabase 조회 중 예외 발생", { error: err.message });
  }

  let autoTargets: string[] = [];
  try {
    const fetchFlow = async (marketCode: string) => {
      const res = await fetch(`https://stock-brv7.onrender.com/api/v1/market/investor-flow?market=${marketCode}`, { signal: AbortSignal.timeout(15000) });
      if (!res.ok) throw new Error(`API 오류: ${res.status}`);
      const json = await res.json();
      const codes: string[] = [];
      if (json.overlap && Array.isArray(json.overlap)) codes.push(...json.overlap.map((item: any) => item.code));
      if (json.highTurnover && Array.isArray(json.highTurnover)) codes.push(...json.highTurnover.map((item: any) => item.code));
      return codes;
    };
    const [kospiAuto, kosdaqAuto] = await Promise.all([
      fetchFlow('0001'),
      fetchFlow('1001')
    ]);
    autoTargets = [...kospiAuto, ...kosdaqAuto];
    log("info", "Render 서버 수급 종목 로드 완료", { count: autoTargets.length });
  } catch (error: any) {
    log("warn", "Render 서버 수급 종목 로드 실패, 기존 로직(거래대금) 폴백", { error: error.message });
    const { UniverseSelector } = await import("./universe.js");
    const universe = new UniverseSelector(config, client);
    if (config.universe.enabled) {
      const selected = await universe.select();
      autoTargets = selected.slice(0, 30); // 폴백 시 30개 종목 선택
    }
  }

  let targets = [...new Set([...watchlists, ...autoTargets, ...config.targetStocks])];
  targets = targets.slice(0, 100);
  
  log("info", "수집 대상 종목 확정", { totalCount: targets.length });

  // Collect for the targets
  const results = await collector.collectAll(targets);
  
  const completedBars = results.reduce((sum, result) => sum + result.completedBars, 0);
  log("info", "일봉 수집 완료", {
    completedBars
  });

  log("info", "일봉 데이터 검증 및 Manifest 생성 시작");
  const pythonPath = path.resolve(config.rootDir, "../research/.venv/Scripts/python.exe");
  const cliPath = path.resolve(config.rootDir, "../research");
  
  try {
    const { stdout } = await execFileAsync(
      pythonPath,
      ["-m", "orchestrator.cli", "daily-validate"],
      { 
        cwd: cliPath,
        env: { ...process.env, PYTHONIOENCODING: "utf-8" }
      }
    );
    log("info", "일봉 검증 및 Manifest 생성 완료", { stdout: stdout.trim() });
    
    await sendKakaoAlert(
      config.rootDir,
      "일봉 수집 및 검증 완료",
      `KIS 일봉 데이터 수집 및 검증이 완료되었습니다.\n` +
      `- 수집 완료 봉 수: ${completedBars}개\n\n` +
      `[검증 결과]\n${stdout.trim()}`
    );
  } catch (error: any) {
    log("error", "일봉 검증 실패", { error: error.message });
    throw new Error(`일봉 데이터 검증 중 오류 발생: ${error.message}`);
  }
}

const execFileAsync = promisify(execFile);

async function sendKakaoAlert(rootDir: string, title: string, message: string): Promise<void> {
  const pythonPath = path.resolve(rootDir, "../research/.venv/Scripts/python.exe");
  const cliPath = path.resolve(rootDir, "../research");
  
  try {
    await execFileAsync(
      pythonPath,
      ["-m", "orchestrator.cli", "alert", "--title", title, "--message", message, "--channel", "#harvest"],
      { 
        cwd: cliPath,
        env: { ...process.env, PYTHONIOENCODING: "utf-8" }
      }
    );
    log("info", "카카오 알림 전송 성공", { title });
  } catch (error: any) {
    log("error", "카카오 알림 전송 실패", { error: error.message });
  }
}

main().catch(async (error) => {
  const errMsg = error instanceof Error ? error.message : String(error);
  log("error", "KIS 일봉 데이터 수집기 종료", {
    error: errMsg
  });

  // 실패 알림 발송 시도
  const pythonPath = path.resolve(process.cwd(), "../research/.venv/Scripts/python.exe");
  const cliPath = path.resolve(process.cwd(), "../research");
  try {
    await execFileAsync(
      pythonPath,
      ["-m", "orchestrator.cli", "alert", "--title", "일봉 수집 실패", "--message", `KIS 일봉 데이터 수집기 실행 중 오류 발생:\n${errMsg}`, "--channel", "#harvest"],
      { 
        cwd: cliPath,
        env: { ...process.env, PYTHONIOENCODING: "utf-8" }
      }
    );
  } catch (alertError: any) {
    console.error("실패 알림 전송 에러:", alertError.message);
  }

  process.exitCode = 1;
});
