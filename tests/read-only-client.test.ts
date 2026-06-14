import assert from "node:assert/strict";
import test from "node:test";

import { SupabaseReadClient } from "../lib/supabase";

test("Dashboard client는 허용된 view에 GET 요청만 보낸다", async () => {
  const methods: string[] = [];
  const client = new SupabaseReadClient({
    url: "https://example.supabase.co",
    anonKey: "anon",
    dashboardJwt: "dashboard",
    fetchImpl: async (_input, init) => {
      methods.push(init?.method ?? "GET");
      return new Response("[]", {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    },
  });

  await client.select("dashboard_orders");
  assert.deepEqual(methods, ["GET"]);
  await assert.rejects(
    () => client.select("orders"),
    /허용되지 않은 Dashboard view/,
  );
  assert.equal("insert" in client, false);
  assert.equal("update" in client, false);
  assert.equal("delete" in client, false);
});

test("전체 체결 조회도 페이지마다 GET만 사용한다", async () => {
  const methods: string[] = [];
  let requestCount = 0;
  const client = new SupabaseReadClient({
    url: "https://example.supabase.co",
    anonKey: "anon",
    dashboardJwt: "dashboard",
    fetchImpl: async (_input, init) => {
      methods.push(init?.method ?? "GET");
      requestCount += 1;
      return Response.json(requestCount === 1 ? [{ id: 1 }, { id: 2 }] : []);
    },
  });

  const rows = await client.selectAll<{ id: number }>(
    "dashboard_fills",
    {},
    2,
  );
  assert.deepEqual(rows, [{ id: 1 }, { id: 2 }]);
  assert.deepEqual(methods, ["GET", "GET"]);
});

test("Auth 사용자로 한 번 로그인한 뒤 access token을 재사용한다", async () => {
  const requests: Array<{ method: string; url: string; authorization?: string }> =
    [];
  const client = new SupabaseReadClient({
    url: "https://example.supabase.co",
    anonKey: "anon",
    dashboardEmail: "dashboard@example.com",
    dashboardPassword: "secret",
    fetchImpl: async (input, init) => {
      const url = String(input);
      requests.push({
        method: init?.method ?? "GET",
        url,
        authorization: new Headers(init?.headers).get("authorization") ?? undefined,
      });
      if (url.includes("/auth/v1/token")) {
        return Response.json({
          access_token: "access-1",
          refresh_token: "refresh-1",
          expires_in: 3600,
        });
      }
      return Response.json([]);
    },
  });

  await Promise.all([
    client.select("dashboard_orders"),
    client.select("dashboard_positions"),
  ]);

  assert.equal(
    requests.filter((request) => request.url.includes("/auth/v1/token")).length,
    1,
  );
  assert.deepEqual(
    requests
      .filter((request) => request.method === "GET")
      .map((request) => request.authorization),
    ["Bearer access-1", "Bearer access-1"],
  );
});

test("만료된 access token은 refresh token으로 자동 갱신한다", async () => {
  let now = 1_000_000;
  const grantTypes: string[] = [];
  const client = new SupabaseReadClient({
    url: "https://example.supabase.co",
    anonKey: "anon",
    dashboardEmail: "dashboard@example.com",
    dashboardPassword: "secret",
    now: () => now,
    fetchImpl: async (input) => {
      const url = String(input);
      if (url.includes("/auth/v1/token")) {
        const grantType = new URL(url).searchParams.get("grant_type") ?? "";
        grantTypes.push(grantType);
        return Response.json({
          access_token:
            grantType === "password" ? "access-1" : "access-refreshed",
          refresh_token: "refresh-2",
          expires_in: 120,
        });
      }
      return Response.json([]);
    },
  });

  await client.select("dashboard_orders");
  now += 61_000;
  await client.select("dashboard_orders");

  assert.deepEqual(grantTypes, ["password", "refresh_token"]);
});

test("Auth 자격증명이 있으면 기존 수동 JWT보다 우선한다", async () => {
  const authorizations: string[] = [];
  const client = new SupabaseReadClient({
    url: "https://example.supabase.co",
    anonKey: "anon",
    dashboardJwt: "legacy-dashboard-jwt",
    dashboardEmail: "dashboard@example.com",
    dashboardPassword: "secret",
    fetchImpl: async (input, init) => {
      if (String(input).includes("/auth/v1/token")) {
        return Response.json({
          access_token: "auth-access-token",
          refresh_token: "auth-refresh-token",
          expires_in: 3600,
        });
      }
      authorizations.push(
        new Headers(init?.headers).get("authorization") ?? "",
      );
      return Response.json([]);
    },
  });

  await client.select("dashboard_orders");

  assert.deepEqual(authorizations, ["Bearer auth-access-token"]);
});
