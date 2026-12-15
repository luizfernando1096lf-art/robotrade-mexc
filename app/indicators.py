"""Technical indicators implemented with numpy (no pandas dependency)."""

from __future__ import annotations

import numpy as np


def _arr(values) -> np.ndarray:
    return np.asarray(values, dtype=float)


def sma(values, period: int) -> np.ndarray:
    v = _arr(values)
    out = np.full(v.shape, np.nan)
    if period <= 0 or len(v) < period:
        return out
    csum = np.cumsum(np.insert(v, 0, 0.0))
    out[period - 1 :] = (csum[period:] - csum[:-period]) / period
    return out


def ema(values, period: int) -> np.ndarray:
    v = _arr(values)
    out = np.full(v.shape, np.nan)
    if period <= 0 or len(v) < period:
        return out
    alpha = 2.0 / (period + 1.0)
    out[period - 1] = v[:period].mean()
    for i in range(period, len(v)):
        out[i] = alpha * v[i] + (1.0 - alpha) * out[i - 1]
    return out


def rsi(values, period: int = 14) -> np.ndarray:
    v = _arr(values)
    out = np.full(v.shape, np.nan)
    if len(v) <= period:
        return out
    diff = np.diff(v)
    gains = np.clip(diff, 0.0, None)
    losses = np.clip(-diff, 0.0, None)
    avg_gain = gains[:period].mean()
    avg_loss = losses[:period].mean()
    out[period] = 100.0 if avg_loss == 0 else 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)
    for i in range(period + 1, len(v)):
        avg_gain = (avg_gain * (period - 1) + gains[i - 1]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i - 1]) / period
        out[i] = 100.0 if avg_loss == 0 else 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)
    return out


def true_range(high, low, close) -> np.ndarray:
    h, l, c = _arr(high), _arr(low), _arr(close)
    tr = np.full(h.shape, np.nan)
    if len(h) == 0:
        return tr
    tr[0] = h[0] - l[0]
    for i in range(1, len(h)):
        tr[i] = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
    return tr


def atr(high, low, close, period: int = 14) -> np.ndarray:
    tr = true_range(high, low, close)
    out = np.full(tr.shape, np.nan)
    if len(tr) < period:
        return out
    out[period - 1] = np.nanmean(tr[:period])
    for i in range(period, len(tr)):
        out[i] = (out[i - 1] * (period - 1) + tr[i]) / period
    return out


def rolling_max(values, period: int, shift: int = 0) -> np.ndarray:
    """Rolling max of the ``period`` bars ending ``shift`` bars before ``i``."""
    v = _arr(values)
    out = np.full(v.shape, np.nan)
    for i in range(len(v)):
        end = i - shift
        start = end - period
        if start < 0 or end <= 0:
            continue
        out[i] = v[start:end].max()
    return out


def rolling_min(values, period: int, shift: int = 0) -> np.ndarray:
    v = _arr(values)
    out = np.full(v.shape, np.nan)
    for i in range(len(v)):
        end = i - shift
        start = end - period
        if start < 0 or end <= 0:
            continue
        out[i] = v[start:end].min()
    return out


def zscore(values, period: int) -> np.ndarray:
    v = _arr(values)
    out = np.full(v.shape, np.nan)
    for i in range(period, len(v)):
        window = v[i - period : i]
        std = window.std()
        out[i] = 0.0 if std == 0 else (v[i] - window.mean()) / std
    return out


def pct_change(values, period: int = 1) -> np.ndarray:
    v = _arr(values)
    out = np.full(v.shape, np.nan)
    out[period:] = (v[period:] - v[:-period]) / v[:-period] * 100.0
    return out


def max_drawdown(equity: list[float] | np.ndarray) -> float:
    e = _arr(equity)
    if len(e) == 0:
        return 0.0
    peak = np.maximum.accumulate(e)
    dd = (e - peak) / peak
    return float(abs(dd.min()) * 100.0)


def sharpe(returns: np.ndarray, periods_per_year: float = 365.0) -> float:
    r = _arr(returns)
    r = r[np.isfinite(r)]
    if len(r) < 2 or r.std() == 0:
        return 0.0
    return float(r.mean() / r.std() * np.sqrt(periods_per_year))
