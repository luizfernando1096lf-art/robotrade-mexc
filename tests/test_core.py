"""Smoke tests for the core (no network required).

Run with:  python -m unittest discover -s tests -v
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np

from app.backtest import bars_for_minutes, run_backtest
from app.brokers import BrokerError, PaperBroker
from app.config import DEFAULTS, TIMEFRAMES, deep_merge
from app.db import Database, now_iso
from app.engine import TradingEngine
from app.indicators import atr, ema, rsi, sma
from app.market import CandleSeries
from app.mexc import MexcClient, format_decimal, round_step
from app.state import AppState
from app.strategies import REGISTRY, DonchianBreakout, analyze


def synthetic(n: int = 800, seed: int = 11, drift: float = 0.0008) -> CandleSeries:
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(drift, 0.011, n)))
    open_ = close * np.exp(rng.normal(0, 0.0015, n))
    high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, 0.003, n)))
    low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, 0.003, n)))
    vol = np.abs(rng.normal(1000, 250, n))
    return CandleSeries(
        "BTCUSDT",
        "15m",
        np.arange(n, dtype=np.int64) * 900_000,
        open_,
        high,
        low,
        close,
        vol,
    )


class IndicatorTests(unittest.TestCase):
    def test_lengths_and_ranges(self):
        candles = synthetic(300)
        fast = ema(candles.c, 12)
        self.assertEqual(len(fast), 300)
        self.assertTrue(np.isnan(fast[0]))
        self.assertTrue(np.isfinite(fast[-1]))
        self.assertLess(fast[-1], candles.c[-1] * 1.5)
        r = rsi(candles.c, 14)
        valid = r[np.isfinite(r)]
        self.assertTrue(((valid >= 0) & (valid <= 100)).all())
        self.assertTrue(np.isfinite(atr(candles.h, candles.l, candles.c, 14)[-1]))
        self.assertAlmostEqual(sma(candles.c, 5)[-1], candles.c[-5:].mean(), places=8)


class ConfigTests(unittest.TestCase):
    def test_deep_merge_does_not_mutate_base(self):
        base = {"a": 1, "nested": {"x": 1, "y": 2}}
        out = deep_merge(base, {"nested": {"y": 9, "z": 3}})
        self.assertEqual(out["nested"], {"x": 1, "y": 9, "z": 3})
        self.assertEqual(base["nested"], {"x": 1, "y": 2})
        self.assertIn("15m", TIMEFRAMES)


class StrategyTests(unittest.TestCase):
    def test_every_strategy_returns_valid_signal(self):
        candles = synthetic()
        for name in REGISTRY:
            sig = analyze(candles, name, DEFAULTS["strategy"]["params"])
            self.assertIn(sig.action, ("buy", "sell", "hold"), name)
            self.assertGreaterEqual(sig.score, 0)
            self.assertLessEqual(sig.score, 100)
            self.assertIsInstance(sig.reason, str)

    def test_short_history_is_safe(self):
        candles = synthetic(4)
        self.assertEqual(analyze(candles, "ema_momentum", {}).action, "hold")

    @staticmethod
    def _breakout_ind(atr_value: float) -> dict:
        # i=2: rompe a maxima de 105 com volume 2x e RSI 50
        return {
            "_close": np.array([100.0, 100.0, 110.0]),
            "_high": np.array([100.0, 100.0, 110.0]),
            "_volume": np.array([100.0, 100.0, 200.0]),
            "hh": np.array([90.0, 95.0, 105.0]),
            "ll": np.array([80.0, 85.0, 90.0]),
            "rsi": np.array([50.0, 50.0, 50.0]),
            "atr": np.array([1.0, 1.0, atr_value]),
            "vol_ma": np.array([100.0, 100.0, 100.0]),
        }

    def test_breakout_blocks_low_volatility(self):
        params = dict(DEFAULTS["strategy"]["params"])
        sig = DonchianBreakout().decide(self._breakout_ind(0.5), 2, params)
        self.assertEqual(sig.action, "hold")
        self.assertIn("volatilidade", sig.reason.lower())

    def test_breakout_allows_normal_volatility(self):
        params = dict(DEFAULTS["strategy"]["params"])
        sig = DonchianBreakout().decide(self._breakout_ind(2.0), 2, params)
        self.assertEqual(sig.action, "buy")

    def test_atr_filter_can_be_disabled(self):
        params = dict(DEFAULTS["strategy"]["params"])
        params["min_atr_pct"] = 0
        sig = DonchianBreakout().decide(self._breakout_ind(0.1), 2, params)
        self.assertEqual(sig.action, "buy")


class BacktestTests(unittest.TestCase):
    def test_cooldown_minutes_convert_to_correct_bars(self):
        # 30 min em candles de 15m = 2 candles (nao 120)
        self.assertEqual(bars_for_minutes(30, 15), 2)
        self.assertEqual(bars_for_minutes(10, 15), 1)
        self.assertEqual(bars_for_minutes(60, 60), 1)
        self.assertEqual(bars_for_minutes(30, 60), 1)
        self.assertEqual(bars_for_minutes(0, 15), 0)

    def test_backtest_produces_consistent_metrics(self):
        candles = synthetic(900, drift=0.0015)
        result = run_backtest(
            candles,
            "ema_momentum",
            DEFAULTS["strategy"]["params"],
            DEFAULTS["risk"],
            initial_balance=1000,
            fee_pct=0.1,
            slippage_bps=5,
        )
        self.assertEqual(result["candles"], 900)
        self.assertGreaterEqual(result["trades_count"], 0)
        self.assertTrue(np.isfinite(result["final_equity"]))
        self.assertGreater(result["final_equity"], 0)
        self.assertAlmostEqual(
            result["return_pct"],
            (result["final_equity"] / 1000 - 1) * 100,
            places=2,
        )
        self.assertGreaterEqual(result["max_drawdown_pct"], 0)
        for trade in result["trades"]:
            self.assertLessEqual(trade["entry_ts"], trade["exit_ts"])
            self.assertTrue(trade["reason"])

    def test_backtest_rejects_short_history(self):
        with self.assertRaises(ValueError):
            run_backtest(synthetic(80), "ema_momentum", {}, {})

    def test_trailing_is_off_unless_explicitly_enabled(self):
        candles = synthetic(900, drift=0.0015)
        risk = {
            "risk_per_trade_pct": 0.5,
            "max_position_pct": 10.0,
            "stop_loss_pct": 3.0,
            "take_profit_pct": 0.0,
            "trailing_stop_pct": 3.0,
            "max_holding_hours": 24.0,
        }
        default_off = run_backtest(
            candles,
            "ema_momentum",
            DEFAULTS["strategy"]["params"],
            risk,
        )
        explicit_off = run_backtest(
            candles,
            "ema_momentum",
            DEFAULTS["strategy"]["params"],
            {**risk, "use_trailing": False},
        )
        self.assertEqual(
            default_off["final_equity"],
            explicit_off["final_equity"],
            "backtest não pode ativar trailing stop sem use_trailing=True",
        )


class PaperBrokerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "test.db")
        self.db.ensure_paper_account(1000.0)
        self.cfg = deep_merge(DEFAULTS, {})
        self.broker = PaperBroker(self.db, self.cfg, None)  # type: ignore[arg-type]

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    async def test_buy_then_sell_round_trip(self):
        pos = await self.broker.buy(
            "BTCUSDT",
            100.0,
            50_000.0,
            strategy="test",
            stop_price=48_000.0,
            take_price=54_000.0,
            reason="teste",
        )
        self.assertEqual(pos["status"], "open")
        self.assertAlmostEqual(pos["quote_invested"], 100.0, places=8)
        self.assertAlmostEqual(self.db.get_paper_cash(), 900.0, places=8)
        self.assertAlmostEqual(pos["stop_price"], 48_000.0)

        closed = await self.broker.sell(pos, 52_000.0, reason="alvo")
        self.assertEqual(closed["status"], "closed")
        self.assertGreater(closed["pnl"], 0)
        self.assertGreater(self.db.get_paper_cash(), 900.0)

        trades = self.db.recent_trades("paper")
        self.assertEqual([t["side"] for t in trades], ["SELL", "BUY"])
        self.assertEqual(self.db.open_positions("paper"), [])

    async def test_entry_price_is_the_actual_fill(self):
        pos = await self.broker.buy("BTCUSDT", 100.0, 50_000.0, strategy="test")
        slip = DEFAULTS["paper"]["slippage_bps"] / 10_000.0
        expected_fill = 50_000.0 * (1 + slip)
        self.assertAlmostEqual(pos["entry_price"], expected_fill, places=8)
        fee = 100.0 * DEFAULTS["paper"]["fee_pct"] / 100.0
        self.assertAlmostEqual(pos["qty"], (100.0 - fee) / expected_fill, places=10)
        self.assertAlmostEqual(pos["fees"], fee, places=10)

    async def test_buy_rejects_empty_wallet(self):
        self.db.set_paper_cash(0.0)
        with self.assertRaises(BrokerError):
            await self.broker.buy("BTCUSDT", 100.0, 50_000.0)

    async def test_sell_below_entry_is_loss(self):
        pos = await self.broker.buy("ETHUSDT", 50.0, 2_000.0, strategy="test")
        closed = await self.broker.sell(pos, 1_900.0, reason="stop")
        self.assertLess(closed["pnl"], 0)

    async def test_reset_clears_paper_state(self):
        await self.broker.buy("SOLUSDT", 20.0, 100.0, strategy="test")
        self.db.reset_paper(1_500.0)
        self.assertEqual(self.db.get_paper_cash(), 1_500.0)
        self.assertEqual(self.db.get_paper_starting_balance(), 1_500.0)
        self.assertEqual(self.db.open_positions("paper"), [])
        self.assertEqual(self.db.recent_trades("paper"), [])


class _FakeState:
    """Estado mínimo para exercitar o motor sem rede/banco real."""

    def __init__(self, db: Database, broker: PaperBroker, cfg: dict, price: float) -> None:
        self.db = db
        self._broker = broker
        self.cfg = cfg
        self.price = price
        self.logs: list[tuple[str, str]] = []

    def broker(self) -> PaperBroker:
        return self._broker

    def log(self, level: str, message: str) -> None:
        self.logs.append((level, message))

    def invalidate_account(self, mode: str) -> None:
        pass

    async def price_map(self, symbols, max_age: int = 0) -> dict[str, float]:
        return {symbol: self.price for symbol in symbols}


class EngineExitTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "engine.db")
        self.db.ensure_paper_account(1000.0)
        self.cfg = deep_merge(DEFAULTS, {"mode": "paper"})
        self.broker = PaperBroker(self.db, self.cfg, None)  # type: ignore[arg-type]

    async def asyncTearDown(self):
        self.db.close()
        self.tmp.cleanup()

    async def _engine(self, price: float):
        state = _FakeState(self.db, self.broker, self.cfg, price)
        engine = TradingEngine(state)  # type: ignore[arg-type]

        async def _noop(force: bool = False) -> None:
            return None

        engine._snapshot_equity = _noop  # type: ignore[method-assign]
        return engine

    async def test_take_profit_sells_automatically(self):
        pos = await self.broker.buy(
            "BTCUSDT",
            100.0,
            100.0,
            strategy="test",
            stop_price=98.0,
            take_price=102.0,
        )
        engine = await self._engine(103.0)
        await engine._manage_position(pos, 103.0, None)

        closed = self.db.get_position(pos["id"])
        self.assertEqual(closed["status"], "closed")
        self.assertGreater(closed["pnl"], 0)
        trades = self.db.recent_trades("paper")
        self.assertEqual(trades[0]["side"], "SELL")
        self.assertEqual(trades[0]["note"], "Take profit")
        self.assertEqual(self.db.open_positions("paper"), [])

    async def test_stop_loss_sells_automatically(self):
        pos = await self.broker.buy(
            "ETHUSDT",
            100.0,
            100.0,
            strategy="test",
            stop_price=98.0,
            take_price=110.0,
        )
        engine = await self._engine(97.0)
        await engine._manage_position(pos, 97.0, None)

        closed = self.db.get_position(pos["id"])
        self.assertEqual(closed["status"], "closed")
        self.assertLess(closed["pnl"], 0)
        self.assertEqual(self.db.recent_trades("paper")[0]["note"], "Stop loss / trailing")

    async def test_trailing_stop_moves_up_then_fires(self):
        self.cfg = deep_merge(
            DEFAULTS,
            {
                "mode": "paper",
                "risk": {"use_trailing": True, "trailing_stop_pct": 3.0},
            },
        )
        pos = await self.broker.buy(
            "SOLUSDT",
            100.0,
            100.0,
            strategy="test",
            stop_price=95.0,
            take_price=200.0,
        )
        engine = await self._engine(105.0)
        await engine._manage_position(pos, 105.0, None)
        updated = self.db.get_position(pos["id"])
        self.assertEqual(updated["status"], "open")
        self.assertAlmostEqual(updated["stop_price"], 105.0 * 0.97, places=8)

        await engine._manage_position(updated, 101.0, None)
        closed = self.db.get_position(pos["id"])
        self.assertEqual(closed["status"], "closed")
        self.assertEqual(self.db.recent_trades("paper")[0]["note"], "Stop loss / trailing")

    async def test_trailing_waits_for_activation_profit(self):
        self.cfg = deep_merge(
            DEFAULTS,
            {
                "mode": "paper",
                "risk": {
                    "use_trailing": True,
                    "trailing_activation_pct": 2.0,
                    "trailing_stop_pct": 3.0,
                },
            },
        )
        pos = await self.broker.buy(
            "SOLUSDT",
            100.0,
            100.0,
            strategy="test",
            stop_price=95.0,
            take_price=200.0,
        )
        engine = await self._engine(101.0)
        await engine._manage_position(pos, 101.0, None)
        still = self.db.get_position(pos["id"])
        self.assertAlmostEqual(still["stop_price"], 95.0, places=8)

        await engine._manage_position(still, 103.0, None)
        armed = self.db.get_position(pos["id"])
        self.assertAlmostEqual(armed["stop_price"], 103.0 * 0.97, places=8)

    async def test_fixed_take_profit_applies_to_open_position(self):
        self.cfg = deep_merge(
            DEFAULTS,
            {
                "mode": "paper",
                "risk": {"take_profit_pct": 1.5},
            },
        )
        pos = await self.broker.buy(
            "BTCUSDT",
            100.0,
            100.0,
            strategy="test",
            stop_price=98.0,
            take_price=200.0,
        )
        engine = await self._engine(102.0)
        await engine._manage_position(pos, 102.0, None)
        closed = self.db.get_position(pos["id"])
        self.assertEqual(closed["status"], "closed")
        self.assertEqual(self.db.recent_trades("paper")[0]["note"], "Take profit")

    async def test_close_position_rejects_other_mode(self):
        pid = self.db.open_position(
            mode="real",
            symbol="BTCUSDT",
            qty=1.0,
            entry_price=100.0,
            quote_invested=100.0,
            opened_at=now_iso(),
            fees=0.0,
        )
        engine = await self._engine(110.0)
        self.assertFalse(await engine.close_position(pid, "Modo errado"))
        still_open = self.db.get_position(pid)
        self.assertEqual(still_open["status"], "open")
        self.assertEqual(self.db.recent_trades("paper"), [])


class EngineSizingTests(unittest.TestCase):
    def _engine(self):
        return TradingEngine(object())  # type: ignore[arg-type]

    def test_max_quote_amount_caps_order(self):
        cfg = deep_merge(DEFAULTS, {"engine": {"max_quote_amount": 100.0}})
        plan = self._engine()._size_position(1000.0, 1000.0, 100.0, 1.0, cfg)
        self.assertIsNotNone(plan)
        quote, _stop, _take, qty = plan
        self.assertAlmostEqual(quote, 100.0, places=6)
        self.assertAlmostEqual(qty, 1.0, places=6)

    def test_fixed_take_profit_target(self):
        cfg = deep_merge(DEFAULTS, {"risk": {"take_profit_pct": 1.5, "stop_loss_pct": 2.0}})
        plan = self._engine()._size_position(1000.0, 1000.0, 100.0, None, cfg)
        self.assertIsNotNone(plan)
        _quote, stop, take, _qty = plan
        self.assertAlmostEqual(take, 101.5, places=8)
        self.assertAlmostEqual(stop, 98.0, places=8)

    def test_zero_take_profit_uses_reward_risk(self):
        cfg = deep_merge(
            DEFAULTS,
            {
                "risk": {"take_profit_pct": 0.0, "stop_loss_pct": 2.0},
                "strategy": {"params": {"reward_risk": 2.0, "atr_mult": 2.0}},
            },
        )
        plan = self._engine()._size_position(1000.0, 1000.0, 100.0, None, cfg)
        self.assertIsNotNone(plan)
        _quote, _stop, take, _qty = plan
        self.assertAlmostEqual(take, 104.0, places=8)

    def test_capital_limit_caps_equity_and_cash(self):
        cfg = deep_merge(DEFAULTS, {"engine": {"capital_usdt": 300.0}})
        positions = [{"quote_invested": 120.0}]
        equity, cash, remaining = self._engine()._apply_capital_limit(
            1000.0,
            1000.0,
            positions,
            cfg["engine"],
        )
        self.assertAlmostEqual(equity, 300.0)
        self.assertAlmostEqual(cash, 180.0)
        self.assertAlmostEqual(remaining, 180.0)

    def test_capital_zero_means_no_limit(self):
        cfg = deep_merge(DEFAULTS, {"engine": {"capital_usdt": 0.0}})
        equity, cash, remaining = self._engine()._apply_capital_limit(
            1000.0,
            800.0,
            [],
            cfg["engine"],
        )
        self.assertEqual((equity, cash, remaining), (1000.0, 800.0, None))


class MexcUtilTests(unittest.TestCase):
    def test_round_step(self):
        self.assertAlmostEqual(round_step(0.00123456789, "0.00000001"), 0.00123456, places=10)
        self.assertAlmostEqual(round_step(1.239, "0.001"), 1.239, places=10)
        self.assertAlmostEqual(round_step(1.2399, "0.001"), 1.239, places=10)

    def test_format_decimal(self):
        self.assertEqual(format_decimal(0.000123), "0.000123")
        self.assertEqual(format_decimal(10.0), "10")


class _FakePagedMexc(MexcClient):
    """Emula a MEXC: devolve no maximo 500 candles, a partir de startTime."""

    INTERVAL_MS = 900_000

    def __init__(self, latest: int = 200_000) -> None:
        super().__init__()
        self.latest = latest * self.INTERVAL_MS

    async def klines(self, symbol, interval="15m", limit=500, end_time=None, start_time=None):
        cap = min(500, limit)
        start = start_time if start_time is not None else self.latest - cap * self.INTERVAL_MS
        # A MEXC alinha o inicio ao candle e devolve os primeiros `cap` candles.
        start = ((int(start) + self.INTERVAL_MS - 1) // self.INTERVAL_MS) * self.INTERVAL_MS
        rows = []
        for k in range(cap):
            ts = int(start) + k * self.INTERVAL_MS
            if end_time is not None and ts > int(end_time):
                break
            rows.append([ts, "1", "1", "1", "1", "1", "0"])
        return CandleSeries.from_rows(symbol, interval, rows)


class KlinesPagedTests(unittest.IsolatedAsyncioTestCase):
    async def test_pagination_has_no_gaps(self):
        client = _FakePagedMexc()
        series = await client.klines_paged("BTCUSDT", "15m", 3000)
        ts = [int(x) for x in series.t]
        self.assertEqual(len(ts), 3000)
        self.assertEqual(len(set(ts)), 3000)
        gaps = [b - a for a, b in zip(ts, ts[1:], strict=False) if b - a != client.INTERVAL_MS]
        self.assertEqual(gaps, [], "klines_paged nao pode pular candles entre paginas")

    async def test_large_page_is_clamped(self):
        client = _FakePagedMexc()
        series = await client.klines_paged("BTCUSDT", "15m", 1200, page=5000)
        self.assertEqual(len(series), 1200)


class _FakeCandleMexc:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    def _series(self, symbol, interval, n):
        series = synthetic(max(20, int(n)))
        series.symbol = symbol
        series.interval = interval
        return series

    async def klines(self, symbol, interval="15m", limit=500, end_time=None, start_time=None):
        self.calls.append(("klines", int(limit)))
        return self._series(symbol, interval, limit)

    async def klines_paged(self, symbol, interval, total=1000, page=500):
        self.calls.append(("paged", int(total)))
        return self._series(symbol, interval, total)


class StateCacheTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "cache.db")
        self.state = AppState(self.db)
        self.fake = _FakeCandleMexc()
        self.state.mexc = self.fake  # type: ignore[assignment]

    async def asyncTearDown(self):
        self.db.close()
        self.tmp.cleanup()

    async def test_candle_cache_respects_requested_limit(self):
        first = await self.state.get_candles("BTCUSDT", "60m", 300, max_age=60)
        self.assertEqual(len(first), 300)

        larger = await self.state.get_candles("BTCUSDT", "60m", 400, max_age=60)
        self.assertEqual(len(larger), 400, "pedido maior deve refazer a busca")

        smaller = await self.state.get_candles("BTCUSDT", "60m", 120, max_age=60)
        self.assertEqual(len(smaller), 120, "pedido menor deve fatiar o cache")
        self.assertEqual(self.fake.calls, [("klines", 300), ("klines", 400)])

        paged = await self.state.get_candles("BTCUSDT", "60m", 700, max_age=60)
        self.assertEqual(len(paged), 700)
        self.assertEqual(self.fake.calls[-1], ("paged", 700))


class MarketFilterTests(unittest.TestCase):
    def test_low_volume_is_blocked(self):
        eng = {"min_volume_usdt": 5_000_000, "max_change_pct": 0}
        reason = TradingEngine._market_filter_reason(
            "XUSDT",
            {"quote_volume": 1_000_000},
            eng,
        )
        self.assertIn("volume", reason)

    def test_high_change_is_blocked(self):
        eng = {"min_volume_usdt": 0, "max_change_pct": 15}
        reason = TradingEngine._market_filter_reason(
            "XUSDT",
            {"quote_volume": 50_000_000, "change_pct": -18.5},
            eng,
        )
        self.assertIn("varia", reason)

    def test_liquid_and_calm_pair_passes(self):
        eng = {"min_volume_usdt": 5_000_000, "max_change_pct": 15}
        reason = TradingEngine._market_filter_reason(
            "XUSDT",
            {"quote_volume": 50_000_000, "change_pct": 4.2},
            eng,
        )
        self.assertEqual(reason, "")

    def test_zero_values_disable_filters(self):
        eng = {"min_volume_usdt": 0, "max_change_pct": 0}
        self.assertEqual(
            TradingEngine._market_filter_reason("XUSDT", {}, eng),
            "",
        )


class _ResumeState:
    def __init__(self) -> None:
        self.cfg = deep_merge(DEFAULTS, {"engine": {"running": False}})
        self.saves = 0
        self.logs: list[tuple[str, str]] = []

    def save_config(self) -> None:
        self.saves += 1

    async def push_snapshot(self) -> None:
        return None

    def log(self, level: str, message: str) -> None:
        self.logs.append((level, message))


class EngineResumeTests(unittest.IsolatedAsyncioTestCase):
    async def test_running_state_is_persisted_once(self):
        state = _ResumeState()
        engine = TradingEngine(state)  # type: ignore[arg-type]
        engine._persist_running(True)
        self.assertTrue(state.cfg["engine"]["running"])
        self.assertEqual(state.saves, 1)
        engine._persist_running(True)
        self.assertEqual(state.saves, 1, "estado igual nao deve regravar")

    async def test_manual_stop_clears_desired_state(self):
        state = _ResumeState()
        state.cfg["engine"]["running"] = True
        engine = TradingEngine(state)  # type: ignore[arg-type]
        engine.running = True
        await engine.stop()
        self.assertFalse(state.cfg["engine"]["running"])

    async def test_stop_when_idle_clears_pending_resume(self):
        state = _ResumeState()
        state.cfg["engine"]["running"] = True
        engine = TradingEngine(state)  # type: ignore[arg-type]
        await engine.stop()
        self.assertFalse(state.cfg["engine"]["running"])

    async def test_shutdown_stop_keeps_desired_state(self):
        state = _ResumeState()
        state.cfg["engine"]["running"] = True
        engine = TradingEngine(state)  # type: ignore[arg-type]
        engine.running = True
        await engine.stop(announce=False, persist=False)
        self.assertTrue(
            state.cfg["engine"]["running"],
            "desligar o servidor nao pode apagar a intencao de retomar",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
