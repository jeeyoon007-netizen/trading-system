import { createHash } from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";

import {
  HeadObjectCommand,
  PutObjectCommand,
  S3Client
} from "@aws-sdk/client-s3";

import type {
  HarvesterConfig,
  R2Credentials
} from "./config.js";
import type { DatasetSink } from "./dataset-sink.js";
import type {
  OhlcvBar,
  QuarantineReport,
  RunManifest,
  StockCollectionResult
} from "./types.js";

interface R2ObjectClient {
  send(command: unknown): Promise<unknown>;
}

export class R2MirroredDatasetStore implements DatasetSink {
  private readonly client: R2ObjectClient;

  constructor(
    private readonly local: DatasetSink,
    private readonly config: HarvesterConfig,
    private readonly credentials: R2Credentials,
    client?: R2ObjectClient
  ) {
    this.client = client ?? new S3Client({
      region: "auto",
      endpoint: `https://${credentials.accountId}.r2.cloudflarestorage.com`,
      credentials: {
        accessKeyId: credentials.accessKeyId,
        secretAccessKey: credentials.secretAccessKey
      }
    });
  }

  readBars(stockCode: string): Promise<OhlcvBar[]> {
    return this.local.readBars(stockCode);
  }

  async mergeBars(
    stockCode: string,
    incoming: OhlcvBar[]
  ): Promise<OhlcvBar[]> {
    const bars = await this.local.mergeBars(stockCode, incoming);
    await this.uploadFile(
      this.local.canonicalKey(stockCode),
      path.join(
        this.config.resolvedCanonicalDir,
        stockCode,
        `${this.config.timeframeMinutes}m.parquet`
      ),
      "application/vnd.apache.parquet"
    );
    return bars;
  }

  readRawBars(stockCode: string, date: string): Promise<OhlcvBar[]> {
    return this.local.readRawBars(stockCode, date);
  }

  async mergeRawBars(
    stockCode: string,
    date: string,
    incoming: OhlcvBar[],
    current?: OhlcvBar[]
  ): Promise<OhlcvBar[]> {
    const bars = await this.local.mergeRawBars(
      stockCode,
      date,
      incoming,
      current
    );
    await this.uploadFile(
      this.local.rawKey(stockCode, date),
      path.join(
        this.config.resolvedRawDir,
        stockCode,
        "1m",
        `${date}.parquet`
      ),
      "application/vnd.apache.parquet"
    );
    return bars;
  }

  hashBars(stockCode: string): Promise<string> {
    return this.local.hashBars(stockCode);
  }

  hashRawBars(stockCode: string, date: string): Promise<string> {
    return this.local.hashRawBars(stockCode, date);
  }

  canonicalKey(stockCode: string): string {
    return this.local.canonicalKey(stockCode);
  }

  rawKey(stockCode: string, date: string): string {
    return this.local.rawKey(stockCode, date);
  }

  async writeRunManifest(manifest: RunManifest): Promise<void> {
    await this.local.writeRunManifest(manifest);
    await this.uploadFile(
      `artifacts/harvest/manifests/${manifest.run_id}.json`,
      path.join(this.config.resolvedManifestDir, `${manifest.run_id}.json`),
      "application/json"
    );
  }

  async writeQuarantine(report: QuarantineReport): Promise<void> {
    await this.local.writeQuarantine(report);
    await this.uploadFile(
      `artifacts/harvest/quarantine/${report.run_id}/${report.stock_code}/reason.json`,
      path.join(
        this.config.resolvedQuarantineDir,
        report.run_id,
        report.stock_code,
        "reason.json"
      ),
      "application/json"
    );
  }

  async updateManifest(results: StockCollectionResult[]): Promise<void> {
    await this.local.updateManifest(results);
    await this.uploadFile(
      "datasets/canonical/_manifest.json",
      path.join(this.config.resolvedCanonicalDir, "_manifest.json"),
      "application/json"
    );
  }

  private async uploadFile(
    logicalKey: string,
    filePath: string,
    contentType: string
  ): Promise<void> {
    const bytes = await fs.readFile(filePath);
    const sha256 = createHash("sha256").update(bytes).digest("hex");
    const key = this.objectKey(logicalKey);
    await this.client.send(new PutObjectCommand({
      Bucket: this.credentials.bucket,
      Key: key,
      Body: bytes,
      ContentType: contentType,
      Metadata: { sha256 }
    }));
    const head = await this.client.send(new HeadObjectCommand({
      Bucket: this.credentials.bucket,
      Key: key
    })) as { Metadata?: Record<string, string> };
    if (head.Metadata?.sha256 !== sha256) {
      throw new Error(`R2 SHA-256 검증 실패: ${key}`);
    }
  }

  private objectKey(logicalKey: string): string {
    const normalized = logicalKey.replaceAll("\\", "/").replace(/^\/+/, "");
    if (
      !normalized
      || normalized.split("/").some((segment) => segment === "..")
    ) {
      throw new Error("유효하지 않은 R2 logical key입니다.");
    }
    const prefix = this.credentials.prefix.replaceAll("\\", "/")
      .replace(/^\/+|\/+$/g, "");
    return prefix ? `${prefix}/${normalized}` : normalized;
  }
}
