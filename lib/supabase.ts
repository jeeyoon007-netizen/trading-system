const ALLOWED_VIEWS = new Set([
  "dashboard_deployments",
  "dashboard_orders",
  "dashboard_fills",
  "dashboard_positions",
  "dashboard_engine_status",
  "dashboard_engine_events",
]);

interface SupabaseReadClientOptions {
  url: string;
  anonKey: string;
  dashboardJwt?: string;
  dashboardEmail?: string;
  dashboardPassword?: string;
  fetchImpl?: typeof fetch;
  now?: () => number;
}

interface AuthSession {
  accessToken: string;
  refreshToken: string;
  expiresAt: number;
}

export class SupabaseReadClient {
  private readonly url: string;
  private readonly anonKey: string;
  private readonly dashboardJwt?: string;
  private readonly dashboardEmail?: string;
  private readonly dashboardPassword?: string;
  private readonly fetchImpl: typeof fetch;
  private readonly now: () => number;
  private session?: AuthSession;
  private tokenRequest?: Promise<string>;

  constructor(options: SupabaseReadClientOptions) {
    const hasStaticJwt = Boolean(options.dashboardJwt);
    const hasAuthCredentials = Boolean(
      options.dashboardEmail && options.dashboardPassword,
    );
    if (
      !options.url ||
      !options.anonKey ||
      (!hasStaticJwt && !hasAuthCredentials)
    ) {
      throw new Error("Supabase 읽기 전용 환경 변수가 설정되지 않았습니다.");
    }
    this.url = options.url.replace(/\/$/, "");
    this.anonKey = options.anonKey;
    this.dashboardJwt = hasAuthCredentials ? undefined : options.dashboardJwt;
    this.dashboardEmail = options.dashboardEmail;
    this.dashboardPassword = options.dashboardPassword;
    this.fetchImpl = options.fetchImpl ?? fetch;
    this.now = options.now ?? Date.now;
  }

  async select<T>(
    view: string,
    query: Record<string, string> = {},
  ): Promise<T[]> {
    if (!ALLOWED_VIEWS.has(view)) {
      throw new Error(`허용되지 않은 Dashboard view입니다: ${view}`);
    }
    const accessToken = await this.getAccessToken();
    const search = new URLSearchParams({ select: "*", ...query });
    const response = await this.fetchImpl(
      `${this.url}/rest/v1/${view}?${search.toString()}`,
      {
        method: "GET",
        headers: {
          apikey: this.anonKey,
          authorization: `Bearer ${accessToken}`,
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

  private async getAccessToken(): Promise<string> {
    if (this.dashboardJwt) {
      return this.dashboardJwt;
    }
    if (this.session && this.session.expiresAt > this.now() + 60_000) {
      return this.session.accessToken;
    }
    if (!this.tokenRequest) {
      this.tokenRequest = this.refreshOrSignIn().finally(() => {
        this.tokenRequest = undefined;
      });
    }
    return this.tokenRequest;
  }

  private async refreshOrSignIn(): Promise<string> {
    if (this.session?.refreshToken) {
      try {
        return await this.requestSession("refresh_token", {
          refresh_token: this.session.refreshToken,
        });
      } catch {
        this.session = undefined;
      }
    }
    return this.requestSession("password", {
      email: this.dashboardEmail,
      password: this.dashboardPassword,
    });
  }

  private async requestSession(
    grantType: "password" | "refresh_token",
    body: Record<string, string | undefined>,
  ): Promise<string> {
    const response = await this.fetchImpl(
      `${this.url}/auth/v1/token?grant_type=${grantType}`,
      {
        method: "POST",
        headers: {
          apikey: this.anonKey,
          "content-type": "application/json",
        },
        body: JSON.stringify(body),
        cache: "no-store",
      },
    );
    if (!response.ok) {
      const detail = (await response.text()).slice(0, 300);
      throw new Error(
        `Supabase Dashboard 인증 실패: HTTP ${response.status} ${detail}`,
      );
    }
    const payload = (await response.json()) as {
      access_token?: string;
      refresh_token?: string;
      expires_in?: number;
    };
    if (
      !payload.access_token ||
      !payload.refresh_token ||
      !Number.isFinite(payload.expires_in)
    ) {
      throw new Error("Supabase Dashboard 인증 응답이 올바르지 않습니다.");
    }
    this.session = {
      accessToken: payload.access_token,
      refreshToken: payload.refresh_token,
      expiresAt: this.now() + Number(payload.expires_in) * 1000,
    };
    return this.session.accessToken;
  }
}

export function createSupabaseReadClient(): SupabaseReadClient {
  return new SupabaseReadClient({
    url: process.env.SUPABASE_URL ?? "",
    anonKey: process.env.SUPABASE_ANON_KEY ?? "",
    dashboardJwt: process.env.SUPABASE_DASHBOARD_JWT ?? "",
    dashboardEmail: process.env.SUPABASE_DASHBOARD_EMAIL ?? "",
    dashboardPassword: process.env.SUPABASE_DASHBOARD_PASSWORD ?? "",
  });
}
