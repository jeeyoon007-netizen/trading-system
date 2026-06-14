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

test("고정 Dashboard 역할 JWT를 모든 조회에 사용한다", async () => {
  const authorizations: string[] = [];
  const client = new SupabaseReadClient({
    url: "https://example.supabase.co",
    anonKey: "anon",
    dashboardJwt: "dashboard-role-jwt",
    fetchImpl: async (_input, init) => {
      authorizations.push(
        new Headers(init?.headers).get("authorization") ?? "",
      );
      return Response.json([]);
    },
  });

  await Promise.all([
    client.select("dashboard_orders"),
    client.select("dashboard_positions"),
  ]);

  assert.deepEqual(authorizations, [
    "Bearer dashboard-role-jwt",
    "Bearer dashboard-role-jwt",
  ]);
});

test("Dashboard 역할 JWT가 없으면 클라이언트를 생성하지 않는다", () => {
  assert.throws(
    () =>
      new SupabaseReadClient({
        url: "https://example.supabase.co",
        anonKey: "anon",
        dashboardJwt: "",
      }),
    /Supabase 읽기 전용 환경 변수/,
  );
});
