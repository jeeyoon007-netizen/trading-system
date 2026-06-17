const ALLOWED_VIEWS = new Set([
  "dashboard_deployments",
  "dashboard_orders",
  "dashboard_fills",
  "dashboard_positions",
  "dashboard_engine_status",
  "dashboard_engine_events",
  "dashboard_strategy_audits",
]);

interface SupabaseReadClientOptions {
  url: string;
  anonKey: string;
  dashboardJwt: string;
  fetchImpl?: typeof fetch;
}

export class SupabaseReadClient {
  private readonly url: string;
  private readonly anonKey: string;
  private readonly dashboardJwt: string;
  private readonly fetchImpl: typeof fetch;

  constructor(options: SupabaseReadClientOptions) {
    if (!options.url || !options.anonKey || !options.dashboardJwt) {
      throw new Error("Supabase 읽기 전용 환경 변수가 설정되지 않았습니다.");
    }
    this.url = options.url.replace(/\/$/, "");
    this.anonKey = options.anonKey;
    this.dashboardJwt = options.dashboardJwt;
    this.fetchImpl = options.fetchImpl ?? fetch;
  }

  async select<T>(
    view: string,
    query: Record<string, string> = {},
  ): Promise<T[]> {
    if (!ALLOWED_VIEWS.has(view)) {
      throw new Error(`허용되지 않은 Dashboard view입니다: ${view}`);
    }
    const search = new URLSearchParams({ select: "*", ...query });
    const response = await this.fetchImpl(
      `${this.url}/rest/v1/${view}?${search.toString()}`,
      {
        method: "GET",
        headers: {
          apikey: this.anonKey,
          authorization: `Bearer ${this.dashboardJwt}`,
          accept: "application/json",
        },
        cache: "no-store",
      },
    );
    if (!response.ok) {
      const detail = (await response.text()).slice(0, 300);
      throw new Error(
        `Supabase Dashboard 조회 실패: HTTP ${response.status} ${detail}`,
      );
    }
    return (await response.json()) as T[];
  }

  async selectAll<T>(
    view: string,
    query: Record<string, string> = {},
    pageSize = 1000,
  ): Promise<T[]> {
    const rows: T[] = [];
    for (let offset = 0; ; offset += pageSize) {
      const page = await this.select<T>(view, {
        ...query,
        limit: String(pageSize),
        offset: String(offset),
      });
      rows.push(...page);
      if (page.length < pageSize) {
        return rows;
      }
    }
  }
}

export function createSupabaseReadClient(): SupabaseReadClient {
  return new SupabaseReadClient({
    url: process.env.SUPABASE_URL ?? "",
    anonKey: process.env.SUPABASE_ANON_KEY ?? "",
    dashboardJwt: process.env.SUPABASE_DASHBOARD_JWT ?? "",
  });
}
