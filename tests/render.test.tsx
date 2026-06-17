import assert from "node:assert/strict";
import test from "node:test";
import { renderToStaticMarkup } from "react-dom/server";

import { Dashboard } from "../components/dashboard";
import {
  DataErrorState,
  LoadingState,
} from "../components/states";
import { createPreviewData } from "../lib/preview-data";
import { buildDashboardData } from "../lib/dashboard-model";

test("주요 Dashboard 화면을 렌더링한다", () => {
  const html = renderToStaticMarkup(
    <Dashboard data={createPreviewData(new Date("2026-06-11T03:00:00Z"))} />,
  );
  assert.match(html, /Active deployment/);
  assert.match(html, /Engine heartbeat/);
  assert.match(html, /badge error">거부/);
  assert.match(html, /재조정 실패/);
  assert.match(html, /현재 포지션/);
  assert.match(html, /종료 포지션/);
  assert.match(html, /운영 데이터가 아니며/);
});

test("loading과 error 상태를 렌더링한다", () => {
  assert.match(renderToStaticMarkup(<LoadingState />), /불러오는 중/);
  assert.match(
    renderToStaticMarkup(<DataErrorState message="권한 오류" />),
    /권한 오류/,
  );
});

test("빈 데이터의 주요 empty 상태를 렌더링한다", () => {
  const data = buildDashboardData({
    environment: "paper",
    preview: false,
    now: new Date("2026-06-11T03:00:00Z"),
    staleSeconds: 120,
    deployments: [],
    engines: [],
    orders: [],
    fills: [],
    positions: [],
    events: [],
    audits: [],
  });
  const html = renderToStaticMarkup(<Dashboard data={data} />);
  assert.match(html, /표시할 주문이 없습니다/);
  assert.match(html, /수신된 heartbeat가 없습니다/);
  assert.match(html, /active deployment가 없습니다/);
});
