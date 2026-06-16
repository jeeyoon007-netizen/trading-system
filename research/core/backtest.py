"""Portfolio-ledger backtesting and walk-forward optimization."""

from __future__ import annotations

import calendar
import copy
from datetime import timedelta
import logging
import math
from datetime import datetime
from typing import Any

import polars as pl

from schemas import (
    BacktestConfig,
    ChartPatternResult,
    Direction,
    EquityPoint,
    MarketAnalysisResult,
    OrderEvent,
    OrderStatus,
    PortfolioBacktestResult,
    ResearchConfig,
    SignalEntry,
    TradeRecord,
    WFOSummary,
    WFOWindowResult,
)
from core.signals import evaluate_entry_conditions, evaluate_exit_conditions

logger = logging.getLogger(__name__)


def run_portfolio_backtest(
    stock_dfs: dict[str, pl.DataFrame],
    patterns_by_stock: dict[str, dict[int, list[ChartPatternResult]]],
    market_by_bar: dict[int, MarketAnalysisResult],
    config: ResearchConfig,
) -> PortfolioBacktestResult:
    """Run a timestamp-aligned portfolio simulation with an explicit ledger."""
    initial_capital = config.backtest.initial_capital
    if not stock_dfs:
        return _empty_result(initial_capital)

    timelines = {
        code: {
            timestamp: idx
            for idx, timestamp in enumerate(df.get_column("timestamp"))
        }
        for code, df in stock_dfs.items()
    }
    timestamps = sorted(
        {timestamp for mapping in timelines.values() for timestamp in mapping}
    )
    if not timestamps:
        return _empty_result(initial_capital)

    cash = initial_capital
    positions: dict[str, dict[str, Any]] = {}
    pending_orders: list[dict[str, Any]] = []
    trades: list[TradeRecord] = []
    equity_curve: list[EquityPoint] = []
    order_events: list[OrderEvent] = []
    bt = config.backtest

    for global_idx, timestamp in enumerate(timestamps):
        market = market_by_bar.get(global_idx, MarketAnalysisResult())
        still_pending: list[dict[str, Any]] = []

        for pending in pending_orders:
            order: SignalEntry = pending["signal"]
            age = global_idx - pending["submitted_index"]
            local_idx = timelines.get(order.stock_code, {}).get(timestamp)
            if age > bt.order_timeout_bars:
                order_events.append(
                    OrderEvent(
                        stock_code=order.stock_code,
                        status=OrderStatus.CANCELLED,
                        timestamp=timestamp,
                        direction=order.direction,
                        reason="order_timeout",
                    )
                )
                continue
            if age < 1 or local_idx is None:
                still_pending.append(pending)
                continue
            if order.stock_code in positions:
                order_events.append(
                    OrderEvent(
                        stock_code=order.stock_code,
                        status=OrderStatus.CANCELLED,
                        timestamp=timestamp,
                        direction=order.direction,
                        reason="position_already_open",
                    )
                )
                continue

            bar = stock_dfs[order.stock_code].row(local_idx, named=True)
            position, cash_used = _fill_order(
                order,
                bar,
                local_idx,
                cash,
                bt,
            )
            if position is None:
                order_events.append(
                    OrderEvent(
                        stock_code=order.stock_code,
                        status=OrderStatus.CANCELLED,
                        timestamp=timestamp,
                        direction=order.direction,
                        reason="insufficient_cash_or_quantity",
                    )
                )
                continue

            cash -= cash_used
            positions[order.stock_code] = position
            order_events.append(
                OrderEvent(
                    stock_code=order.stock_code,
                    status=OrderStatus.FILLED,
                    timestamp=timestamp,
                    direction=order.direction,
                )
            )
        pending_orders = still_pending

        for code in list(positions):
            local_idx = timelines[code].get(timestamp)
            if local_idx is None:
                continue
            bar = stock_dfs[code].row(local_idx, named=True)
            bar["bar_idx"] = local_idx
            position = positions[code]
            _update_mae(bar, position)
            exit_reason = evaluate_exit_conditions(bar, position, config)
            if exit_reason:
                trade, cash_returned = _close_position(
                    bar,
                    local_idx,
                    position,
                    exit_reason,
                    bt,
                )
                cash += cash_returned
                trades.append(trade)
                del positions[code]

        signals: list[SignalEntry] = []
        pending_codes = {
            item["signal"].stock_code for item in pending_orders
        }
        for code, df in stock_dfs.items():
            if code in positions or code in pending_codes:
                continue
            local_idx = timelines[code].get(timestamp)
            if local_idx is None:
                continue
            bar = df.row(local_idx, named=True)
            bar["bar_idx"] = local_idx
            patterns = patterns_by_stock.get(code, {}).get(local_idx, [])
            signal = evaluate_entry_conditions(
                bar,
                local_idx,
                code,
                patterns,
                market,
                config,
            )
            if signal:
                signals.append(signal)

        signals.sort(key=lambda item: item.signal_strength, reverse=True)
        for signal in signals:
            pending_orders.append(
                {"signal": signal, "submitted_index": global_idx}
            )
            order_events.append(
                OrderEvent(
                    stock_code=signal.stock_code,
                    status=OrderStatus.SUBMITTED,
                    timestamp=timestamp,
                    direction=signal.direction,
                )
            )

        equity_curve.append(
            EquityPoint(
                timestamp=timestamp,
                cash=cash,
                equity=_mark_to_market(
                    timestamp,
                    cash,
                    positions,
                    stock_dfs,
                    timelines,
                    bt,
                ),
            )
        )

    for pending in pending_orders:
        order = pending["signal"]
        order_events.append(
            OrderEvent(
                stock_code=order.stock_code,
                status=OrderStatus.CANCELLED,
                timestamp=timestamps[-1],
                direction=order.direction,
                reason="end_of_data",
            )
        )

    for code in list(positions):
        local_idx = len(stock_dfs[code]) - 1
        bar = stock_dfs[code].row(local_idx, named=True)
        trade, cash_returned = _close_position(
            bar,
            local_idx,
            positions[code],
            "end_of_data",
            bt,
        )
        cash += cash_returned
        trades.append(trade)
        del positions[code]

    if equity_curve:
        equity_curve[-1] = EquityPoint(
            timestamp=timestamps[-1],
            cash=cash,
            equity=cash,
        )

    total_pnl = sum(trade.pnl for trade in trades)
    if not math.isclose(
        cash - initial_capital,
        total_pnl,
        rel_tol=1e-9,
        abs_tol=0.01,
    ):
        raise RuntimeError(
            "portfolio ledger mismatch: "
            f"capital_change={cash - initial_capital:.6f}, "
            f"trade_pnl={total_pnl:.6f}"
        )

    sharpe, max_drawdown = _equity_metrics(
        equity_curve,
        bt.annualization_periods,
    )
    return PortfolioBacktestResult(
        trades=trades,
        equity_curve=equity_curve,
        order_events=order_events,
        initial_capital=initial_capital,
        final_capital=cash,
        sharpe_ratio=sharpe,
        max_drawdown=max_drawdown,
    )


def _fill_order(
    order: SignalEntry,
    bar: dict[str, Any],
    local_idx: int,
    cash: float,
    config: BacktestConfig,
) -> tuple[dict[str, Any] | None, float]:
    if order.direction == Direction.BEARISH and not config.allow_short_selling:
        return None, 0.0

    slippage = config.slippage_bps / 10_000.0
    fill_price = float(bar["open"])
    fill_price *= (
        1 + slippage
        if order.direction == Direction.BULLISH
        else 1 - slippage
    )
    allocation = cash * order.position_size_ratio
    if order.direction == Direction.BULLISH:
        unit_cash = fill_price * (1 + config.commission_rate)
    else:
        unit_cash = fill_price

    quantity = allocation / unit_cash
    if not config.allow_fractional_shares:
        quantity = math.floor(quantity)
    if quantity <= 0:
        return None, 0.0

    notional = quantity * fill_price
    entry_fee = notional * config.commission_rate
    entry_tax = (
        notional * config.sell_tax_rate
        if order.direction == Direction.BEARISH
        else 0.0
    )
    cash_used = (
        notional + entry_fee
        if order.direction == Direction.BULLISH
        else notional
    )
    if cash_used > cash + 1e-9:
        return None, 0.0

    atr = float(bar.get("atr") or 0.0)
    if atr <= 0:
        return None, 0.0
    if order.direction == Direction.BULLISH:
        stop_loss = (
            fill_price - atr * config.stop_loss_atr_multiplier
        )
        take_profit = (
            fill_price + atr * config.take_profit_atr_multiplier
        )
    else:
        stop_loss = (
            fill_price + atr * config.stop_loss_atr_multiplier
        )
        take_profit = (
            fill_price - atr * config.take_profit_atr_multiplier
        )

    return {
        "stock_code": order.stock_code,
        "direction": order.direction,
        "entry_price": fill_price,
        "quantity": quantity,
        "entry_time": bar["timestamp"],
        "entry_bar_idx": local_idx,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "pattern_name": order.pattern_name,
        "wyckoff_phase": order.wyckoff_phase,
        "market_risk_score": order.market_risk_score,
        "signal_strength": order.signal_strength,
        "atr_at_entry": atr,
        "max_adverse_excursion": 0.0,
        "entry_fee": entry_fee,
        "entry_tax": entry_tax,
        "collateral": notional,
    }, cash_used


def _close_position(
    bar: dict[str, Any],
    bar_idx: int,
    position: dict[str, Any],
    exit_reason: str,
    config: BacktestConfig,
) -> tuple[TradeRecord, float]:
    direction = position["direction"]
    entry_price = position["entry_price"]
    quantity = position["quantity"]

    if exit_reason == "stop_loss_atr":
        exit_price = position["stop_loss"]
    elif exit_reason == "take_profit":
        exit_price = position["take_profit"]
    else:
        exit_price = float(bar["close"])

    slippage = config.slippage_bps / 10_000.0
    exit_price *= (
        1 - slippage
        if direction == Direction.BULLISH
        else 1 + slippage
    )
    exit_notional = quantity * exit_price
    exit_fee = exit_notional * config.commission_rate

    if direction == Direction.BULLISH:
        tax = exit_notional * config.sell_tax_rate
        cash_returned = exit_notional - exit_fee - tax
        basis = (
            quantity * entry_price
            + position["entry_fee"]
            + position["entry_tax"]
        )
        pnl = cash_returned - basis
    else:
        tax = position["entry_tax"]
        entry_proceeds = quantity * entry_price
        cover_cost = exit_notional + exit_fee
        pnl = (
            entry_proceeds
            - position["entry_fee"]
            - tax
            - cover_cost
        )
        cash_returned = position["collateral"] + pnl
        basis = position["collateral"]

    trade = TradeRecord(
        stock_code=position["stock_code"],
        direction=direction,
        entry_price=entry_price,
        exit_price=exit_price,
        entry_time=position["entry_time"],
        exit_time=bar["timestamp"],
        pnl=pnl,
        pnl_pct=pnl / basis if basis else 0.0,
        holding_bars=max(1, bar_idx - position["entry_bar_idx"]),
        max_adverse_excursion=position["max_adverse_excursion"],
        exit_reason=exit_reason,
        pattern_name=position["pattern_name"],
        wyckoff_phase=position["wyckoff_phase"],
        market_risk_score=position["market_risk_score"],
        atr_at_entry=position["atr_at_entry"],
        signal_strength=position["signal_strength"],
        quantity=quantity,
        entry_fee=position["entry_fee"],
        exit_fee=exit_fee,
        tax=tax,
    )
    return trade, cash_returned


def _update_mae(bar: dict[str, Any], position: dict[str, Any]) -> None:
    if position["direction"] == Direction.BULLISH:
        adverse = position["entry_price"] - bar["low"]
    else:
        adverse = bar["high"] - position["entry_price"]
    position["max_adverse_excursion"] = max(
        position["max_adverse_excursion"],
        adverse,
    )


def _mark_to_market(
    timestamp: datetime,
    cash: float,
    positions: dict[str, dict[str, Any]],
    stock_dfs: dict[str, pl.DataFrame],
    timelines: dict[str, dict[datetime, int]],
    config: BacktestConfig,
) -> float:
    equity = cash
    for code, position in positions.items():
        local_idx = timelines[code].get(timestamp)
        if local_idx is None:
            close = position["entry_price"]
        else:
            close = float(stock_dfs[code].item(local_idx, "close"))
        quantity = position["quantity"]
        if position["direction"] == Direction.BULLISH:
            liquidation = quantity * close
            liquidation *= (
                1 - config.commission_rate - config.sell_tax_rate
            )
            equity += liquidation
        else:
            entry_proceeds = quantity * position["entry_price"]
            cover_cost = quantity * close * (1 + config.commission_rate)
            unrealized_pnl = (
                entry_proceeds
                - position["entry_fee"]
                - position["entry_tax"]
                - cover_cost
            )
            equity += position["collateral"] + unrealized_pnl
    return equity


def _equity_metrics(
    equity_curve: list[EquityPoint],
    annualization_periods: int,
) -> tuple[float, float]:
    equities = [point.equity for point in equity_curve]
    if not equities:
        return 0.0, 0.0

    peak = equities[0]
    max_drawdown = 0.0
    returns: list[float] = []
    for previous, current in zip(equities, equities[1:]):
        if previous > 0:
            returns.append(current / previous - 1)
        peak = max(peak, current)
        if peak > 0:
            max_drawdown = max(max_drawdown, (peak - current) / peak)

    if len(returns) < 2:
        return 0.0, max_drawdown
    mean_return = sum(returns) / len(returns)
    variance = sum(
        (value - mean_return) ** 2 for value in returns
    ) / (len(returns) - 1)
    std_return = math.sqrt(variance)
    sharpe = (
        mean_return / std_return * math.sqrt(annualization_periods)
        if std_return > 0
        else 0.0
    )
    return sharpe, max_drawdown


def walk_forward_optimization(
    stock_dfs: dict[str, pl.DataFrame],
    patterns_by_stock: dict[str, dict[int, list[ChartPatternResult]]],
    market_by_bar: dict[int, MarketAnalysisResult],
    config: ResearchConfig,
) -> WFOSummary:
    """Select parameters on IS data and apply only that selection to OOS."""
    if not stock_dfs:
        return _summarize_wfo([], config)

    first_df = next(iter(stock_dfs.values()))
    timestamps = first_df.get_column("timestamp").to_list()
    if len(timestamps) < 2:
        return _summarize_wfo([], config)

    windows: list[WFOWindowResult] = []
    current_start = timestamps[0]
    data_end = timestamps[-1]
    window_index = 0

    while True:
        raw_is_end = _advance_wfo(
            current_start,
            config,
            in_sample=True,
        )
        raw_oos_end = _advance_wfo(
            raw_is_end,
            config,
            in_sample=False,
        )
        if raw_oos_end > data_end:
            break

        is_start_idx = _find_bar_index(first_df, current_start)
        boundary_idx = _find_bar_index(first_df, raw_is_end)
        oos_end_idx = _find_bar_index(first_df, raw_oos_end)
        is_end_idx = max(
            is_start_idx,
            boundary_idx - config.wfo.purge_bars,
        )
        oos_start_idx = min(
            oos_end_idx,
            boundary_idx + config.wfo.embargo_bars,
        )

        is_dfs, is_patterns, is_market = _slice_inputs(
            stock_dfs,
            patterns_by_stock,
            market_by_bar,
            is_start_idx,
            is_end_idx,
        )

        candidate_results: list[
            tuple[dict[str, float], PortfolioBacktestResult]
        ] = []
        for params in config.wfo.parameter_grid:
            candidate_config = copy.deepcopy(config)
            _apply_wfo_params(candidate_config, params)
            result = run_portfolio_backtest(
                is_dfs,
                is_patterns,
                is_market,
                candidate_config,
            )
            candidate_results.append((params, result))

        best_params, best_is_result = max(
            candidate_results,
            key=lambda item: (
                item[1].sharpe_ratio,
                item[1].final_capital,
            ),
        )
        is_sufficient = (
            len(best_is_result.trades)
            >= config.wfo.min_trades_per_window
        )

        oos_dfs, oos_patterns, oos_market = _slice_inputs(
            stock_dfs,
            patterns_by_stock,
            market_by_bar,
            oos_start_idx,
            oos_end_idx,
        )
        selected_config = copy.deepcopy(config)
        _apply_wfo_params(selected_config, best_params)
        oos_result = run_portfolio_backtest(
            oos_dfs,
            oos_patterns,
            oos_market,
            selected_config,
        )
        oos_sufficient = (
            len(oos_result.trades)
            >= config.wfo.min_trades_per_window
        )
        status = (
            "valid"
            if is_sufficient and oos_sufficient
            else "insufficient_data"
        )
        windows.append(
            _compute_window_metrics(
                window_index,
                timestamps[is_start_idx],
                timestamps[max(is_start_idx, is_end_idx - 1)],
                timestamps[min(oos_start_idx, len(timestamps) - 1)],
                timestamps[max(oos_start_idx, oos_end_idx - 1)],
                oos_result,
                best_params,
                best_is_result.sharpe_ratio,
                status,
            )
        )

        current_start = _advance_wfo(
            current_start,
            config,
            in_sample=False,
        )
        window_index += 1

    return _summarize_wfo(windows, config)


def _slice_inputs(
    stock_dfs: dict[str, pl.DataFrame],
    patterns_by_stock: dict[str, dict[int, list[ChartPatternResult]]],
    market_by_bar: dict[int, MarketAnalysisResult],
    start_idx: int,
    end_idx: int,
) -> tuple[
    dict[str, pl.DataFrame],
    dict[str, dict[int, list[ChartPatternResult]]],
    dict[int, MarketAnalysisResult],
]:
    length = max(0, end_idx - start_idx)
    dfs = {
        code: df.slice(start_idx, length)
        for code, df in stock_dfs.items()
    }
    patterns = {
        code: {
            idx - start_idx: values
            for idx, values in stock_patterns.items()
            if start_idx <= idx < end_idx
        }
        for code, stock_patterns in patterns_by_stock.items()
    }
    market = {
        idx - start_idx: value
        for idx, value in market_by_bar.items()
        if start_idx <= idx < end_idx
    }
    return dfs, patterns, market


def _apply_wfo_params(
    config: ResearchConfig,
    params: dict[str, float],
) -> None:
    config.backtest.stop_loss_atr_multiplier = params[
        "stop_loss_atr_multiplier"
    ]
    config.backtest.take_profit_atr_multiplier = params[
        "take_profit_atr_multiplier"
    ]


def _compute_window_metrics(
    window_index: int,
    is_start: datetime,
    is_end: datetime,
    oos_start: datetime,
    oos_end: datetime,
    result: PortfolioBacktestResult,
    selected_parameters: dict[str, float],
    in_sample_score: float,
    status: str,
) -> WFOWindowResult:
    trades = result.trades
    wins = [trade for trade in trades if trade.pnl > 0]
    losses = [trade for trade in trades if trade.pnl <= 0]
    gross_profit = sum(trade.pnl for trade in wins)
    gross_loss = abs(sum(trade.pnl for trade in losses))
    profit_factor = (
        gross_profit / gross_loss
        if gross_loss > 0
        else (999.99 if gross_profit > 0 else 0.0)
    )
    return WFOWindowResult(
        window_index=window_index,
        in_sample_start=is_start,
        in_sample_end=is_end,
        out_of_sample_start=oos_start,
        out_of_sample_end=oos_end,
        total_trades=len(trades),
        winning_trades=len(wins),
        win_rate=len(wins) / len(trades) if trades else 0.0,
        total_pnl=sum(trade.pnl for trade in trades),
        total_pnl_pct=(
            result.final_capital / result.initial_capital - 1
            if result.initial_capital
            else 0.0
        ),
        sharpe_ratio=result.sharpe_ratio,
        max_drawdown=result.max_drawdown,
        profit_factor=profit_factor,
        avg_win=(
            sum(trade.pnl_pct for trade in wins) / len(wins)
            if wins
            else 0.0
        ),
        avg_loss=(
            sum(trade.pnl_pct for trade in losses) / len(losses)
            if losses
            else 0.0
        ),
        selected_parameters=selected_parameters,
        in_sample_score=in_sample_score,
        out_of_sample_score=result.sharpe_ratio,
        status=status,
    )


def _summarize_wfo(
    windows: list[WFOWindowResult],
    config: ResearchConfig,
) -> WFOSummary:
    valid = [window for window in windows if window.status == "valid"]
    sharpes = [window.sharpe_ratio for window in valid]
    avg_sharpe = sum(sharpes) / len(sharpes) if sharpes else 0.0
    if len(sharpes) > 1:
        std_sharpe = math.sqrt(
            sum((value - avg_sharpe) ** 2 for value in sharpes)
            / (len(sharpes) - 1)
        )
    else:
        std_sharpe = 0.0
    is_overfit = (
        not valid
        or len(valid) < config.wfo.min_oos_windows
        or avg_sharpe <= 0
        or std_sharpe > abs(avg_sharpe)
    )
    research_gate_passed = (
        len(valid) >= config.wfo.min_oos_windows
        and not is_overfit
    )
    return WFOSummary(
        windows=windows,
        avg_sharpe=avg_sharpe,
        std_sharpe=std_sharpe,
        avg_win_rate=(
            sum(window.win_rate for window in valid) / len(valid)
            if valid
            else 0.0
        ),
        max_mdd=max(
            (window.max_drawdown for window in valid),
            default=0.0,
        ),
        avg_profit_factor=(
            sum(window.profit_factor for window in valid) / len(valid)
            if valid
            else 0.0
        ),
        total_oos_trades=sum(window.total_trades for window in windows),
        is_overfit_warning=is_overfit,
        valid_windows=len(valid),
        research_gate_passed=research_gate_passed,
    )


def _find_bar_index(df: pl.DataFrame, target: datetime) -> int:
    timestamps = df.get_column("timestamp")
    for index, timestamp in enumerate(timestamps):
        if timestamp >= target:
            return index
    return len(timestamps)


def _add_months(value: datetime, months: int) -> datetime:
    month_index = value.month - 1 + months
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def _advance_wfo(
    value: datetime,
    config: ResearchConfig,
    *,
    in_sample: bool,
) -> datetime:
    days = (
        config.wfo.in_sample_days
        if in_sample
        else config.wfo.out_of_sample_days
    )
    if days is not None:
        return value + timedelta(days=days)
    months = (
        config.wfo.in_sample_months
        if in_sample
        else config.wfo.out_of_sample_months
    )
    return _add_months(value, months)


def _empty_result(initial_capital: float) -> PortfolioBacktestResult:
    return PortfolioBacktestResult(
        trades=[],
        equity_curve=[],
        order_events=[],
        initial_capital=initial_capital,
        final_capital=initial_capital,
        sharpe_ratio=0.0,
        max_drawdown=0.0,
    )
