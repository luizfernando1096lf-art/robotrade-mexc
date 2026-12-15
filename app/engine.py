"""Autonomous trading loop: analysis, entries, exits and risk controls."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime

from .brokers import BrokerError
from .db import now_iso
from .state import AppState
from .strategies import analyze


class TradingEngine:
    def __init__(self, state: AppState) -> None:
        self.state = state
        self.running = False
        self.last_tick: str | None = None
        self.last_cycle_ms: int | None = None
        self.last_error: str | None = None
        self.tick_count = 0
        self.paused_reason: str | None = None
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self._cooldowns: dict[str, float] = {}
        self._last_equity_snap = 0.0
        self._log_guard: dict[str, float] = {}

    # ------------------------------------------------------------------ control
    def _persist_running(self, running: bool) -> None:
        """Guarda o estado desejado para retomar o robô após reiniciar o servidor."""
        cfg = self.state.cfg
        if bool(cfg["engine"].get("running")) == running:
            return
        cfg["engine"]["running"] = running
        self.state.save_config()

    async def start(self) -> None:
        if self.running:
            return
        cfg = self.state.cfg
        if cfg["mode"] == "real":
            if not self.state.has_keys():
                raise ValueError("Configure a API key e o secret da MEXC antes de operar no modo real.")
            if not cfg["engine"].get("live_enabled"):
                raise ValueError("Ative o trading real (confirmar) antes de iniciar o robô no modo real.")
        self.running = True
        self._stop.clear()
        self.last_error = None
        self._persist_running(True)
        self.state.log(
            "INFO",
            f"Robô iniciado em modo {cfg['mode'].upper()} · {cfg['engine']['timeframe']} · "
            f"{cfg['strategy']['name']} · {len(self.state.universe())} pares",
        )
        self._task = asyncio.create_task(self._loop(), name="trading-engine")

    async def stop(self, announce: bool = True, persist: bool = True) -> None:
        if not self.running and self._task is None:
            if persist:
                self._persist_running(False)
            return
        self.running = False
        if persist:
            self._persist_running(False)
        self._stop.set()
        task = self._task
        self._task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        if announce:
            self.state.log("INFO", "Robô parado")
        await self.state.push_snapshot()

    def next_tick_in(self) -> int | None:
        if not self.running or not self.last_tick:
            return None
        interval = int(self.state.cfg["engine"].get("interval_sec", 20))
        try:
            elapsed = (datetime.now(UTC) - datetime.fromisoformat(self.last_tick)).total_seconds()
        except ValueError:
            return interval
        return max(0, int(interval - elapsed))

    # --------------------------------------------------------------------- loop
    async def _loop(self) -> None:
        try:
            while self.running:
                started = time.perf_counter()
                try:
                    await self.tick()
                    self.last_error = None
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self.last_error = f"{exc.__class__.__name__}: {exc}"
                    self._log_throttled(f"engine-err:{exc}", "ERROR", f"Erro no ciclo do robô: {exc}", 60)
                self.last_cycle_ms = int((time.perf_counter() - started) * 1000)
                self.last_tick = now_iso()
                self.tick_count += 1
                # Mesmo quando o tick sai cedo (sem caixa, posições cheias,
                # limite diário), a curva de equity precisa continuar sendo
                # registrada para manter a base do limite de perda diária.
                await self._snapshot_equity()
                await self.state.push_snapshot()
                interval = max(5, int(self.state.cfg["engine"].get("interval_sec", 20)))
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=interval)
                except TimeoutError:
                    pass
        except asyncio.CancelledError:
            pass
        finally:
            self.running = False

    def _log_throttled(self, key: str, level: str, message: str, seconds: float = 300) -> None:
        now = time.time()
        if now - self._log_guard.get(key, 0) >= seconds:
            self._log_guard[key] = now
            self.state.log(level, message)

    # --------------------------------------------------------------------- tick
    async def tick(self) -> None:
        state = self.state
        cfg = state.cfg
        mode = cfg["mode"]
        eng = cfg["engine"]
        timeframe = eng.get("timeframe", "15m")
        self.paused_reason = None

        positions = state.db.open_positions(mode)
        symbols = list(dict.fromkeys(state.universe() + [p["symbol"] for p in positions]))
        try:
            tickers = await state.get_tickers(symbols, max_age=0)
        except Exception as exc:
            raise RuntimeError(f"Falha ao obter cotações: {exc}") from exc
        prices = {s: float(t["price"]) for s, t in tickers.items() if t.get("price")}
        if not prices:
            raise RuntimeError("Nenhuma cotação disponível na MEXC")

        analyses = await self._analyze_all(symbols, timeframe)

        # ---------------------------------------------------------- manage exits
        for pos in positions:
            price = prices.get(pos["symbol"])
            if not price:
                continue
            try:
                await self._manage_position(pos, price, analyses.get(pos["symbol"]))
            except Exception as exc:
                self._log_throttled(
                    f"manage:{pos['id']}",
                    "ERROR",
                    f"Falha ao gerenciar {pos['symbol']}: {exc}",
                    120,
                )

        # -------------------------------------------------------------- entries
        open_positions = state.db.open_positions(mode)
        max_positions = int(eng.get("max_open_positions", 4))

        if self.tick_count and self.tick_count % 15 == 0:
            buys = sum(1 for s in analyses.values() if s and s.action == "buy")
            sells = sum(1 for s in analyses.values() if s and s.action == "sell")
            neutral = max(0, len(analyses) - buys - sells)
            cooling = sum(1 for s in analyses if self._cooldowns.get(s, 0) > time.time())
            best_symbol, best = max(
                ((sym, sig) for sym, sig in analyses.items() if sig),
                key=lambda kv: kv[1].score,
                default=(None, None),
            )
            hint = f" · melhor: {best_symbol} {best.score:.0f}/100 — {best.reason}" if best and not buys else ""
            state.log(
                "INFO",
                f"Análise {timeframe}: {buys} compra(s), {sells} venda(s), {neutral} neutro(s) · "
                f"{len(open_positions)}/{max_positions} posições · {cooling} em cooldown{hint}",
            )

        if len(open_positions) >= max_positions:
            return

        equity = None
        cash_available = None
        if mode == "real":
            account = await state.account(prices, max_age=0)
            if account.get("error"):
                self._log_throttled("acct-err", "ERROR", account["error"], 120)
                return
            equity = float(account.get("equity") or 0)
            cash_available = float(account.get("cash") or 0)
        else:
            account = await state.broker().account(prices)
            equity = float(account.get("equity") or 0)
            cash_available = float(account.get("cash") or 0)

        if equity <= 0 or cash_available <= 0:
            self._log_throttled("no-cash", "WARNING", "Sem saldo disponível para operar", 300)
            return

        equity, cash_available, remaining = self._apply_capital_limit(equity, cash_available, open_positions, eng)
        min_quote = float(eng.get("min_quote_amount", 5.0))
        if remaining is not None and remaining < min_quote:
            self._log_throttled(
                "capital-empty",
                "INFO",
                "Capital do robô alocado: restante abaixo do valor mínimo por compra",
                900,
            )
            return

        blocked, reason = self._daily_loss_blocked(mode, equity)
        if blocked:
            self.paused_reason = reason
            self._log_throttled("daily-loss", "WARNING", reason, 1800)
            return

        held = {p["symbol"] for p in open_positions}
        candidates = [
            (symbol, sig) for symbol, sig in analyses.items() if sig and sig.action == "buy" and symbol not in held
        ]
        candidates.sort(key=lambda item: item[1].score, reverse=True)

        for symbol, sig in candidates:
            if len(open_positions) >= max_positions:
                break
            if symbol in self._cooldowns and time.time() < self._cooldowns[symbol]:
                continue
            blocked_reason = self._market_filter_reason(symbol, tickers.get(symbol) or {}, eng)
            if blocked_reason:
                self._log_throttled(
                    f"filter:{symbol}",
                    "INFO",
                    f"Compra {symbol} ignorada: {blocked_reason}",
                    1800,
                )
                continue
            price = prices.get(symbol)
            if not price:
                continue
            atr_v = sig.indicators.get("atr")
            plan = self._size_position(equity, cash_available, price, atr_v, cfg)
            if plan is None:
                continue
            quote, stop, take, qty = plan
            if qty * price < float(eng.get("min_quote_amount", 5.0)):
                self._log_throttled(
                    "min-notional",
                    "WARNING",
                    "Sinal de compra ignorado: valor abaixo do mínimo configurado",
                    900,
                )
                continue
            if quote > cash_available:
                quote = cash_available * 0.99
                if quote < float(eng.get("min_quote_amount", 5.0)):
                    continue
            try:
                position = await state.broker().buy(
                    symbol,
                    quote,
                    price,
                    strategy=cfg["strategy"]["name"],
                    stop_price=stop,
                    take_price=take,
                    reason=sig.reason,
                    note=f"Sinal {sig.score:.0f}/100 · {sig.reason}",
                )
            except BrokerError as exc:
                self._log_throttled(f"buy:{symbol}", "ERROR", f"Compra {symbol} falhou: {exc}", 60)
                continue
            cash_available -= float(position.get("quote_invested") or quote)
            open_positions.append(position)
            state.invalidate_account(mode)
            state.log(
                "TRADE",
                f"COMPRA {symbol} · {quote:.2f} USDT @ {float(position.get('entry_price', price)):.6f} · "
                f"confiança {sig.score:.0f}",
            )
            await self._snapshot_equity(force=True)

        await self._snapshot_equity()
        if self.tick_count and self.tick_count % 200 == 0:
            state.db.prune()

    async def _analyze_all(self, symbols: list[str], timeframe: str):
        state = self.state
        cfg = state.cfg
        strategy_name = cfg["strategy"]["name"]
        params = cfg["strategy"]["params"]

        async def one(symbol: str):
            candles = await state.get_candles(symbol, timeframe, 300, max_age=5)
            signal = analyze(candles, strategy_name, params)
            state.analysis[symbol] = {
                "signal": signal.to_dict(),
                "ts": now_iso(),
                "ts_unix": time.time(),
                "price": float(candles.c[-1]) if len(candles) else None,
                "timeframe": timeframe,
                "strategy": strategy_name,
            }
            return signal

        results = await asyncio.gather(*(one(s) for s in symbols), return_exceptions=True)
        out = {}
        for symbol, res in zip(symbols, results, strict=True):
            if isinstance(res, BaseException):
                self._log_throttled(
                    f"analysis:{symbol}",
                    "WARNING",
                    f"Análise de {symbol} indisponível: {res}",
                    300,
                )
            else:
                out[symbol] = res
        return out

    async def _manage_position(self, pos: dict, price: float, signal) -> None:
        state = self.state
        cfg = state.cfg
        risk = cfg["risk"]
        updates: dict = {}
        stop = float(pos["stop_price"]) if pos.get("stop_price") else None
        take = float(pos["take_price"]) if pos.get("take_price") else None
        entry = float(pos.get("entry_price") or 0)
        tp_pct = max(0.0, float(risk.get("take_profit_pct", 0) or 0)) / 100.0
        if tp_pct > 0 and entry > 0:
            # Alvo fixo configurado: aplica também a posições já abertas.
            take = entry * (1 + tp_pct)
        trail_high = float(pos.get("trail_high") or entry)
        if price > trail_high:
            trail_high = price
            updates["trail_high"] = price
        activation_pct = max(0.0, float(risk.get("trailing_activation_pct", 0) or 0)) / 100.0
        gain_pct = (price / entry - 1) if entry > 0 else 0.0
        trailing_on = activation_pct <= 0 or gain_pct >= activation_pct
        if risk.get("use_trailing") and float(risk.get("trailing_stop_pct", 0)) > 0 and trailing_on:
            new_stop = trail_high * (1 - float(risk["trailing_stop_pct"]) / 100.0)
            if stop is None or new_stop > stop:
                stop = new_stop
                updates["stop_price"] = round(new_stop, 10)
        if updates:
            state.db.update_position(pos["id"], **updates)
            pos.update(updates)

        age_hours = 0.0
        try:
            age_hours = (datetime.now(UTC) - datetime.fromisoformat(pos["opened_at"])).total_seconds() / 3600
        except (ValueError, TypeError):
            pass

        reason = None
        if stop is not None and price <= stop:
            reason = "Stop loss / trailing"
        elif take is not None and price >= take:
            reason = "Take profit"
        elif float(risk.get("max_holding_hours", 0)) > 0 and age_hours >= float(risk["max_holding_hours"]):
            reason = "Tempo máximo em posição"
        elif signal is not None and signal.action == "sell":
            reason = f"Sinal de saída: {signal.reason}"
        if reason:
            await self.close_position(pos["id"], reason)

    async def close_position(self, position_id: int, reason: str) -> bool:
        state = self.state
        cfg = state.cfg
        mode = cfg["mode"]
        pos = state.db.get_position(position_id)
        if not pos or pos["status"] != "open" or pos.get("mode") != mode:
            # Nunca fecha uma posição com o broker do modo errado.
            return False
        prices = await state.price_map([pos["symbol"]], max_age=0)
        price = prices.get(pos["symbol"])
        if not price:
            self._log_throttled(
                f"close-price:{pos['symbol']}",
                "ERROR",
                f"Sem preço para fechar {pos['symbol']}",
                60,
            )
            return False
        try:
            closed = await state.broker().sell(pos, price, reason=reason)
        except Exception as exc:
            self._log_throttled(
                f"close:{position_id}",
                "ERROR",
                f"Falha ao vender {pos['symbol']}: {exc}",
                30,
            )
            return False
        state.invalidate_account(mode)
        pnl = float(closed.get("pnl") or 0)
        state.log(
            "TRADE",
            f"VENDA {pos['symbol']} @ {float(closed.get('exit_price') or price):.6f} · PnL {pnl:+.2f} USDT · {reason}",
        )
        cooldown_default = float(cfg["engine"].get("cooldown_minutes", 0))
        cooldown_profit = float(cfg["engine"].get("cooldown_profit_minutes", cooldown_default))
        cooldown = cooldown_profit if reason == "Take profit" else cooldown_default
        if cooldown > 0:
            self._cooldowns[pos["symbol"]] = time.time() + cooldown * 60
            label = "stop" if reason.lower().startswith("stop") else ("lucro" if reason == "Take profit" else "saída")
            state.log("INFO", f"{pos['symbol']} em cooldown por {cooldown:.0f} min após {label}")
        await self._snapshot_equity(force=True)
        return True

    @staticmethod
    def _market_filter_reason(symbol: str, ticker: dict, eng: dict) -> str:
        """Filtros de liquidez/volatilidade aplicados antes de comprar.

        Evita pares com pouco fluxo (que tiveram os piores resultados ao vivo)
        e movimentos de 24h exagerados (entrada tardia em pump/dump).
        """
        min_volume = float(eng.get("min_volume_usdt", 0) or 0)
        if min_volume > 0:
            volume = float(ticker.get("quote_volume") or 0)
            if volume < min_volume:
                return f"volume 24h {volume / 1_000_000:.1f}M abaixo do mínimo {min_volume / 1_000_000:.1f}M"
        max_change = float(eng.get("max_change_pct", 0) or 0)
        if max_change > 0:
            change = abs(float(ticker.get("change_pct") or 0))
            if change > max_change:
                return f"variação 24h {change:.1f}% acima do máximo {max_change:.0f}%"
        return ""

    def _apply_capital_limit(self, equity: float, cash: float, open_positions: list[dict], eng: dict):
        """Limita o capital usado pelo robô (0 = usa todo o saldo da conta)."""
        capital = float(eng.get("capital_usdt", 0) or 0)
        if capital <= 0:
            return equity, cash, None
        invested = sum(float(p.get("quote_invested") or 0) for p in open_positions)
        remaining = max(0.0, capital - invested)
        return min(equity, capital), min(cash, remaining), remaining

    def _size_position(self, equity: float, cash: float, price: float, atr_value, cfg: dict):
        risk = cfg["risk"]
        params = cfg["strategy"]["params"]
        stop_pct = max(0.05, float(risk.get("stop_loss_pct", 2.0))) / 100.0
        atr_mult = max(0.1, float(params.get("atr_mult", 2.0)))
        rr = max(0.2, float(params.get("reward_risk", 2.0)))
        try:
            atr_f = float(atr_value) if atr_value is not None else 0.0
        except (TypeError, ValueError):
            atr_f = 0.0
        stop_dist = max(atr_f * atr_mult, price * stop_pct)
        if stop_dist <= 0:
            return None
        risk_amount = equity * max(0.01, float(risk.get("risk_per_trade_pct", 1.0))) / 100.0
        qty = risk_amount / stop_dist
        max_pos_pct = max(0.1, float(risk.get("max_position_pct", 25.0))) / 100.0
        qty = min(qty, equity * max_pos_pct / price)
        qty = min(qty, cash * 0.985 / price)
        qty = min(qty, cash / price)
        if qty <= 0:
            return None
        quote = qty * price
        max_quote = float(cfg["engine"].get("max_quote_amount", 0) or 0)
        if max_quote > 0 and quote > max_quote:
            quote = max_quote
            qty = quote / price
        stop = price - stop_dist
        tp_pct = max(0.0, float(risk.get("take_profit_pct", 0) or 0)) / 100.0
        if tp_pct > 0:
            take = price * (1 + tp_pct)
        else:
            take = price + stop_dist * rr
        return quote, round(stop, 10), round(take, 10), qty

    def _daily_loss_blocked(self, mode: str, equity: float) -> tuple[bool, str]:
        limit = float(self.state.cfg["engine"].get("max_daily_loss_pct", 0) or 0)
        if limit <= 0 or equity <= 0:
            return False, ""
        today_start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        db = self.state.db
        base = db.equity_before(mode, today_start)
        if not base and mode == "paper":
            base = db.get_paper_starting_balance() or None
        if not base:
            base = db.first_equity(mode)
        if not base:
            return False, ""
        pct = (equity / base - 1) * 100
        if pct <= -limit:
            return True, (
                f"Limite de perda diária atingido ({pct:.2f}% / -{limit:.1f}%). Novas entradas bloqueadas até amanhã."
            )
        return False, ""

    async def record_equity(self, force: bool = True) -> None:
        """Public helper so manual trades also appear on the equity curve."""
        await self._snapshot_equity(force=force)

    async def _snapshot_equity(self, force: bool = False) -> None:
        state = self.state
        mode = state.cfg["mode"]
        now = time.time()
        if not force and now - self._last_equity_snap < 300:
            return
        try:
            positions = state.db.open_positions(mode)
            symbols = list(dict.fromkeys(state.universe() + [p["symbol"] for p in positions]))
            prices = await state.price_map(symbols, max_age=10)
            account = await state.account(prices)
            if account.get("error"):
                return
            state.db.add_equity(
                mode,
                float(account.get("equity") or 0),
                float(account.get("cash") or 0),
                float(account.get("positions_value") or 0),
            )
            self._last_equity_snap = now
        except Exception as exc:
            self._log_throttled("equity-snap", "WARNING", f"Falha ao registrar equity: {exc}", 300)
