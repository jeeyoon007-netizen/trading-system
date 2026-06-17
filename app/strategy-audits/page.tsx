import { createSupabaseReadClient } from "../../lib/supabase";
import "./audits.css";

export const dynamic = "force-dynamic";

interface StrategyAudit {
  id: string;
  strategy_name: string;
  parameter_mfi_period: number;
  parameter_stop_loss: number;
  profit_factor: number;
  sharpe_ratio: number;
  max_drawdown: number;
  trade_count: number;
  robustness_score: number;
  composite_score: number;
  status: "pass" | "warning" | "fail";
  stability_map_html_path: string | null;
  audit_report_md_path: string | null;
  created_at: string;
}

export default async function StrategyAuditsPage() {
  let audits: StrategyAudit[] = [];
  let errorMsg = "";

  try {
    const supabase = createSupabaseReadClient();
    audits = await supabase.selectAll<StrategyAudit>("dashboard_strategy_audits");
    // 최신순 정렬
    audits.sort((a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime());
  } catch (error) {
    errorMsg = error instanceof Error ? error.message : "알 수 없는 오류 발생";
  }

  const storageUrl = `${process.env.NEXT_PUBLIC_SUPABASE_URL ?? process.env.SUPABASE_URL ?? ""}/storage/v1/object/public/stability-maps`;

  return (
    <div className="audits-container">
      <header className="audits-header">
        <h1>Strategy Audit Engine</h1>
        <p>파라미터 안정성(Stability Map) 및 검증 결과</p>
      </header>

      {errorMsg && <div className="error-banner">{errorMsg}</div>}

      <div className="audits-content">
        <aside className="audits-list">
          <h2>Audit History</h2>
          <ul>
            {audits.length === 0 ? (
              <li>데이터가 없습니다.</li>
            ) : (
              audits.map((audit) => (
                <li key={audit.id} className={`audit-card status-${audit.status}`}>
                  <div className="audit-card-header">
                    <strong>{audit.strategy_name}</strong>
                    <span className="status-badge">{audit.status.toUpperCase()}</span>
                  </div>
                  <div className="audit-card-body">
                    <p>Score: {audit.composite_score.toFixed(1)} / Robust: {audit.robustness_score.toFixed(2)}</p>
                    <p>PF: {audit.profit_factor.toFixed(2)} / MDD: {(audit.max_drawdown * 100).toFixed(1)}%</p>
                    <p>Trades: {audit.trade_count}</p>
                    <p className="timestamp">{new Date(audit.created_at).toLocaleString()}</p>
                  </div>
                  <div className="audit-card-actions">
                    {audit.stability_map_html_path && (
                      <a href={`${storageUrl}/${audit.stability_map_html_path}`} target="heatmap_frame" className="btn">
                        Heatmap 보기
                      </a>
                    )}
                    {audit.audit_report_md_path && (
                      <a href={`${storageUrl}/${audit.audit_report_md_path}`} target="_blank" className="btn btn-secondary" rel="noreferrer">
                        보고서(MD) 다운
                      </a>
                    )}
                  </div>
                </li>
              ))
            )}
          </ul>
        </aside>

        <main className="audits-viewer">
          <iframe 
            name="heatmap_frame" 
            className="heatmap-iframe" 
            title="Stability Heatmap"
            srcDoc="<div style='display:flex;justify-content:center;align-items:center;height:100vh;font-family:sans-serif;color:#666;'>좌측 목록에서 'Heatmap 보기'를 클릭하세요.</div>"
          />
        </main>
      </div>
    </div>
  );
}
