"""Trading strategies: EMA momentum, RSI mean-reversion and Donchian breakout.

All strategies are long-only (spot market) and produce a directional signal for
the latest candle.  Risk management (stops/targets) lives in the engine.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .indicators import atr, ema, rolling_max, rolling_min, rsi, sma
from .market import CandleSeries


@dataclass
class Signal:
    action: str  # "buy" | "sell" | "hold"
    score: float = 0.0  # 0..100 confidence
    reason: str = ""
    indicators: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "action": self.action,
            "score": round(self.score, 1),
            "reason": self.reason,
            "indicators": self.indicators,
        }


def _safe(value, default=None):
    try:
        f = float(value)
    except (TypeError, ValueError):
        return default
    return f if np.isfinite(f) else default


class BaseStrategy:
    id = "base"
    label = "Base"
    description = ""

    def prepare(self, candles: CandleSeries, params: dict) -> dict[str, np.ndarray]:
        raise NotImplementedError

    def decide(self, ind: dict[str, np.ndarray], i: int, params: dict) -> Signal:
        raise NotImplementedError

    # ------------------------------------------------------------------ helpers
    def snapshot(self, ind: dict[str, np.ndarray], i: int) -> dict[str, Any]:
        out = {}
        for key, series in ind.items():
            if key.startswith("_"):
                continue
            out[key] = round(float(series[i]), 6) if np.isfinite(series[i]) else None
        return out


class EmaMomentum(BaseStrategy):
    id = "ema_momentum"
    label = "EMA Momentum"
    description = (
        "Compra no cruzamento da EMA rápida acima da lenta, com preço acima da "
        "tendência e RSI sem sobrecompra. Vende no cruzamento inverso."
    )

    def prepare(self, candles: CandleSeries, params: dict) -> dict[str, np.ndarray]:
        fast = int(params.get("ema_fast", 12))
        slow = int(params.get("ema_slow", 26))
        trend = int(params.get("trend_ema", 100))
        rsi_p = int(params.get("rsi_period", 14))
        atr_p = int(params.get("atr_period", 14))
        return {
            "ema_fast": ema(candles.c, fast),
            "ema_slow": ema(candles.c, slow),
            "ema_trend": ema(candles.c, trend),
            "rsi": rsi(candles.c, rsi_p),
            "atr": atr(candles.h, candles.l, candles.c, atr_p),
            "vol_ma": sma(candles.v, 20),
        }

    def decide(self, ind: dict[str, np.ndarray], i: int, params: dict) -> Signal:
        if i < 2:
            return Signal("hold", 0, "Aguardando dados suficientes")
        close = ind["_close"]
        fast, slow = ind["ema_fast"], ind["ema_slow"]
        trend, rsi_v = ind["ema_trend"], ind["rsi"]
        vals = (fast[i - 1], fast[i], slow[i - 1], slow[i], trend[i], rsi_v[i])
        if any(v is None or not np.isfinite(v) for v in vals):
            return Signal("hold", 0, "Indicadores ainda aquecendo")
        c = float(close[i])
        f_prev, f_now, s_prev, s_now, t_now, r_now = [float(v) for v in vals]
        use_trend = bool(params.get("use_trend_filter", True))
        rsi_max = float(params.get("rsi_max", 72))
        trend_ok = (not use_trend) or c > t_now

        cross_up = f_prev <= s_prev and f_now > s_now
        cross_down = f_prev >= s_prev and f_now < s_now
        spread = (f_now - s_now) / s_now * 100 if s_now else 0.0
        snapshot = self.snapshot(ind, i)

        if cross_up and trend_ok and r_now < rsi_max:
            score = 62 + min(20.0, abs(spread) * 30) + max(0.0, 12 - abs(r_now - 55) * 0.4)
            return Signal(
                "buy",
                min(99.0, score),
                f"Cruzamento de alta EMA: tendência ok, RSI {r_now:.0f}",
                snapshot,
            )

        # Continuacao de tendencia: pullback que retoma a EMA rapida. Aumenta as
        # oportunidades sem comprar extensao (EMA muito esticada) nem sobrecompra.
        prev_close = float(close[i - 1])
        pullback_min = float(params.get("pullback_rsi_min", 45))
        pullback = (
            bool(params.get("use_pullback", False))
            and f_now > s_now
            and trend_ok
            and c > f_now
            and prev_close <= f_prev
            and pullback_min <= r_now < rsi_max
            and spread <= 2.5
        )
        if pullback:
            score = 56 + min(12.0, (r_now - pullback_min) * 0.35) + min(8.0, spread * 4)
            return Signal(
                "buy",
                min(85.0, score),
                f"Pullback retomou a EMA rápida em tendência de alta (RSI {r_now:.0f})",
                snapshot,
            )

        if cross_down:
            score = 65 + min(25.0, abs(spread) * 30)
            return Signal(
                "sell",
                min(99.0, score),
                f"Cruzamento de baixa (EMA rápida perdeu a lenta), RSI {r_now:.0f}",
                snapshot,
            )
        if use_trend and c < t_now and r_now < 45:
            return Signal("sell", 55, f"Preço abaixo da EMA de tendência ({t_now:.4f})", snapshot)
        if r_now >= 82:
            return Signal("sell", 60, f"RSI em sobrecompra extrema ({r_now:.0f})", snapshot)

        direction = "acima" if f_now > s_now else "abaixo"
        return Signal(
            "hold",
            0,
            f"EMA rápida {direction} da lenta (RSI {r_now:.0f}, tendência {'ok' if trend_ok else 'fraca'})",
            snapshot,
        )


class RsiReversion(BaseStrategy):
    id = "rsi_reversion"
    label = "RSI Reversão"
    description = (
        "Compra em sobrevenda (RSI abaixo do limite) com o preço acima da média "
        "de tendência e vela de reversão. Vende na recuperação do RSI."
    )

    def prepare(self, candles: CandleSeries, params: dict) -> dict[str, np.ndarray]:
        trend = int(params.get("trend_ema", 100))
        rsi_p = int(params.get("rsi_period", 14))
        atr_p = int(params.get("atr_period", 14))
        return {
            "ema_trend": ema(candles.c, trend),
            "rsi": rsi(candles.c, rsi_p),
            "atr": atr(candles.h, candles.l, candles.c, atr_p),
            "vol_ma": sma(candles.v, 20),
        }

    def decide(self, ind: dict[str, np.ndarray], i: int, params: dict) -> Signal:
        if i < 2:
            return Signal("hold", 0, "Aguardando dados suficientes")
        close, open_ = ind["_close"], ind["_open"]
        trend, rsi_v = ind["ema_trend"], ind["rsi"]
        if not all(np.isfinite(float(x[i])) for x in (close, open_, trend, rsi_v)):
            return Signal("hold", 0, "Indicadores ainda aquecendo")
        c, o, t, r = float(close[i]), float(open_[i]), float(trend[i]), float(rsi_v[i])
        r_prev = float(rsi_v[i - 1]) if np.isfinite(rsi_v[i - 1]) else r
        rsi_min = float(params.get("rsi_min", 30))
        rsi_exit = float(params.get("rsi_exit", 68))
        use_trend = bool(params.get("use_trend_filter", True))
        trend_ok = (not use_trend) or c > t
        snapshot = self.snapshot(ind, i)

        if r < rsi_min and c >= o and trend_ok:
            score = 60 + min(25.0, (rsi_min - r) * 2.2) + (6 if r > r_prev else 0)
            return Signal(
                "buy",
                min(95.0, score),
                f"Sobrevenda (RSI {r:.0f}) com vela de reversão e tendência ok",
                snapshot,
            )

        # Recuperação: RSI sai da sobrevenda (cruza o limite para cima) com vela
        # de alta — entrada menos exigente que esperar a reversão já formada.
        if r_prev < rsi_min <= r and c > o and trend_ok:
            score = 55 + min(18.0, (r - rsi_min) * 2.0) + min(8.0, (r - r_prev) * 0.8)
            return Signal(
                "buy",
                min(90.0, score),
                f"RSI saiu da sobrevenda ({r_prev:.0f} → {r:.0f}) com vela de alta",
                snapshot,
            )

        if r < rsi_min - 5 and trend_ok and c < o:
            return Signal("hold", 35, f"RSI {r:.0f} sobrevendido, aguardando vela de reversão", snapshot)
        if r >= rsi_exit:
            return Signal(
                "sell", 60 + min(20.0, (r - rsi_exit) * 1.2), f"RSI recuperou para {r:.0f} — realizando lucro", snapshot
            )
        if use_trend and c < t:
            return Signal("sell", 58, "Preço perdeu a média de tendência", snapshot)
        return Signal("hold", 0, f"RSI neutro ({r:.0f})", snapshot)


class DonchianBreakout(BaseStrategy):
    id = "breakout"
    label = "Rompimento Donchian"
    description = (
        "Compra quando o preço rompe a máxima dos últimos N candles com volume "
        "acima da média. Vende no rompimento da mínima curta."
    )

    def prepare(self, candles: CandleSeries, params: dict) -> dict[str, np.ndarray]:
        n = int(params.get("donchian", 20))
        nx = int(params.get("donchian_exit", 10))
        rsi_p = int(params.get("rsi_period", 14))
        atr_p = int(params.get("atr_period", 14))
        return {
            "hh": rolling_max(candles.h, n, shift=1),
            "ll": rolling_min(candles.l, nx, shift=1),
            "rsi": rsi(candles.c, rsi_p),
            "atr": atr(candles.h, candles.l, candles.c, atr_p),
            "vol_ma": sma(candles.v, 20),
        }

    def decide(self, ind: dict[str, np.ndarray], i: int, params: dict) -> Signal:
        if i < 2:
            return Signal("hold", 0, "Aguardando dados suficientes")
        close, high, vol = ind["_close"], ind["_high"], ind["_volume"]
        hh, ll, rsi_v = ind["hh"], ind["ll"], ind["rsi"]
        if not all(np.isfinite(float(x[i])) for x in (close, hh, ll, rsi_v)):
            return Signal("hold", 0, "Indicadores ainda aquecendo")
        c, hi, v, r = float(close[i]), float(high[i]), float(vol[i]), float(rsi_v[i])
        hh_v, ll_v = float(hh[i]), float(ll[i])
        rsi_max = float(params.get("rsi_max", 78))
        vol_mult = float(params.get("volume_mult", 1.4))
        min_atr_pct = max(0.0, float(params.get("min_atr_pct", 0.0) or 0.0))
        vol_ma = float(ind["vol_ma"][i]) if np.isfinite(ind["vol_ma"][i]) else v
        snapshot = self.snapshot(ind, i)

        if hi >= hh_v and c >= hh_v and r < rsi_max:
            vol_ok = vol_ma <= 0 or v >= vol_ma * vol_mult
            if vol_ok:
                atr_v = float(ind["atr"][i]) if np.isfinite(ind["atr"][i]) else 0.0
                atr_pct = (atr_v / c * 100) if c > 0 else 0.0
                if min_atr_pct > 0 and atr_pct < min_atr_pct:
                    return Signal(
                        "hold",
                        45,
                        f"Rompimento com volatilidade baixa (ATR {atr_pct:.2f}% < {min_atr_pct:.2f}%)",
                        snapshot,
                    )
                score = 68 + min(20.0, (v / vol_ma - 1) * 18 if vol_ma else 0)
                return Signal(
                    "buy", min(95.0, score), f"Rompimento de máxima ({hh_v:.4f}) com volume {v / vol_ma:.1f}x", snapshot
                )
            return Signal("hold", 30, f"Rompimento sem volume confirmado ({v / vol_ma:.1f}x)", snapshot)
        if c < ll_v:
            return Signal(
                "sell", 62, f"Perdeu a mínima de {int(params.get('donchian_exit', 10))} candles ({ll_v:.4f})", snapshot
            )
        return Signal("hold", 0, "Preço dentro do canal — sem rompimento", snapshot)


REGISTRY: dict[str, BaseStrategy] = {
    "ema_momentum": EmaMomentum(),
    "rsi_reversion": RsiReversion(),
    "breakout": DonchianBreakout(),
}


def get_strategy(name: str) -> BaseStrategy:
    return REGISTRY.get(name, REGISTRY["ema_momentum"])


def strategy_catalog() -> list[dict]:
    return [
        {
            "id": s.id,
            "label": s.label,
            "description": s.description,
        }
        for s in REGISTRY.values()
    ]


def enrich(candles: CandleSeries) -> dict[str, np.ndarray]:
    base = {
        "_open": candles.o,
        "_high": candles.h,
        "_low": candles.l,
        "_close": candles.c,
        "_volume": candles.v,
        "_quote_volume": candles.quote_volume,
    }
    return base


def analyze(candles: CandleSeries, name: str, params: dict, closed: bool = True) -> Signal:
    """Evaluate a strategy on the last **closed** candle (default).

    Using the closed candle keeps live decisions consistent with the backtester
    and avoids signals that appear and disappear while the candle is forming.
    Pass ``closed=False`` to include the current forming candle.
    """
    if len(candles) < 6:
        return Signal("hold", 0, "Histórico insuficiente")
    data = candles.last(len(candles) - 1) if closed else candles
    strat = get_strategy(name)
    ind = {**enrich(data), **strat.prepare(data, params)}
    return strat.decide(ind, len(data) - 1, params)


def chart_overlays(candles: CandleSeries, params: dict) -> dict[str, list]:
    """EMA overlays + RSI for the price chart."""
    fast = int(params.get("ema_fast", 12))
    slow = int(params.get("ema_slow", 26))
    trend = int(params.get("trend_ema", 100))
    rsi_p = int(params.get("rsi_period", 14))

    def clean(arr):
        return [None if not np.isfinite(x) else round(float(x), 8) for x in arr]

    return {
        "ema_fast": clean(ema(candles.c, fast)),
        "ema_slow": clean(ema(candles.c, slow)),
        "ema_trend": clean(ema(candles.c, trend)),
        "rsi": clean(rsi(candles.c, rsi_p)),
    }
