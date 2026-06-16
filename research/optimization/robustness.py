import polars as pl


def calculate_robustness_score(df: pl.DataFrame) -> pl.DataFrame:
    """
    Calculate Robustness Score for each cell by averaging the 8 surrounding cells.
    Score = (Avg of 8 surrounding PFs) / Peak PF
    """
    if df.is_empty():
        return df

    # Find unique sorted MFI and ATR values
    mfi_vals = sorted(df.get_column("mfi").unique().to_list())
    atr_vals = sorted(df.get_column("atr").unique().to_list())

    def get_pf(m: float, a: float) -> float:
        row = df.filter((pl.col("mfi") == m) & (pl.col("atr") == a))
        if row.is_empty():
            return 0.0
        return row.get_column("profit_factor")[0]

    robustness_scores = []
    
    # Peak PF
    peak_pf = df.get_column("profit_factor").max()
    if peak_pf is None or peak_pf <= 0:
        peak_pf = 1.0  # Avoid division by zero

    for row in df.iter_rows(named=True):
        m = row["mfi"]
        a = row["atr"]
        
        m_idx = mfi_vals.index(m)
        a_idx = atr_vals.index(a)
        
        # Get 8 neighbors
        neighbors = []
        for dm in [-1, 0, 1]:
            for da in [-1, 0, 1]:
                if dm == 0 and da == 0:
                    continue
                nm_idx = m_idx + dm
                na_idx = a_idx + da
                if 0 <= nm_idx < len(mfi_vals) and 0 <= na_idx < len(atr_vals):
                    neighbors.append(get_pf(mfi_vals[nm_idx], atr_vals[na_idx]))
        
        if not neighbors:
            avg_pf = 0.0
        else:
            avg_pf = sum(neighbors) / len(neighbors)
            
        score = avg_pf / peak_pf
        robustness_scores.append(score)

    return df.with_columns(
        pl.Series("robustness_score", robustness_scores, dtype=pl.Float64)
    )


def calculate_composite_score(df: pl.DataFrame) -> pl.DataFrame:
    """
    Calculate Composite Score (0-100)
    40% Profit Factor
    30% Sharpe
    20% Inverse MDD
    10% Trade Count
    """
    if df.is_empty():
        return df

    max_pf = df.get_column("profit_factor").max() or 1.0
    max_sharpe = df.get_column("sharpe").max() or 1.0
    max_tc = df.get_column("trade_count").max() or 1.0

    # Ensure max values are not zero
    max_pf = max(max_pf, 1e-6)
    max_sharpe = max(max_sharpe, 1e-6)
    max_tc = max(max_tc, 1)

    # Inverse MDD: 0 MDD -> 1.0, 100% MDD -> 0.0
    # Or max(0, 1 - (MDD / Threshold)). Let's use 1 - MDD since MDD is ratio (0~1).
    
    # Normalize each to 0-1 range
    # PF mapping: cap at 3.0 to prevent outlier distortion
    pf_norm = (pl.col("profit_factor") / min(max_pf, 3.0)).clip(0.0, 1.0)
    # Sharpe mapping: cap at 3.0
    sharpe_norm = (pl.col("sharpe") / min(max_sharpe, 3.0)).clip(0.0, 1.0)
    # Inverse MDD
    inv_mdd_norm = (1.0 - pl.col("mdd")).clip(0.0, 1.0)
    # Trade Count mapping
    tc_norm = (pl.col("trade_count") / max_tc).clip(0.0, 1.0)

    composite = (
        (pf_norm * 40.0)
        + (sharpe_norm * 30.0)
        + (inv_mdd_norm * 20.0)
        + (tc_norm * 10.0)
    )

    return df.with_columns(composite.alias("composite_score"))
