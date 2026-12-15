"""Defaults, paths and small config helpers."""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = BASE_DIR / "web"
DATA_DIR = Path(os.environ.get("ROBOTRADE_DATA_DIR", BASE_DIR / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "robotrade.db"

APP_NAME = "RoboTrade MEXC"
VERSION = "1.1.3"

# Timeframes accepted by the MEXC spot REST API (<interval> -> minutes)
TIMEFRAMES: dict[str, int] = {
    "1m": 1,
    "5m": 5,
    "15m": 15,
    "30m": 30,
    "60m": 60,
    "4h": 240,
    "1d": 1440,
}

# Conjunto validado nos backtests corrigidos (12 pares estabelecidos e líquidos).
# Pares de baixo fluxo ou meme coins ficaram de fora: nos testes de 208 dias eles
# concentraram os maiores prejuízos (LIT, ETHFI, PUMP, FIL, UPC, DGAI e NEAR).
DEFAULT_UNIVERSE = [
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "LTCUSDT",
    "BCHUSDT",
    "TRXUSDT",
    "INJUSDT",
    "ENAUSDT",
]

DEFAULTS: dict[str, Any] = {
    "mode": "paper",
    "engine": {
        "running": False,
        "interval_sec": 20,
        "timeframe": "60m",
        "universe": list(DEFAULT_UNIVERSE),
        "max_open_positions": 4,
        "live_enabled": False,
        "cooldown_minutes": 60,
        "min_quote_amount": 5.0,
        "max_quote_amount": 0.0,
        "capital_usdt": 0.0,
        "max_daily_loss_pct": 3.0,
        "cooldown_profit_minutes": 30.0,
        "min_volume_usdt": 3_000_000.0,
        "max_change_pct": 15.0,
    },
    "strategy": {
        "name": "breakout",
        "params": {
            "ema_fast": 12,
            "ema_slow": 26,
            "trend_ema": 100,
            "rsi_period": 14,
            "rsi_max": 72,
            "rsi_min": 30,
            "rsi_exit": 68,
            "pullback_rsi_min": 45,
            "use_pullback": False,
            "atr_period": 14,
            "atr_mult": 2.0,
            "reward_risk": 2.5,
            "donchian": 20,
            "donchian_exit": 10,
            "volume_mult": 1.4,
            "min_atr_pct": 0.75,
            "use_trend_filter": True,
        },
    },
    "risk": {
        "risk_per_trade_pct": 0.5,
        "max_position_pct": 10.0,
        "stop_loss_pct": 3.0,
        "take_profit_pct": 0.0,
        "trailing_stop_pct": 0.0,
        "trailing_activation_pct": 0.0,
        "use_trailing": False,
        "max_holding_hours": 24.0,
    },
    "paper": {
        "balance": 1000.0,
        "fee_pct": 0.1,
        "slippage_bps": 5.0,
    },
    "mexc": {
        "api_key": "",
        "api_secret": "",
        "base_url": "https://api.mexc.com",
    },
    "ui": {
        "default_symbol": "BTCUSDT",
    },
}


def deep_merge(base: dict, override: dict) -> dict:
    """Recursively merge ``override`` on top of a copy of ``base``."""
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))
