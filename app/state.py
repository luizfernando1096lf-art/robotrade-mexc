"""Shared application state: config, market cache, account and UI snapshot."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from typing import Any

from .brokers import BaseBroker, BrokerError, make_broker
from .config import DEFAULT_UNIVERSE, DEFAULTS, VERSION, deep_merge
from .db import Database, now_iso
from .mexc import MexcClient
from .strategies import analyze


class AppState:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.cfg: dict = db.get_config()
        self.mexc = MexcClient(
            base_url=self.cfg["mexc"]["base_url"],
            api_key=self.cfg["mexc"].get("api_key", ""),
            api_secret=self.cfg["mexc"].get("api_secret", ""),
        )
        self.engine = None  # set by main
        self.started_at = time.time()
        self.analysis: dict[str, dict] = {}
        self.ws_clients: set[Any] = set()
        self._tickers: dict[str, tuple[float, dict]] = {}
        self._candles: dict[tuple[str, str], tuple[float, Any]] = {}
        self._account_cache: dict[str, Any] = {}
        self._account_ts: dict[str, float] = {}
        self._snapshot: dict | None = None
        self._snapshot_ts = 0.0
        self._scanner_task: asyncio.Task | None = None
        self.log("INFO", "RoboTrade iniciado")
        self.db.ensure_paper_account(float(self.cfg["paper"].get("balance", 1000)))

    # ----------------------------------------------------------------- config
    def save_config(self, cfg: dict | None = None) -> None:
        if cfg is not None:
            self.cfg = cfg
        self.db.save_config(self.cfg)

    def reload_config(self) -> dict:
        self.cfg = self.db.get_config()
        return self.cfg

    def update_mexc_client(self) -> None:
        old = self.mexc
        self.mexc = MexcClient(
            base_url=self.cfg["mexc"]["base_url"],
            api_key=self.cfg["mexc"].get("api_key", ""),
            api_secret=self.cfg["mexc"].get("api_secret", ""),
        )
        try:
            asyncio.get_running_loop().create_task(old.close())
        except RuntimeError:
            pass

    def has_keys(self) -> bool:
        return bool(self.cfg["mexc"].get("api_key") and self.cfg["mexc"].get("api_secret"))

    def broker(self) -> BaseBroker:
        return make_broker(self.db, self.cfg, self.mexc)

    def log(self, level: str, message: str) -> None:
        self.db.add_log(level, message)
        print(f"[{now_iso()}] {level:5s} {message}", flush=True)

    def universe(self) -> list[str]:
        symbols = [s.upper() for s in self.cfg["engine"].get("universe", []) if s]
        if not symbols:
            symbols = list(DEFAULT_UNIVERSE)
        return symbols

    # ---------------------------------------------------------------- market
    async def get_tickers(self, symbols: list[str], max_age: float = 5.0) -> dict[str, dict]:
        symbols = [s.upper() for s in dict.fromkeys(symbols)]
        now = time.time()
        stale = [s for s in symbols if s not in self._tickers or now - self._tickers[s][0] > max_age]
        if stale:
            fresh = await self.mexc.tickers(stale)
            for s, data in fresh.items():
                self._tickers[s] = (now, data)
        return {s: self._tickers[s][1] for s in symbols if s in self._tickers}

    async def price_map(self, symbols: list[str], max_age: float = 5.0) -> dict[str, float]:
        tickers = await self.get_tickers(symbols, max_age=max_age)
        return {s: float(t["price"]) for s, t in tickers.items() if t.get("price")}

    async def get_candles(self, symbol: str, interval: str, limit: int = 300, max_age: float = 10.0):
        key = (symbol.upper(), interval)
        now = time.time()
        cached = self._candles.get(key)
        if cached and now - cached[0] <= max_age:
            series = cached[1]
            # Reaproveita o cache apenas se ele tiver candles suficientes para
            # o pedido atual (o gráfico pode pedir mais barras que o motor).
            if len(series) >= limit:
                return series.last(limit)
        if limit > 500:
            candles = await self.mexc.klines_paged(symbol, interval, limit)
        else:
            candles = await self.mexc.klines(symbol, interval, limit)
        self._candles[key] = (now, candles)
        return candles

    async def account(self, prices: dict[str, float] | None = None, max_age: float = 8.0) -> dict:
        mode = self.cfg["mode"]
        now = time.time()
        if mode in self._account_cache and now - self._account_ts.get(mode, 0) <= max_age:
            return self._account_cache[mode]
        if prices is None:
            positions = self.db.open_positions(mode)
            symbols = self.universe() + [p["symbol"] for p in positions]
            prices = await self.price_map(symbols)
        try:
            data = await self.broker().account(prices)
        except BrokerError as exc:
            data = {
                "currency": "USDT",
                "cash": 0.0,
                "positions_value": 0.0,
                "equity": 0.0,
                "unrealized_pnl": 0.0,
                "balances": [],
                "error": exc.args[0] if exc.args else str(exc),
            }
        except Exception as exc:  # network etc.
            data = {
                "currency": "USDT",
                "cash": 0.0,
                "positions_value": 0.0,
                "equity": 0.0,
                "unrealized_pnl": 0.0,
                "balances": [],
                "error": f"Falha ao consultar conta: {exc.__class__.__name__}",
            }
        self._account_cache[mode] = data
        self._account_ts[mode] = now
        return data

    def invalidate_account(self, mode: str | None = None) -> None:
        if mode:
            self._account_ts[mode] = 0.0
        else:
            self._account_ts.clear()

    # ---------------------------------------------------------------- stats
    def stats(self, account: dict) -> dict:
        mode = self.cfg["mode"]
        closed = self.db.closed_positions(mode, 500)
        today_start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        today = [p for p in closed if (p.get("closed_at") or "") >= today_start]
        wins = [p for p in closed if (p.get("pnl") or 0) > 0]
        losses = [p for p in closed if (p.get("pnl") or 0) <= 0]
        gross_win = sum(p["pnl"] or 0 for p in wins)
        gross_loss = abs(sum(p["pnl"] or 0 for p in losses))
        equity = float(account.get("equity") or 0)
        day_start = self.db.equity_before(mode, today_start)
        if day_start is None:
            if account.get("starting_balance"):
                day_start = float(account["starting_balance"])
            else:
                day_start = equity - sum(p.get("pnl") or 0 for p in today)
        today_pnl = equity - day_start if day_start else 0.0
        starting = float(account.get("starting_balance") or 0) or self.db.first_equity(mode) or day_start or equity
        return {
            "closed_trades": len(closed),
            "open_positions": len(self.db.open_positions(mode)),
            "win_rate": round(len(wins) / len(closed) * 100, 1) if closed else 0.0,
            "profit_factor": round(gross_win / gross_loss, 2) if gross_loss > 0 else round(gross_win, 2),
            "total_pnl": round(sum(p.get("pnl") or 0 for p in closed), 4),
            "today_pnl": round(today_pnl, 4),
            "today_pnl_pct": round(today_pnl / day_start * 100, 3) if day_start else 0.0,
            "today_trades": len(today),
            "return_pct": round((equity / starting - 1) * 100, 3) if starting else 0.0,
            "unrealized_pnl": round(float(account.get("unrealized_pnl") or 0), 4),
            "best_trade": round(max((p.get("pnl") or 0 for p in closed), default=0.0), 2),
            "worst_trade": round(min((p.get("pnl") or 0 for p in closed), default=0.0), 2),
        }

    # ------------------------------------------------------- market scanner
    async def start_scanner(self) -> None:
        if self._scanner_task is not None:
            return
        self._scanner_task = asyncio.create_task(self._scanner_loop(), name="market-scanner")

    async def _scanner_loop(self) -> None:
        await asyncio.sleep(1.2)
        while True:
            try:
                if not (self.engine and self.engine.running):
                    await self.scan_market()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.log("WARNING", f"Scanner de mercado: {exc.__class__.__name__}: {exc}")
            await asyncio.sleep(45)

    async def scan_market(self) -> None:
        """Keep the analysis cache warm even while the bot is stopped."""
        interval = self.cfg["engine"].get("timeframe", "15m")
        strategy_name = self.cfg["strategy"]["name"]
        params = self.cfg["strategy"]["params"]
        now = time.time()

        async def one(symbol: str):
            cached = self.analysis.get(symbol)
            if cached and now - float(cached.get("ts_unix", 0)) < 45:
                return
            candles = await self.get_candles(symbol, interval, 300, max_age=20)
            if len(candles) < 20:
                return
            signal = analyze(candles, strategy_name, params)
            self.analysis[symbol] = {
                "signal": signal.to_dict(),
                "ts": now_iso(),
                "ts_unix": time.time(),
                "price": float(candles.c[-1]),
                "timeframe": interval,
                "strategy": strategy_name,
            }

        await asyncio.gather(*(one(s) for s in self.universe()), return_exceptions=True)

    # -------------------------------------------------------------- snapshot
    def sanitized_config(self) -> dict:
        cfg = deep_merge(DEFAULTS, self.cfg)
        key = cfg["mexc"].get("api_key") or ""
        secret = cfg["mexc"].get("api_secret") or ""
        cfg["mexc"]["api_key"] = (key[:4] + "••••" + key[-4:]) if len(key) > 8 else ("••••" if key else "")
        cfg["mexc"].pop("api_secret", None)
        cfg["mexc"]["has_keys"] = bool(key and secret)
        return cfg

    async def build_snapshot(self, force: bool = False) -> dict:
        now = time.time()
        if not force and self._snapshot is not None and now - self._snapshot_ts < 2.0:
            return self._snapshot

        mode = self.cfg["mode"]
        positions = self.db.open_positions(mode)
        symbols = list(dict.fromkeys(self.universe() + [p["symbol"] for p in positions]))
        warnings: list[str] = []

        prices: dict[str, float] = {}
        tickers: dict[str, dict] = {}
        try:
            tickers = await self.get_tickers(symbols, max_age=6)
            prices = {s: float(t["price"]) for s, t in tickers.items() if t.get("price")}
        except Exception as exc:
            warnings.append(f"Cotações indisponíveis: {exc.__class__.__name__}")
        if not prices:
            for s, (_, t) in self._tickers.items():
                if s in symbols:
                    tickers[s] = t
                    prices[s] = float(t["price"])

        missing = [s for s in self.universe() if s not in prices]
        if missing and tickers:
            warnings.append(
                "Sem cotação na MEXC para: " + ", ".join(missing) + ". Remova o par da watchlist ou verifique o ticker."
            )

        account = await self.account(prices)
        if account.get("error"):
            warnings.append(account["error"])

        open_with_price = []
        for p in positions:
            price = prices.get(p["symbol"], float(p["entry_price"]))
            value = p["qty"] * price
            pnl = value - float(p["quote_invested"])
            open_with_price.append(
                {
                    **p,
                    "price": round(price, 8),
                    "value": round(value, 6),
                    "pnl": round(pnl, 6),
                    "pnl_pct": round(pnl / float(p["quote_invested"]) * 100, 3) if p["quote_invested"] else 0.0,
                    "age_hours": round(
                        (datetime.now(UTC) - datetime.fromisoformat(p["opened_at"])).total_seconds() / 3600,
                        2,
                    )
                    if p.get("opened_at")
                    else None,
                    "stop_pct": round((p["stop_price"] / price - 1) * 100, 3)
                    if p.get("stop_price") and price
                    else None,
                    "take_pct": round((p["take_price"] / price - 1) * 100, 3)
                    if p.get("take_price") and price
                    else None,
                }
            )

        watchlist = []
        for symbol in self.universe():
            if not prices.get(symbol):
                continue
            t = tickers.get(symbol) or {}
            analysis = self.analysis.get(symbol) or {}
            position = next((p for p in open_with_price if p["symbol"] == symbol), None)
            watchlist.append(
                {
                    "symbol": symbol,
                    "base": symbol.replace("USDT", ""),
                    "price": round(float(prices.get(symbol, 0)), 8),
                    "change_pct": round(float(t.get("change_pct", 0)), 3),
                    "quote_volume": float(t.get("quote_volume", 0)),
                    "signal": analysis.get("signal"),
                    "analysis_ts": analysis.get("ts"),
                    "position": position,
                }
            )

        warnings_out = list(warnings)
        if mode == "real" and not self.has_keys():
            warnings_out.append("Modo real selecionado sem API key/secret configuradas.")
        if mode == "real" and not self.cfg["engine"].get("live_enabled"):
            warnings_out.append("Modo real selecionado, mas o trading real está desativado nos controles.")

        engine_status = {
            "running": bool(self.engine and self.engine.running),
            "last_tick": self.engine.last_tick if self.engine else None,
            "last_cycle_ms": self.engine.last_cycle_ms if self.engine else None,
            "error": self.engine.last_error if self.engine else None,
            "tick_count": self.engine.tick_count if self.engine else 0,
            "interval_sec": int(self.cfg["engine"].get("interval_sec", 20)),
            "next_tick_in": self.engine.next_tick_in() if self.engine else None,
            "paused_reason": self.engine.paused_reason if self.engine else None,
        }

        snapshot = {
            "mode": mode,
            "engine": engine_status,
            "config": self.sanitized_config(),
            "account": account,
            "stats": self.stats(account),
            "positions": open_with_price,
            "watchlist": watchlist,
            "trades": self.db.recent_trades(mode, 60),
            "equity": self.db.equity_history(mode, 360),
            "logs": self.db.recent_logs(60),
            "warnings": warnings_out,
            "server_time": now_iso(),
            "version": VERSION,
        }
        self._snapshot = snapshot
        self._snapshot_ts = now
        return snapshot

    async def push_snapshot(self) -> None:
        if not self.ws_clients:
            return
        try:
            snap = await self.build_snapshot(force=True)
        except Exception as exc:
            self.log("ERROR", f"Falha ao montar snapshot: {exc}")
            return
        await self.broadcast({"type": "snapshot", "data": snap})

    async def broadcast(self, payload: dict) -> None:
        dead = []
        for ws in list(self.ws_clients):
            try:
                await asyncio.wait_for(ws.send_json(payload), timeout=3)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.ws_clients.discard(ws)

    async def shutdown(self) -> None:
        if self._scanner_task is not None:
            self._scanner_task.cancel()
            try:
                await self._scanner_task
            except (asyncio.CancelledError, Exception):
                pass
            self._scanner_task = None
        if self.engine:
            # Nao sobrescreve o estado desejado: se estava rodando, deve retomar
            # automaticamente no proximo inicio do servidor.
            await self.engine.stop(announce=False, persist=False)
        await self.mexc.close()
