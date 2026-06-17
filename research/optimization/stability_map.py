import argparse
import logging
import os
import sys
from pathlib import Path
from typing import Any

import polars as pl

# Ensure research module is in path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from optimization.robustness import (
    calculate_composite_score,
    calculate_robustness_score,
)
from pipeline import (
    step_1_load_data,
    step_2_compute_indicators,
    step_3_chart_patterns,
    step_4_market_analysis,
)
from schemas import ResearchConfig
from storage import LocalDatasetStore

try:
    import matplotlib.pyplot as plt
    import seaborn as sns
except ImportError:
    plt, sns = None, None

try:
    import plotly.graph_objects as go
except ImportError:
    go = None

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

SCRIPT_DIR = Path(__file__).resolve().parent.parent


def calculate_profit_factor(trades: list[Any]) -> float:
    gross_profit = sum(t.pnl for t in trades if t.pnl > 0)
    gross_loss = abs(sum(t.pnl for t in trades if t.pnl < 0))
    if gross_loss == 0:
        return float(gross_profit) if gross_profit > 0 else 0.0
    return float(gross_profit / gross_loss)


def calculate_cagr(
    initial_capital: float, final_capital: float, years: float
) -> float:
    if years <= 0 or initial_capital <= 0:
        return 0.0
    return float((final_capital / initial_capital) ** (1 / years) - 1.0)


def generate_stability_map(
    config: ResearchConfig,
    mfi_values: list[float],
    atr_values: list[float],
    output_dir: Path,
) -> None:
    logger.info(
        "Starting Stability Map Generation. Grid size: %d x %d = %d",
        len(mfi_values),
        len(atr_values),
        len(mfi_values) * len(atr_values),
    )
    dataset_store = LocalDatasetStore(
        SCRIPT_DIR / config.data_dir, key_prefix="datasets/canonical"
    )

    logger.info("Loading data and computing static features...")
    stock_dfs = step_1_load_data(config, dataset_store)
    stock_dfs = step_2_compute_indicators(stock_dfs, config)
    patterns = step_3_chart_patterns(stock_dfs, config)
    market = step_4_market_analysis(stock_dfs, config)

    # Estimate years for CAGR
    timestamps = [
        ts
        for df in stock_dfs.values()
        for ts in df.get_column("timestamp")
    ]
    if not timestamps:
        years = 1.0
    else:
        min_ts, max_ts = min(timestamps), max(timestamps)
        years = (max_ts - min_ts).days / 365.25
    if years <= 0.0:
        years = 1.0

    results = []

    for mfi in mfi_values:
        for atr in atr_values:
            logger.info("Running backtest for MFI=%.1f, ATR=%.1f", mfi, atr)
            test_config = config.model_copy(deep=True)
            test_config.indicators.mfi_oversold = mfi
            test_config.backtest.stop_loss_atr_multiplier = atr

            try:
                import core.backtest as bt
                
                result = bt.run_portfolio_backtest(
                    stock_dfs, patterns, market, test_config
                )
                
                trades = list(result.trades)
                trade_count = len(trades)
                pf = calculate_profit_factor(trades)
                cagr = calculate_cagr(
                    float(result.initial_capital), float(result.final_capital), years
                )
                
                results.append(
                    {
                        "mfi": mfi,
                        "atr": atr,
                        "profit_factor": pf,
                        "sharpe": float(result.sharpe_ratio),
                        "mdd": float(result.max_drawdown),
                        "trade_count": trade_count,
                        "cagr": cagr,
                    }
                )
            except Exception as e:
                logger.warning("Backtest failed for MFI=%s, ATR=%s: %s", mfi, atr, e)
                results.append(
                    {
                        "mfi": mfi,
                        "atr": atr,
                        "profit_factor": 0.0,
                        "sharpe": 0.0,
                        "mdd": 0.0,
                        "trade_count": 0,
                        "cagr": 0.0,
                    }
                )

    df = pl.DataFrame(results)
    
    # Calculate Robustness Score and Composite Score
    df = calculate_robustness_score(df)
    df = calculate_composite_score(df)
    
    output_dir.mkdir(parents=True, exist_ok=True)
    parquet_path = output_dir / "stability_map.parquet"
    df.write_parquet(parquet_path)
    logger.info("Saved raw stability map to %s", parquet_path)

    # Visualization: Heatmap (PNG)
    if plt and sns:
        # Filter valid trades for visualization (>= 30)
        plot_df = df.clone()
        # Create a 2D matrix for PF
        pivot_pf = (
            plot_df.select(["mfi", "atr", "profit_factor", "trade_count"])
            .with_columns(
                pl.when(pl.col("trade_count") < 30)
                .then(None)
                .otherwise(pl.col("profit_factor"))
                .alias("pf_filtered")
            )
            .pivot(index="atr", on="mfi", values="pf_filtered")
            .sort("atr", descending=True)
        )
        
        y_labels = pivot_pf.get_column("atr").to_list()
        heatmap_data = pivot_pf.drop("atr").to_numpy()
        x_labels = pivot_pf.drop("atr").columns

        plt.figure(figsize=(10, 8))
        ax = sns.heatmap(
            heatmap_data,
            annot=True,
            fmt=".2f",
            cmap="YlOrRd",
            xticklabels=x_labels,
            yticklabels=y_labels,
            cbar_kws={"label": "Profit Factor"},
        )
        # Gray out NaNs
        ax.set_facecolor("lightgray")
        plt.title("Parameter Stability Map (Profit Factor)\nGray cells: Trade Count < 30")
        plt.xlabel("MFI Oversold Threshold")
        plt.ylabel("Stop Loss ATR Multiplier")
        
        png_path = output_dir / "stability_map.png"
        plt.savefig(png_path, dpi=150, bbox_inches="tight")
        plt.close()
        logger.info("Saved PNG heatmap to %s", png_path)

    # Visualization: Heatmap (Interactive HTML)
    if go:
        z_values = []
        hover_text = []
        
        mfi_sorted = sorted(mfi_values)
        atr_sorted = sorted(atr_values)
        
        for a in atr_sorted:
            z_row = []
            text_row = []
            for m in mfi_sorted:
                row = df.filter((pl.col("mfi") == m) & (pl.col("atr") == a))
                if not row.is_empty():
                    tc = row.get_column("trade_count")[0]
                    pf = row.get_column("profit_factor")[0]
                    sr = row.get_column("sharpe")[0]
                    mdd = row.get_column("mdd")[0]
                    cagr = row.get_column("cagr")[0]
                    comp = row.get_column("composite_score")[0]
                    rob = row.get_column("robustness_score")[0]
                    
                    if tc < 30:
                        z_row.append(None)
                    else:
                        z_row.append(pf)
                        
                    text_row.append(
                        f"MFI: {m}<br>ATR: {a}<br>PF: {pf:.2f}<br>Sharpe: {sr:.2f}<br>"
                        f"MDD: {mdd:.2%}<br>Trades: {tc}<br>CAGR: {cagr:.2%}<br>"
                        f"Composite: {comp:.1f}<br>Robustness: {rob:.2f}"
                    )
                else:
                    z_row.append(None)
                    text_row.append("")
            z_values.append(z_row)
            hover_text.append(text_row)
            
        fig = go.Figure(data=go.Heatmap(
            z=z_values,
            x=mfi_sorted,
            y=atr_sorted,
            text=hover_text,
            hoverinfo="text",
            colorscale="YlOrRd"
        ))
        fig.update_layout(
            title="Parameter Stability Map (Interactive)",
            xaxis_title="MFI Oversold Threshold",
            yaxis_title="Stop Loss ATR Multiplier",
            plot_bgcolor="lightgray"
        )
        html_path = output_dir / "stability_map.html"
        fig.write_html(str(html_path))
        logger.info("Saved HTML interactive heatmap to %s", html_path)

    # Generate Audit Report
    from optimization.audit_report import generate_audit_report
    report_path = SCRIPT_DIR / "reports" / "strategy_audit.md"
    generate_audit_report(df, report_path)

    # Publish to Supabase
    try:
        from optimization.supabase_uploader import publish_audit_results
        
        best_row = df.sort("composite_score", descending=True).head(1)
        if not best_row.is_empty():
            rob_score = float(best_row.get_column("robustness_score")[0])
            status = "pass" if rob_score >= 0.8 else ("warning" if rob_score >= 0.6 else "fail")
            
            publish_audit_results(
                strategy_name="StabilityMap_Audit",
                mfi_period=int(best_row.get_column("mfi")[0]),
                stop_loss=float(best_row.get_column("atr")[0]),
                profit_factor=float(best_row.get_column("profit_factor")[0]),
                sharpe_ratio=float(best_row.get_column("sharpe")[0]),
                max_drawdown=float(best_row.get_column("mdd")[0]),
                trade_count=int(best_row.get_column("trade_count")[0]),
                robustness_score=rob_score,
                composite_score=float(best_row.get_column("composite_score")[0]),
                status=status,
                html_path=str(output_dir / "stability_map.html") if go else "",
                md_path=str(report_path)
            )
            logger.info("Successfully published audit results to Supabase.")
    except Exception as e:
        logger.error("Failed to publish audit results to Supabase: %s", e)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Parameter Stability Map")
    parser.add_argument(
        "--config",
        type=str,
        default="profiles/daily_4w.json",
        help="Path to base config file",
    )
    parser.add_argument(
        "--output",
        type=str,
        default="artifacts",
        help="Output directory",
    )
    args = parser.parse_args()

    config_path = SCRIPT_DIR / args.config
    output_dir = SCRIPT_DIR / args.output

    config = ResearchConfig.from_file(config_path)

    # Define the grid
    mfi_values = [20.0, 25.0, 30.0, 35.0, 40.0]
    atr_values = [1.0, 1.5, 2.0, 2.5, 3.0]

    generate_stability_map(config, mfi_values, atr_values, output_dir)


if __name__ == "__main__":
    main()
