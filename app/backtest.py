"""Event-driven, long-only backtester for the spot strategies."""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np

from .config import TIMEFRAMES
from .indicators import max_drawdown, sharpe
from .market import CandleSeries
from .strategies import Signal, enrich, get_strategy


def _iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=UTC).isoformat(timespec="seconds")


def bars_for_minutes(value_minutes: float, interval_minutes: int) -> int:
    """Converte minutos de cooldown no numero de candles do timeframe.

    Arredonda para cima: 30 min em 60m = 1 candle (espera ao menos o proximo
    candle), 30 min em 15m = 2 candles. ``value_minutes`` esta em minutos.
    """
    import math

    value = float(value_minutes)
    if value <= 0:
        return 0
    return max(1, math.ceil(value / max(1, int(interval_minutes))))


def run_backtest(
    candles: CandleSeries,
    strategy_name: str,
    strategy_params: dict,
    risk: dict,
    initial_balance: float = 1000.0,
    fee_pct: float = 0.1,
    slippage_bps: float = 5.0,
) -> dict:
    n = len(candles)
    if n < 120:
        raise ValueError("Histórico insuficiente para o backtest (mínimo 120 candles)")

    strat = get_strategy(strategy_name)
    ind = {**enrich(candles), **strat.prepare(candles, strategy_params)}

    fee = max(0.0, float(fee_pct)) / 100.0
    slip = max(0.0, float(slippage_bps)) / 10_000.0
    risk_pct = max(0.01, float(risk.get("risk_per_trade_pct", 1.0))) / 100.0
    max_pos_pct = max(0.1, float(risk.get("max_position_pct", 25.0))) / 100.0
    stop_pct = max(0.05, float(risk.get("stop_loss_pct", 2.0))) / 100.0
    trail_pct = max(0.0, float(risk.get("trailing_stop_pct", 0.0))) / 100.0
    trail_activate = max(0.0, float(risk.get("trailing_activation_pct", 0.0))) / 100.0
    use_trailing = bool(risk.get("use_trailing", False))
    atr_mult = max(0.1, float(strategy_params.get("atr_mult", 2.0)))
    reward_risk = max(0.2, float(strategy_params.get("reward_risk", 2.0)))
    tp_pct = max(0.0, float(risk.get("take_profit_pct", 0.0))) / 100.0
    minutes = max(1, TIMEFRAMES.get(candles.interval, 15))
    max_holding_bars = int(float(risk.get("max_holding_hours", 48)) * 60 / minutes)
    cooldown_bars = bars_for_minutes(risk.get("cooldown_minutes", 0), minutes)
    cooldown_profit_bars = bars_for_minutes(
        risk.get("cooldown_profit_minutes", risk.get("cooldown_minutes", 0)), minutes
    )
    daily_loss_pct = max(0.0, float(risk.get("max_daily_loss_pct", 0.0))) / 100.0

    equity = float(initial_balance)
    cash = float(initial_balance)
    position: dict | None = None
    trades: list[dict] = []
    curve: list[dict] = []
    fees_paid = 0.0
    cooldown_until = -1
    day_key = None
    day_start_equity = equity
    halted_day = None

    start_i = 1
    for i in range(start_i, n):
        ts = int(candles.t[i])
        dt = datetime.fromtimestamp(ts / 1000, tz=UTC)
        key = dt.date()
        if key != day_key:
            day_key = key
            day_start_equity = equity
            halted_day = None
        high = float(candles.h[i])
        low = float(candles.l[i])
        close = float(candles.c[i])
        open_ = float(candles.o[i])

        exit_info: tuple[float, str] | None = None
        if position is not None:
            position["bars"] += 1
            if high > position["peak"]:
                position["peak"] = high
            if use_trailing and trail_pct > 0:
                armed = trail_activate <= 0 or position["peak"] >= position["entry_price"] * (1 + trail_activate)
                if armed:
                    position["stop"] = max(position["stop"], position["peak"] * (1 - trail_pct))
            if low <= position["stop"]:
                exit_info = (min(open_, position["stop"]), "Stop loss")
            elif high >= position["take"]:
                exit_info = (max(open_, position["take"]), "Take profit")
            elif position["bars"] >= max_holding_bars:
                exit_info = (close, "Tempo máximo")
            else:
                sig: Signal = strat.decide(ind, i, strategy_params)
                if sig.action == "sell":
                    exit_info = (close, sig.reason or "Sinal de venda")

        if exit_info is not None and position is not None:
            exit_price = max(0.0, exit_info[0]) * (1 - slip)
            gross = position["qty"] * exit_price
            exit_fee = gross * fee
            net = gross - exit_fee
            pnl = net - position["invested"]
            fees_paid += exit_fee
            equity = cash + (net if position else 0.0)
            cash = equity
            pnl_pct = pnl / position["invested"] * 100 if position["invested"] else 0.0
            trades.append(
                {
                    "entry_ts": _iso(position["entry_ts"]),
                    "exit_ts": _iso(ts),
                    "entry_price": round(position["entry_price"], 8),
                    "exit_price": round(exit_price, 8),
                    "qty": position["qty"],
                    "invested": round(position["invested"], 4),
                    "pnl": round(pnl, 4),
                    "pnl_pct": round(pnl_pct, 3),
                    "reason": exit_info[1],
                    "bars": position["bars"],
                }
            )
            position = None
            cooldown_until = i + (cooldown_profit_bars if exit_info[1] == "Take profit" else cooldown_bars)

        if position is None and i >= cooldown_until:
            sig = strat.decide(ind, i, strategy_params)
            day_loss = (equity - day_start_equity) / day_start_equity if day_start_equity else 0
            blocked = daily_loss_pct > 0 and day_loss <= -daily_loss_pct and halted_day != key
            if blocked:
                halted_day = key
            if sig.action == "buy" and not blocked and cash > 1.0:
                atr_v = ind["atr"][i] if "atr" in ind else np.nan
                price = close * (1 + slip)
                stop_dist = max(
                    (float(atr_v) * atr_mult) if np.isfinite(atr_v) else 0.0,
                    close * stop_pct,
                )
                risk_amount = equity * risk_pct
                qty = risk_amount / stop_dist if stop_dist > 0 else 0.0
                qty = min(qty, equity * max_pos_pct / close)
                qty = min(qty, cash * 0.995 / price)
                invest = qty * price
                if qty > 0 and invest >= 1.0:
                    entry_fee = invest * fee
                    net_qty = (invest - entry_fee) / price
                    fees_paid += entry_fee
                    cash -= invest
                    position = {
                        "qty": net_qty,
                        "entry_price": price,
                        "invested": invest,
                        "stop": close - stop_dist,
                        "take": (price * (1 + tp_pct) if tp_pct > 0 else price + stop_dist * reward_risk),
                        "peak": close,
                        "entry_ts": ts,
                        "bars": 0,
                    }

        pos_value = position["qty"] * close if position else 0.0
        equity = cash + pos_value
        curve.append(
            {
                "t": ts,
                "equity": round(equity, 4),
                "price": round(close, 8),
            }
        )

    if position is not None:
        ts = int(candles.t[-1])
        close = float(candles.c[-1])
        gross = position["qty"] * close * (1 - slip)
        exit_fee = gross * fee
        net = gross - exit_fee
        pnl = net - position["invested"]
        fees_paid += exit_fee
        equity = cash + net
        cash = equity
        trades.append(
            {
                "entry_ts": _iso(position["entry_ts"]),
                "exit_ts": _iso(ts),
                "entry_price": round(position["entry_price"], 8),
                "exit_price": round(close * (1 - slip), 8),
                "qty": position["qty"],
                "invested": round(position["invested"], 4),
                "pnl": round(pnl, 4),
                "pnl_pct": round(pnl / position["invested"] * 100, 3),
                "reason": "Fim do período",
                "bars": position["bars"],
            }
        )
        curve[-1]["equity"] = round(equity, 4)
        position = None

    equities = np.array([p["equity"] for p in curve], dtype=float)
    returns = np.diff(equities) / np.where(equities[:-1] == 0, 1, equities[:-1]) if len(equities) > 1 else np.array([])
    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] <= 0]
    gross_win = sum(t["pnl"] for t in wins)
    gross_loss = abs(sum(t["pnl"] for t in losses))
    minutes = TIMEFRAMES.get(candles.interval, 15)
    bars_per_year = 365 * 24 * 60 / max(1, minutes)
    first_price = float(candles.c[0])
    last_price = float(candles.c[-1])
    bh_return = (last_price / first_price - 1) * 100 if first_price else 0.0

    return {
        "symbol": candles.symbol,
        "interval": candles.interval,
        "strategy": strategy_name,
        "strategy_label": strat.label,
        "start": _iso(int(candles.t[0])),
        "end": _iso(int(candles.t[-1])),
        "initial_balance": round(initial_balance, 2),
        "final_equity": round(float(equities[-1]) if len(equities) else initial_balance, 4),
        "return_pct": round((float(equities[-1]) / initial_balance - 1) * 100, 3) if len(equities) else 0.0,
        "buy_hold_pct": round(bh_return, 3),
        "max_drawdown_pct": round(max_drawdown(equities), 3),
        "sharpe": round(sharpe(returns, bars_per_year), 2),
        "trades_count": len(trades),
        "win_rate": round(len(wins) / len(trades) * 100, 2) if trades else 0.0,
        "profit_factor": round(gross_win / gross_loss, 2)
        if gross_loss > 0
        else (round(gross_win, 2) if gross_win > 0 else 0.0),
        "avg_trade_pct": round(float(np.mean([t["pnl_pct"] for t in trades])), 3) if trades else 0.0,
        "best_trade_pct": round(max((t["pnl_pct"] for t in trades), default=0.0), 3),
        "worst_trade_pct": round(min((t["pnl_pct"] for t in trades), default=0.0), 3),
        "fees_paid": round(fees_paid, 4),
        "candles": len(candles),
        "trades": trades[-200:],
        "equity_curve": curve[:: max(1, len(curve) // 500)],
    }
