import { EmptyState } from "./states";
import {
  formatNumber,
  formatSeoulDateTime,
  formatWon,
} from "../lib/format";
import type { DashboardData } from "../lib/types";

const statusLabels: Record<string, string> = {
  submitted: "접수",
  partially_filled: "부분 체결",
  filled: "체결",
  cancelled: "취소",
  rejected: "거부",
};

const errorLabels: Record<string, string> = {
  order_rejected: "주문 거부",
  reconciliation_failure: "재조정 실패",
  order_submission_failure: "주문 제출 실패",
  engine_error: "Engine 오류",
};

export function Dashboard({ data }: { data: DashboardData }) {
  const rejectedCount = data.orders.filter(
    (order) => order.status === "rejected",
  ).length;
  const staleCount = data.engines.filter((engine) => engine.stale).length;

  return (
    <main className="shell">
      <header className="topbar">
        <div>
          <p className="eyebrow">StockPulse / Paper Live</p>
          <h1>운영 맥박을 한눈에.</h1>
          <p className="subtitle">
            주문을 만들거나 배포를 변경하지 않는 읽기 전용 화면입니다. 모든
            시각은 Asia/Seoul 기준이며, 민감한 계좌와 원본 payload는 표시하지
            않습니다.
          </p>
        </div>
        <div className="sync-box">
          마지막 조회
          <strong>{formatSeoulDateTime(data.generatedAt)}</strong>
          환경: {data.environment}
        </div>
      </header>

      {data.preview ? (
        <div className="preview-banner" role="status">
          로컬 미리보기 데이터입니다. 실제 Supabase 운영 데이터가 아니며 화면
          검증 목적으로만 표시됩니다.
        </div>
      ) : null}

      <section className="summary-grid" aria-label="운영 요약">
        <SummaryCard
          label="Active deployment"
          value={data.activeDeployment?.run_id ?? "없음"}
          detail={
            data.activeDeployment
              ? `code ${data.activeDeployment.code_version} · schema ${data.activeDeployment.schema_version}`
              : "paper 환경의 active deployment가 없습니다."
          }
        />
        <SummaryCard
          label="Live Engine"
          value={`${data.engines.length - staleCount}/${data.engines.length}`}
          detail={
            staleCount > 0
              ? `정상 heartbeat · stale ${staleCount}개`
              : "stale heartbeat 없음"
          }
          tone={staleCount > 0 ? "negative" : "positive"}
        />
        <SummaryCard
          label="Realized PnL"
          value={formatWon(data.realizedPnl)}
          detail={`종료 포지션 ${data.closedPositions.length}건 기준`}
          tone={pnlTone(data.realizedPnl)}
        />
        <SummaryCard
          label="Unrealized PnL"
          value={formatWon(data.unrealizedPnl)}
          detail={`현재 포지션 ${data.openPositions.length}건 · 거부 주문 ${rejectedCount}건`}
          tone={
            data.unrealizedPnl === null
              ? "neutral"
              : pnlTone(data.unrealizedPnl)
          }
        />
      </section>

      {!data.activeDeployment ? (
        <div className="notice">
          현재 환경에 active deployment가 없습니다. 이 상태에서는 전략 버전과
          Paper Live 실행 상태를 연결해 표시할 수 없습니다.
        </div>
      ) : null}

      <div className="content-grid">
        <div className="stack">
          <Section
            title="주문"
            kicker="Orders"
            meta={`최근 ${data.orders.length}건`}
          >
            {data.orders.length === 0 ? (
              <EmptyState message="표시할 주문이 없습니다." />
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>시간</th>
                      <th>종목</th>
                      <th>방향</th>
                      <th>수량</th>
                      <th>상태</th>
                      <th>체결가</th>
                      <th>사유</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.orders.map((order) => (
                      <tr key={order.id}>
                        <td>{formatSeoulDateTime(order.submitted_at)}</td>
                        <td className="mono">{order.symbol}</td>
                        <td>{order.side === "buy" ? "매수" : "매도"}</td>
                        <td>{formatNumber(order.quantity, 4)}</td>
                        <td>
                          <StatusBadge
                            label={statusLabels[order.status] ?? order.status}
                            tone={
                              order.status === "rejected"
                                ? "error"
                                : order.status === "filled"
                                  ? "ok"
                                  : "info"
                            }
                          />
                        </td>
                        <td>{formatNumber(order.average_fill_price)}</td>
                        <td>{order.rejection_reason ?? "-"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Section>

          <Section
            title="체결"
            kicker="Fills"
            meta={`최근 ${data.fills.length}건`}
          >
            {data.fills.length === 0 ? (
              <EmptyState message="표시할 체결이 없습니다." />
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>체결 시각</th>
                      <th>종목</th>
                      <th>방향</th>
                      <th>수량</th>
                      <th>가격</th>
                      <th>Broker</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.fills.map((fill) => (
                      <tr key={fill.id}>
                        <td>{formatSeoulDateTime(fill.filled_at)}</td>
                        <td className="mono">{fill.symbol}</td>
                        <td>{fill.side === "buy" ? "매수" : "매도"}</td>
                        <td>{formatNumber(fill.quantity, 4)}</td>
                        <td>{formatNumber(fill.price)}</td>
                        <td>{fill.broker}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Section>

          <Section
            title="현재 포지션"
            kicker="Open positions"
            meta={`${data.openPositions.length}건`}
          >
            {data.openPositions.length === 0 ? (
              <EmptyState message="현재 열린 포지션이 없습니다." />
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>종목</th>
                      <th>수량</th>
                      <th>평균가</th>
                      <th>현재가</th>
                      <th>미실현 손익</th>
                      <th>재조정</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.openPositions.map((position) => (
                      <tr key={position.id}>
                        <td className="mono">{position.symbol}</td>
                        <td>{formatNumber(position.quantity, 4)}</td>
                        <td>{formatNumber(position.average_price)}</td>
                        <td>{formatNumber(position.lastPrice)}</td>
                        <td className={pnlTone(position.unrealizedPnl ?? 0)}>
                          {formatWon(position.unrealizedPnl)}
                        </td>
                        <td>{formatSeoulDateTime(position.reconciled_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Section>

          <Section
            title="종료 포지션"
            kicker="Closed positions"
            meta={`${data.closedPositions.length}건`}
          >
            {data.closedPositions.length === 0 ? (
              <EmptyState message="체결 이력에서 확인된 종료 포지션이 없습니다." />
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>종목</th>
                      <th>방향</th>
                      <th>수량</th>
                      <th>진입 평균가</th>
                      <th>종료 평균가</th>
                      <th>실현 손익</th>
                      <th>종료 시각</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.closedPositions.map((position) => (
                      <tr key={position.key}>
                        <td className="mono">{position.symbol}</td>
                        <td>{position.direction === "long" ? "Long" : "Short"}</td>
                        <td>{formatNumber(position.quantity, 4)}</td>
                        <td>{formatNumber(position.averageEntryPrice)}</td>
                        <td>{formatNumber(position.averageExitPrice)}</td>
                        <td className={pnlTone(position.realizedPnl)}>
                          {formatWon(position.realizedPnl)}
                        </td>
                        <td>{formatSeoulDateTime(position.closedAt)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Section>

          <Section
            title="리서치 & 백테스트"
            kicker="Research & Backtest"
            meta={`${data.audits?.length ?? 0}건`}
          >
            {(!data.audits || data.audits.length === 0) ? (
              <EmptyState message="등록된 백테스트 결과가 없습니다." />
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>시간</th>
                      <th>전략/버전</th>
                      <th>파라미터</th>
                      <th>검증 상태</th>
                      <th>리포트</th>
                      <th>히트맵</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.audits.map((audit) => (
                      <tr key={audit.id}>
                        <td>{formatSeoulDateTime(audit.created_at)}</td>
                        <td className="mono">{audit.strategy_id} v{audit.version}</td>
                        <td className="mono" style={{ fontSize: '0.8rem', maxWidth: '200px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={JSON.stringify(audit.parameters)}>
                          {JSON.stringify(audit.parameters)}
                        </td>
                        <td>
                          <StatusBadge
                            label={audit.validation_status}
                            tone={audit.validation_status === "approved" ? "ok" : audit.validation_status === "rejected" ? "error" : "warn"}
                          />
                        </td>
                        <td>
                          {audit.report_url ? (
                            <a href={`/api/r2?key=${encodeURIComponent(audit.report_url)}`} target="_blank" rel="noopener noreferrer">리포트 보기</a>
                          ) : "-"}
                        </td>
                        <td>
                          {audit.heatmap_url ? (
                            <a href={`/api/r2?key=${encodeURIComponent(audit.heatmap_url)}`} target="_blank" rel="noopener noreferrer">히트맵 보기</a>
                          ) : "-"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Section>
        </div>

        <aside className="stack">
          <Section
            title="Engine heartbeat"
            kicker="Health"
            meta={`${data.engines.length}개`}
          >
            {data.engines.length === 0 ? (
              <EmptyState message="수신된 heartbeat가 없습니다." />
            ) : (
              <div className="engine-list">
                {data.engines.map((engine) => (
                  <article className="engine" key={engine.engine_id}>
                    <div className="engine-top">
                      <h3 className="engine-name mono">{engine.engine_id}</h3>
                      <StatusBadge
                        label={engine.stale ? "STALE" : engine.state}
                        tone={
                          engine.stale
                            ? "warn"
                            : engine.state === "ERROR"
                              ? "error"
                              : "ok"
                        }
                      />
                    </div>
                    <div className="engine-detail">
                      <span>종목 {engine.symbol ?? "-"}</span>
                      <span>Broker {engine.broker}</span>
                      <span>{engine.ageSeconds}초 전</span>
                      <span>{formatSeoulDateTime(engine.heartbeat_at)}</span>
                    </div>
                  </article>
                ))}
              </div>
            )}
          </Section>

          <Section
            title="오류와 FSM 전이"
            kicker="Engine events"
            meta={`최근 ${data.events.length}건`}
          >
            {data.events.length === 0 ? (
              <EmptyState message="최근 Engine event가 없습니다." />
            ) : (
              <div className="event-list">
                {data.events.map((event) => {
                  const isError = event.event_type === "error";
                  return (
                    <article className="event" key={event.id}>
                      <div className="event-top">
                        <h3 className="event-title">
                          {isError
                            ? errorLabels[event.error_code ?? ""] ??
                              event.error_code ??
                              "오류"
                            : `${event.from_state} → ${event.to_state}`}
                        </h3>
                        <StatusBadge
                          label={isError ? "ERROR" : "FSM"}
                          tone={isError ? "error" : "info"}
                        />
                      </div>
                      <div className="event-detail">
                        <span className="mono">{event.symbol}</span>
                        <span>{event.engine_id}</span>
                        <span>{formatSeoulDateTime(event.created_at)}</span>
                      </div>
                      {event.message ? (
                        <div className="event-detail">{event.message}</div>
                      ) : null}
                    </article>
                  );
                })}
              </div>
            )}
          </Section>
        </aside>
      </div>
    </main>
  );
}

function SummaryCard({
  label,
  value,
  detail,
  tone = "neutral",
}: {
  label: string;
  value: string;
  detail: string;
  tone?: "positive" | "negative" | "neutral";
}) {
  return (
    <article className="card">
      <p className="card-label">{label}</p>
      <p className={`card-value ${tone}`}>{value}</p>
      <p className="card-detail">{detail}</p>
    </article>
  );
}

function Section({
  title,
  kicker,
  meta,
  children,
}: {
  title: string;
  kicker: string;
  meta: string;
  children: React.ReactNode;
}) {
  return (
    <section className="section">
      <header className="section-header">
        <div>
          <p className="section-kicker">{kicker}</p>
          <h2>{title}</h2>
        </div>
        <span className="section-meta">{meta}</span>
      </header>
      {children}
    </section>
  );
}

function StatusBadge({
  label,
  tone,
}: {
  label: string;
  tone: "ok" | "warn" | "error" | "info";
}) {
  return <span className={`badge ${tone}`}>{label}</span>;
}

function pnlTone(value: number): "positive" | "negative" | "neutral" {
  if (value > 0) {
    return "positive";
  }
  if (value < 0) {
    return "negative";
  }
  return "neutral";
}
