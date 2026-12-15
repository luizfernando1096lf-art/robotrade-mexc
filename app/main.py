"""FastAPI application: REST API, WebSocket feed and the web dashboard."""

from __future__ import annotations

import asyncio
import math
import re
import time
from contextlib import asynccontextmanager

from fastapi import Body, FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .backtest import run_backtest
from .config import APP_NAME, TIMEFRAMES, VERSION, WEB_DIR, clamp, deep_merge
from .db import Database
from .engine import TradingEngine
from .indicators import atr
from .mexc import MexcError
from .state import AppState
from .strategies import REGISTRY, strategy_catalog

SYMBOL_RE = re.compile(r"^[A-Z0-9]{4,24}$")
runtime: AppState | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global runtime
    db = Database()
    state = AppState(db)
    state.engine = TradingEngine(state)
    runtime = state
    app.state.rt = state
    db.prune()
    await state.start_scanner()
    if state.cfg["engine"].get("running"):
        try:
            await state.engine.start()
        except ValueError as exc:
            state.log("WARNING", f"Robô não retomou automaticamente: {exc}")
        except Exception as exc:  # noqa: BLE001
            state.log("ERROR", f"Falha ao retomar o robô automaticamente: {exc}")
    try:
        yield
    finally:
        await state.shutdown()
        db.close()


app = FastAPI(title=APP_NAME, version=VERSION, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")


def rt() -> AppState:
    if runtime is None:
        raise HTTPException(500, "Aplicação não inicializada")
    return runtime


@app.exception_handler(MexcError)
async def mexc_error_handler(request: Request, exc: MexcError):
    return JSONResponse(
        status_code=502,
        content={"detail": f"MEXC: {exc.message}", "code": exc.code},
    )


# --------------------------------------------------------------------- pages
@app.get("/")
async def index():
    return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/health")
async def health():
    return {"ok": True, "app": APP_NAME, "version": VERSION, "time": time.time()}


# --------------------------------------------------------------------- state
@app.get("/api/state")
async def get_state(force: bool = False):
    return await rt().build_snapshot(force=force)


@app.get("/api/config")
async def get_config():
    state = rt()
    return {
        "config": state.sanitized_config(),
        "strategies": strategy_catalog(),
        "timeframes": list(TIMEFRAMES.keys()),
        "modes": ["paper", "real"],
    }


@app.put("/api/settings")
async def update_settings(payload: dict = Body(...)):
    state = rt()
    cfg = deep_merge(state.cfg, {})
    mexc_changed = False
    try:
        if "engine" in payload:
            src = payload["engine"]
            eng = cfg["engine"]
            if "interval_sec" in src:
                eng["interval_sec"] = int(clamp(float(src["interval_sec"]), 5, 3600))
            if "timeframe" in src:
                tf = str(src["timeframe"])
                if tf not in TIMEFRAMES:
                    raise ValueError("Timeframe inválido")
                eng["timeframe"] = tf
            if "max_open_positions" in src:
                eng["max_open_positions"] = int(clamp(float(src["max_open_positions"]), 1, 50))
            if "cooldown_minutes" in src:
                eng["cooldown_minutes"] = int(clamp(float(src["cooldown_minutes"]), 0, 1440))
            if "cooldown_profit_minutes" in src:
                eng["cooldown_profit_minutes"] = int(clamp(float(src["cooldown_profit_minutes"]), 0, 1440))
            if "min_quote_amount" in src:
                eng["min_quote_amount"] = float(clamp(float(src["min_quote_amount"]), 1, 100000))
            if "max_quote_amount" in src:
                eng["max_quote_amount"] = float(clamp(float(src["max_quote_amount"]), 0, 1_000_000))
            if "min_volume_usdt" in src:
                eng["min_volume_usdt"] = float(clamp(float(src["min_volume_usdt"]), 0, 2_000_000_000))
            if "max_change_pct" in src:
                eng["max_change_pct"] = float(clamp(float(src["max_change_pct"]), 0, 100))
            if "capital_usdt" in src:
                eng["capital_usdt"] = float(clamp(float(src["capital_usdt"]), 0, 10_000_000))
            if (eng.get("max_quote_amount") or 0) > 0 and eng["max_quote_amount"] < eng.get("min_quote_amount", 0):
                raise ValueError("Valor máximo por compra deve ser maior ou igual ao mínimo")
            if "max_daily_loss_pct" in src:
                eng["max_daily_loss_pct"] = float(clamp(float(src["max_daily_loss_pct"]), 0, 100))
            if "live_enabled" in src:
                live = bool(src["live_enabled"])
                if live and not cfg["engine"].get("live_enabled"):
                    if str(src.get("confirm", "")).upper() != "REAL":
                        raise ValueError("Confirmação 'REAL' obrigatória para ativar o trading real")
                eng["live_enabled"] = live
            if "universe" in src:
                raw = src["universe"]
                if isinstance(raw, str):
                    raw = [s.strip() for s in raw.replace(";", ",").split(",")]
                universe = []
                for item in raw or []:
                    sym = str(item).upper().strip()
                    if not sym:
                        continue
                    if not SYMBOL_RE.match(sym):
                        raise ValueError(f"Par inválido: {sym}")
                    if not sym.endswith("USDT"):
                        raise ValueError(f"Apenas pares USDT são suportados: {sym}")
                    if sym not in universe:
                        universe.append(sym)
                if len(universe) > 60:
                    raise ValueError("Máximo de 60 pares na lista")
                if not universe:
                    raise ValueError("Informe ao menos um par")
                try:
                    available = {s["symbol"] for s in await state.mexc.symbols("USDT")}
                except Exception:
                    available = None
                if available:
                    unknown = [s for s in universe if s not in available]
                    if unknown:
                        raise ValueError("Par(es) não encontrados na MEXC: " + ", ".join(unknown))
                eng["universe"] = universe

        if "strategy" in payload:
            src = payload["strategy"]
            if "name" in src:
                if src["name"] not in REGISTRY:
                    raise ValueError("Estratégia desconhecida")
                cfg["strategy"]["name"] = src["name"]
            if "params" in src:
                params = cfg["strategy"]["params"]
                bounds = {
                    "ema_fast": (2, 200, int),
                    "ema_slow": (3, 400, int),
                    "trend_ema": (5, 400, int),
                    "rsi_period": (2, 50, int),
                    "rsi_max": (50, 95, float),
                    "rsi_min": (5, 45, float),
                    "rsi_exit": (50, 95, float),
                    "pullback_rsi_min": (30, 90, float),
                    "atr_period": (2, 50, int),
                    "atr_mult": (0.2, 10, float),
                    "reward_risk": (0.3, 10, float),
                    "donchian": (5, 100, int),
                    "donchian_exit": (2, 50, int),
                    "volume_mult": (0.2, 10, float),
                    "min_atr_pct": (0, 50, float),
                }
                for key, (lo, hi, cast) in bounds.items():
                    if key in src["params"]:
                        params[key] = cast(clamp(float(src["params"][key]), lo, hi))
                if "use_trend_filter" in src["params"]:
                    params["use_trend_filter"] = bool(src["params"]["use_trend_filter"])
                if "use_pullback" in src["params"]:
                    params["use_pullback"] = bool(src["params"]["use_pullback"])
                if params["ema_fast"] >= params["ema_slow"]:
                    raise ValueError("EMA rápida deve ser menor que a EMA lenta")
                if params["rsi_min"] >= params["rsi_exit"]:
                    raise ValueError("RSI de entrada deve ser menor que o RSI de saída")

        if "risk" in payload:
            src = payload["risk"]
            risk = cfg["risk"]
            for key, (lo, hi) in {
                "risk_per_trade_pct": (0.05, 10),
                "max_position_pct": (1, 100),
                "stop_loss_pct": (0.2, 20),
                "take_profit_pct": (0, 20),
                "trailing_stop_pct": (0, 20),
                "trailing_activation_pct": (0, 20),
                "max_holding_hours": (0, 720),
            }.items():
                if key in src:
                    risk[key] = float(clamp(float(src[key]), lo, hi))
            if "use_trailing" in src:
                risk["use_trailing"] = bool(src["use_trailing"])

        if "paper" in payload:
            src = payload["paper"]
            paper = cfg["paper"]
            if "balance" in src:
                paper["balance"] = float(clamp(float(src["balance"]), 10, 1_000_000))
            if "fee_pct" in src:
                paper["fee_pct"] = float(clamp(float(src["fee_pct"]), 0, 2))
            if "slippage_bps" in src:
                paper["slippage_bps"] = float(clamp(float(src["slippage_bps"]), 0, 200))

        if "mexc" in payload:
            src = payload["mexc"]
            for key in ("api_key", "api_secret"):
                if key in src:
                    value = str(src[key] or "").strip()
                    if "•" in value or not value:
                        continue
                    cfg["mexc"][key] = value
                    mexc_changed = True
            if "base_url" in src and src["base_url"]:
                base = str(src["base_url"]).strip().rstrip("/")
                if not base.startswith("https://"):
                    raise ValueError("A URL da API deve usar https://")
                if base != cfg["mexc"].get("base_url"):
                    mexc_changed = True
                cfg["mexc"]["base_url"] = base

        if "ui" in payload and "default_symbol" in payload["ui"]:
            sym = str(payload["ui"]["default_symbol"]).upper()
            if SYMBOL_RE.match(sym):
                cfg["ui"]["default_symbol"] = sym

    except (TypeError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc

    state.save_config(cfg)
    if mexc_changed:
        # Rebuild the client from the freshly saved config (not the previous one).
        state.update_mexc_client()
        state.invalidate_account()
        state.log("INFO", "Credenciais da MEXC atualizadas")
    allowed = set(cfg["engine"]["universe"])
    state.analysis = {k: v for k, v in state.analysis.items() if k in allowed}
    if "engine" in payload and "timeframe" in payload["engine"]:
        state.analysis.clear()
        state._candles.clear()
    if "strategy" in payload:
        state.analysis.clear()
    state._snapshot_ts = 0  # force refresh
    await state.push_snapshot()
    return {"ok": True, "config": state.sanitized_config()}


@app.post("/api/mode")
async def set_mode(payload: dict = Body(...)):
    state = rt()
    mode = str(payload.get("mode", "")).lower()
    if mode not in ("paper", "real"):
        raise HTTPException(400, "Modo inválido")
    if mode == "real" and str(payload.get("confirm", "")).upper() != "REAL":
        raise HTTPException(400, "Digite REAL para confirmar a troca para o modo real")
    if state.engine and state.engine.running:
        await state.engine.stop(announce=False)
    state.cfg["mode"] = mode
    state.save_config()
    state.invalidate_account()
    state._snapshot_ts = 0
    state.log("INFO", f"Modo alterado para {mode.upper()}")
    await state.push_snapshot()
    return {"ok": True, "mode": mode}


# -------------------------------------------------------------------- engine
@app.post("/api/engine/start")
async def engine_start():
    state = rt()
    try:
        await state.engine.start()
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    await state.push_snapshot()
    return {"ok": True, "running": state.engine.running}


@app.post("/api/engine/stop")
async def engine_stop():
    state = rt()
    await state.engine.stop()
    return {"ok": True, "running": state.engine.running}


# -------------------------------------------------------------------- market
@app.get("/api/market/candles")
async def market_candles(
    symbol: str = Query(...),
    interval: str = Query("15m"),
    limit: int = Query(300, ge=20, le=1000),
):
    state = rt()
    symbol = symbol.upper()
    if not SYMBOL_RE.match(symbol):
        raise HTTPException(400, "Par inválido")
    if interval not in TIMEFRAMES:
        raise HTTPException(400, "Timeframe inválido")
    candles = await state.get_candles(symbol, interval, limit, max_age=5)
    if len(candles) == 0:
        raise HTTPException(404, f"Sem dados para {symbol}")
    from .strategies import chart_overlays

    signal = None
    try:
        from .strategies import analyze

        sig = analyze(candles, state.cfg["strategy"]["name"], state.cfg["strategy"]["params"])
        signal = sig.to_dict()
    except Exception:
        pass
    ticker = {}
    try:
        ticker = (await state.get_tickers([symbol], max_age=3)).get(symbol, {})
    except Exception:
        pass
    return {
        **candles.to_dict(),
        "overlays": chart_overlays(candles, state.cfg["strategy"]["params"]),
        "signal": signal,
        "ticker": ticker,
    }


@app.get("/api/market/search")
async def market_search(q: str = Query("", min_length=0), limit: int = Query(20, ge=1, le=50)):
    state = rt()
    try:
        symbols = await state.mexc.symbols("USDT")
    except MexcError as exc:
        raise HTTPException(502, f"MEXC: {exc.message}") from exc
    query = q.upper().strip()
    found = [s for s in symbols if query in s["symbol"]] if query else symbols
    return {"symbols": found[:limit]}


@app.get("/api/market/top")
async def market_top(
    limit: int = Query(25, ge=3, le=60),
    min_volume: float = Query(3_000_000, ge=0),
    max_change: float = Query(20.0, ge=1, le=200),
):
    """Pares USDT com maior fluxo 24h, filtrando stablecoins e extremos."""
    state = rt()
    try:
        items = await state.mexc.top_symbols(
            limit=limit,
            min_quote_volume=min_volume,
            max_abs_change=max_change,
        )
    except MexcError as exc:
        raise HTTPException(502, f"MEXC: {exc.message}") from exc
    return {"symbols": items, "count": len(items)}


@app.post("/api/trade/manual")
async def manual_trade(payload: dict = Body(...)):
    state = rt()
    side = str(payload.get("side", "")).lower()
    symbol = str(payload.get("symbol", "")).upper()
    if side not in ("buy", "sell"):
        raise HTTPException(400, "Lado inválido")
    if not SYMBOL_RE.match(symbol):
        raise HTTPException(400, "Par inválido")
    mode = state.cfg["mode"]
    if mode == "real":
        if not state.has_keys():
            raise HTTPException(400, "Configure as credenciais da MEXC")
        if not state.cfg["engine"].get("live_enabled"):
            raise HTTPException(400, "Trading real desativado nas configurações")
    prices = await state.price_map([symbol], max_age=0)
    price = prices.get(symbol)
    if not price:
        raise HTTPException(400, f"Preço indisponível para {symbol}")

    if side == "sell":
        pos = state.db.find_open_position(mode, symbol)
        if not pos:
            raise HTTPException(400, f"Não há posição aberta em {symbol}")
        ok = await state.engine.close_position(pos["id"], "Venda manual")
        if not ok:
            raise HTTPException(502, "Falha ao executar a venda")
        state._snapshot_ts = 0
        await state.push_snapshot()
        return {"ok": True, "closed": pos["id"]}

    try:
        quote = float(payload.get("quote_amount") or 0)
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, "Valor inválido") from exc
    account = await state.account(prices, max_age=0)
    if account.get("error"):
        raise HTTPException(502, account["error"])
    cash = float(account.get("cash") or 0)
    if quote <= 0:
        quote = min(cash, 20.0)
    if quote > cash:
        raise HTTPException(400, f"Saldo insuficiente ({cash:.2f} USDT)")
    min_quote = float(state.cfg["engine"].get("min_quote_amount", 5))
    if quote < min_quote:
        raise HTTPException(400, f"Valor mínimo: {min_quote:.2f} USDT")
    max_quote = float(state.cfg["engine"].get("max_quote_amount", 0) or 0)
    if max_quote > 0 and quote > max_quote:
        raise HTTPException(400, f"Valor máximo por compra: {max_quote:.2f} USDT")
    capital = float(state.cfg["engine"].get("capital_usdt", 0) or 0)
    if capital > 0:
        invested = sum(float(p.get("quote_invested") or 0) for p in state.db.open_positions(mode))
        remaining = capital - invested
        if remaining < min_quote:
            raise HTTPException(
                400,
                f"Capital do robô esgotado: restam {max(0.0, remaining):.2f} de {capital:.2f} USDT",
            )
        if quote > remaining:
            raise HTTPException(
                400,
                f"Capital do robô insuficiente: restam {remaining:.2f} de {capital:.2f} USDT",
            )

    risk = state.cfg["risk"]
    params = state.cfg["strategy"]["params"]
    stop_pct = max(0.05, float(risk.get("stop_loss_pct", 2) or 0)) / 100.0
    atr_mult = max(0.1, float(params.get("atr_mult", 2.0) or 0))
    # Mesma lógica de distância de stop usada pelo motor (ATR com piso em %),
    # para a compra manual não nascer com um stop mais apertado que o automático.
    atr_value = ((state.analysis.get(symbol) or {}).get("signal") or {}).get("indicators", {}).get("atr")
    if atr_value is None:
        try:
            timeframe = state.cfg["engine"].get("timeframe", "60m")
            candles = await state.get_candles(symbol, timeframe, 120)
            if len(candles) > 15:
                atr_value = float(atr(candles.h, candles.l, candles.c, 14)[-2])
        except Exception:
            atr_value = None
    try:
        atr_f = float(atr_value) if atr_value is not None else 0.0
    except (TypeError, ValueError):
        atr_f = 0.0
    if not math.isfinite(atr_f):
        atr_f = 0.0
    stop_dist = max(atr_f * atr_mult, price * stop_pct)
    stop = price - stop_dist
    tp_pct = max(0.0, float(risk.get("take_profit_pct", 0) or 0)) / 100.0
    if tp_pct > 0:
        take = price * (1 + tp_pct)
    else:
        take = price + stop_dist * float(params.get("reward_risk", 2))
    try:
        position = await state.broker().buy(
            symbol,
            quote,
            price,
            strategy="manual",
            stop_price=stop,
            take_price=take,
            reason="Compra manual",
            note="Ordem manual pela interface",
        )
    except Exception as exc:
        raise HTTPException(502, str(exc)) from exc
    state.invalidate_account(mode)
    state.log("TRADE", f"COMPRA MANUAL {symbol} · {quote:.2f} USDT @ {price:.6f}")
    await state.engine.record_equity()
    state._snapshot_ts = 0
    await state.push_snapshot()
    return {"ok": True, "position": position}


@app.post("/api/positions/{position_id}/close")
async def close_position(position_id: int, payload: dict = Body(default={})):
    state = rt()
    reason = str(payload.get("reason") or "Fechamento manual")
    ok = await state.engine.close_position(position_id, reason)
    if not ok:
        raise HTTPException(400, "Não foi possível fechar a posição")
    state._snapshot_ts = 0
    await state.push_snapshot()
    return {"ok": True}


@app.post("/api/paper/reset")
async def paper_reset(payload: dict = Body(default={})):
    state = rt()
    try:
        balance = float(payload.get("balance") or state.cfg["paper"].get("balance", 1000))
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, "Saldo inválido") from exc
    balance = clamp(balance, 10, 1_000_000)
    if state.cfg["mode"] == "paper" and state.engine.running:
        await state.engine.stop(announce=False)
    state.db.reset_paper(balance)
    state.cfg["paper"]["balance"] = balance
    state.save_config()
    state.invalidate_account("paper")
    state._snapshot_ts = 0
    state.log("INFO", f"Conta simulada reiniciada com {balance:.2f} USDT")
    await state.push_snapshot()
    return {"ok": True, "balance": balance}


# ------------------------------------------------------------------ backtest
@app.post("/api/backtest")
async def backtest(payload: dict = Body(...)):
    state = rt()
    symbol = str(payload.get("symbol", "BTCUSDT")).upper()
    interval = str(payload.get("interval", "15m"))
    strategy = str(payload.get("strategy", state.cfg["strategy"]["name"]))
    if not SYMBOL_RE.match(symbol):
        raise HTTPException(400, "Par inválido")
    if interval not in TIMEFRAMES:
        raise HTTPException(400, "Timeframe inválido")
    if strategy not in REGISTRY:
        raise HTTPException(400, "Estratégia inválida")
    try:
        bars = int(clamp(float(payload.get("bars", 2000)), 120, 10000))
        balance = float(clamp(float(payload.get("initial_balance", 1000)), 10, 1_000_000))
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, "Parâmetros numéricos inválidos (bars/saldo inicial)") from exc
    params = deep_merge(state.cfg["strategy"]["params"], payload.get("params") or {})
    risk = deep_merge(state.cfg["risk"], payload.get("risk") or {})
    risk["max_daily_loss_pct"] = state.cfg["engine"].get("max_daily_loss_pct", 5)
    risk["cooldown_minutes"] = state.cfg["engine"].get("cooldown_minutes", 30)
    risk["cooldown_profit_minutes"] = state.cfg["engine"].get("cooldown_profit_minutes", 10)
    try:
        candles = await state.mexc.klines_paged(symbol, interval, bars)
    except MexcError as exc:
        raise HTTPException(502, f"MEXC: {exc.message}") from exc
    try:
        result = await asyncio.to_thread(
            run_backtest,
            candles,
            strategy,
            params,
            risk,
            balance,
            state.cfg["paper"].get("fee_pct", 0.1),
            state.cfg["paper"].get("slippage_bps", 5),
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    state.log(
        "INFO",
        f"Backtest {symbol} {interval} {strategy}: {result['trades_count']} trades · "
        f"retorno {result['return_pct']:+.2f}%",
    )
    return result


# ----------------------------------------------------------------- diagnosis
@app.post("/api/test-connection")
async def test_connection():
    state = rt()
    started = time.perf_counter()
    try:
        if state.has_keys():
            info = await state.mexc.test_credentials()
            return {
                "ok": True,
                "authenticated": True,
                **info,
                "latency_ms": int((time.perf_counter() - started) * 1000),
            }
        await state.mexc.ping()
        return {
            "ok": True,
            "authenticated": False,
            "message": "API pública acessível. Configure as chaves para validar a conta.",
            "latency_ms": int((time.perf_counter() - started) * 1000),
        }
    except MexcError as exc:
        return JSONResponse(status_code=400, content={"ok": False, "detail": exc.message})


@app.get("/api/logs")
async def logs(limit: int = Query(200, ge=1, le=1000)):
    return {"logs": rt().db.recent_logs(limit)}


@app.delete("/api/logs")
async def clear_logs():
    state = rt()
    state.db._exec("DELETE FROM logs")
    return {"ok": True}


# ----------------------------------------------------------------- websocket
@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    state = rt()
    await websocket.accept()
    state.ws_clients.add(websocket)
    try:
        snap = await state.build_snapshot(force=True)
        await websocket.send_json({"type": "snapshot", "data": snap})
        while True:
            msg = await websocket.receive_text()
            if msg.strip().lower() in ("ping", '{"type":"ping"}'):
                await websocket.send_json({"type": "pong", "t": time.time()})
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        state.ws_clients.discard(websocket)
