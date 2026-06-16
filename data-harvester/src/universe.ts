import fs from "node:fs/promises";
import path from "node:path";

import type { HarvesterConfig } from "./config.js";
import type { KisClient, UniverseStock } from "./kis-client.js";

interface UniverseState {
  schema_version: "1.0.0";
  stable_days: number;
  last_success_date: string | null;
  selected_stocks: string[];
}

export class UniverseSelector {
  private readonly statePath: string;

  constructor(
    private readonly config: HarvesterConfig,
    private readonly client: Pick<KisClient, "fetchVolumeRank">
  ) {
    this.statePath = path.join(config.resolvedStateDir, "universe.json");
  }

  async select(): Promise<string[]> {
    if (!this.config.universe.enabled) {
      return this.config.targetStocks;
    }
    const ranked: UniverseStock[] = [];
    for (const market of this.config.universe.markets) {
      ranked.push(...await this.client.fetchVolumeRank(market));
    }
    const unique = new Map<string, UniverseStock>();
    for (const stock of ranked) {
      const existing = unique.get(stock.stockCode);
      if (!existing || stock.tradeAmount > existing.tradeAmount) {
        unique.set(stock.stockCode, stock);
      }
    }
    const state = await this.readState();
    const size = state.stable_days >= this.config.universe.stableDaysBeforeExpansion
      ? this.config.universe.expandedSize
      : this.config.universe.initialSize;
    const selected = [...unique.values()]
      .sort((left, right) => right.tradeAmount - left.tradeAmount)
      .slice(0, size)
      .map((stock) => stock.stockCode);
    if (selected.length < size) {
      throw new Error(
        `자동 유니버스 종목이 부족합니다: expected=${size}, actual=${selected.length}`
      );
    }
    return selected;
  }

  async recordSuccessfulRun(selectedStocks: string[], date: string): Promise<void> {
    const state = await this.readState();
    const stableDays = state.last_success_date === date
      ? state.stable_days
      : state.stable_days + 1;
    await this.writeState({
      schema_version: "1.0.0",
      stable_days: stableDays,
      last_success_date: date,
      selected_stocks: selectedStocks
    });
  }

  private async readState(): Promise<UniverseState> {
    try {
      const payload = JSON.parse(await fs.readFile(this.statePath, "utf8"));
      if (
        payload?.schema_version === "1.0.0"
        && Number.isSafeInteger(payload.stable_days)
        && Array.isArray(payload.selected_stocks)
      ) {
        return payload as UniverseState;
      }
    } catch {
      // 최초 실행 또는 손상 상태는 안전하게 초기화합니다.
    }
    return {
      schema_version: "1.0.0",
      stable_days: 0,
      last_success_date: null,
      selected_stocks: []
    };
  }

  private async writeState(state: UniverseState): Promise<void> {
    await fs.mkdir(path.dirname(this.statePath), { recursive: true });
    const temporary = `${this.statePath}.tmp`;
    await fs.writeFile(temporary, JSON.stringify(state, null, 2), "utf8");
    await fs.rm(this.statePath, { force: true });
    await fs.rename(temporary, this.statePath);
  }
}
