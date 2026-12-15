"""Thin async client for the MEXC spot REST API (Binance-compatible v3)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import time
from decimal import ROUND_DOWN, Decimal
from typing import Any
from urllib.parse import urlencode

import httpx

from .market import CandleSeries


class MexcError(Exception):
    def __init__(self, message: str, code: int | str | None = None, status: int | None = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status

    def to_dict(self) -> dict:
        return {"message": self.message, "code": self.code, "status": self.status}


class MexcClient:
    def __init__(
        self,
        base_url: str = "https://api.mexc.com",
        api_key: str = "",
        api_secret: str = "",
        timeout: float = 20.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.api_secret = api_secret
        self.timeout = timeout
        self._sem = asyncio.Semaphore(8)
        self._rules: dict[str, dict] = {}
        self._info_ts = 0.0
        self._symbols_cache: list[dict] | None = None
        self._top_cache: dict[tuple, tuple[float, list[dict]]] = {}
        self._client: httpx.AsyncClient | None = None

    # ------------------------------------------------------------------ infra
    async def _http(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                timeout=httpx.Timeout(self.timeout),
                headers={
                    "User-Agent": "RoboTrade/1.0",
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                },
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None

    def _sign_query(self, params: dict[str, Any]) -> str:
        payload = {k: v for k, v in params.items() if v is not None}
        payload["timestamp"] = int(time.time() * 1000)
        payload.setdefault("recvWindow", 5000)
        query = urlencode(sorted(payload.items()))
        signature = hmac.new(self.api_secret.encode("utf-8"), query.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{query}&signature={signature}"

    async def _request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        signed: bool = False,
        retries: int = 2,
    ) -> Any:
        params = params or {}
        if signed:
            if not self.api_key or not self.api_secret:
                raise MexcError("API key/secret não configuradas", "NO_KEYS")
            query = self._sign_query(params)
            url = f"{path}?{query}"
            headers = {"X-MEXC-APIKEY": self.api_key}
        else:
            url = path
            if params:
                url = f"{path}?{urlencode(params)}"
            headers = {}

        last_error: Exception | None = None
        for attempt in range(retries + 1):
            try:
                async with self._sem:
                    client = await self._http()
                    response = await client.request(method, url, headers=headers)
                if response.status_code in (418, 429):
                    await asyncio.sleep(1.5 * (attempt + 1))
                    last_error = MexcError("Limite de requisições da MEXC atingido", status=response.status_code)
                    continue
                if response.status_code >= 500:
                    last_error = MexcError(
                        f"MEXC indisponível (HTTP {response.status_code})",
                        status=response.status_code,
                    )
                    await asyncio.sleep(0.8 * (attempt + 1))
                    continue
                data = response.json()
                if response.status_code >= 400:
                    code = data.get("code") if isinstance(data, dict) else None
                    msg = data.get("msg") if isinstance(data, dict) else None
                    raise MexcError(msg or f"Erro HTTP {response.status_code}", code, response.status_code)
                return data
            except MexcError:
                raise
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = MexcError(f"Falha de rede: {exc.__class__.__name__}", status=None)
                if attempt < retries:
                    await asyncio.sleep(0.7 * (attempt + 1))
            except ValueError as exc:
                raise MexcError(f"Resposta inválida da MEXC: {exc}") from exc
        raise last_error or MexcError("Falha ao comunicar com a MEXC")

    # ------------------------------------------------------------ public data
    async def ping(self) -> bool:
        await self._request("GET", "/api/v3/ping")
        return True

    async def server_time(self) -> int:
        data = await self._request("GET", "/api/v3/time")
        return int(data.get("serverTime", 0))

    async def klines(
        self,
        symbol: str,
        interval: str = "15m",
        limit: int = 500,
        end_time: int | None = None,
        start_time: int | None = None,
    ) -> CandleSeries:
        params = {"symbol": symbol.upper(), "interval": interval, "limit": max(1, min(500, limit))}
        if end_time:
            params["endTime"] = end_time
        if start_time:
            params["startTime"] = start_time
        rows = await self._request("GET", "/api/v3/klines", params)
        if not isinstance(rows, list):
            raise MexcError(f"Resposta inesperada de klines para {symbol}")
        return CandleSeries.from_rows(symbol.upper(), interval, rows)

    async def klines_paged(
        self,
        symbol: str,
        interval: str,
        total: int = 1000,
        page: int = 500,
    ) -> CandleSeries:
        """Fetch up to ``total`` recent candles walking backwards in time.

        A MEXC devolve no máximo 500 candles por chamada e, quando recebe
        ``startTime`` + ``endTime``, retorna os PRIMEIROS candles do intervalo.
        Por isso cada janela precisa ter no máximo 500 barras; janelas maiores
        criavam buracos de 500 candles entre as páginas.
        """
        total = max(50, min(10000, total))
        page = max(1, min(500, page))
        interval_ms = {
            "1m": 60_000,
            "5m": 300_000,
            "15m": 900_000,
            "30m": 1_800_000,
            "60m": 3_600_000,
            "4h": 14_400_000,
            "1d": 86_400_000,
            "1W": 604_800_000,
            "1M": 2_592_000_000,
        }.get(interval, 900_000)
        collected: list[CandleSeries] = []
        end_time: int | None = None
        remaining = total
        while remaining > 0:
            batch = min(page, remaining)
            start_time = (end_time - batch * interval_ms) if end_time else None
            chunk = await self.klines(symbol, interval, batch, end_time=end_time, start_time=start_time)
            if len(chunk) == 0:
                break
            if collected and int(chunk.t[-1]) >= int(collected[-1].t[0]):
                break  # no progress, avoid duplicating history
            collected.append(chunk)
            remaining -= len(chunk)
            end_time = int(chunk.t[0]) - 1
        if not collected:
            return CandleSeries.from_rows(symbol, interval, [])
        collected.reverse()
        t = [x.t for x in collected]
        o = [x.o for x in collected]
        h = [x.h for x in collected]
        l = [x.l for x in collected]
        c = [x.c for x in collected]
        v = [x.v for x in collected]
        qv = [x.quote_volume for x in collected]
        import numpy as np

        seen: set[int] = set()
        keep = []
        for idx, ts in enumerate(np.concatenate(t)):
            if int(ts) in seen:
                continue
            seen.add(int(ts))
            keep.append(idx)
        return CandleSeries(
            symbol=symbol.upper(),
            interval=interval,
            t=np.concatenate(t)[keep],
            o=np.concatenate(o)[keep],
            h=np.concatenate(h)[keep],
            l=np.concatenate(l)[keep],
            c=np.concatenate(c)[keep],
            v=np.concatenate(v)[keep],
            quote_volume=np.concatenate(qv)[keep] if all(len(x) for x in qv) else np.array([]),
        )

    async def ticker(self, symbol: str) -> dict:
        data = await self._request("GET", "/api/v3/ticker/24hr", {"symbol": symbol.upper()})
        if isinstance(data, list):
            data = data[0] if data else {}
        last = float(data.get("lastPrice") or 0)
        open_price = float(data.get("openPrice") or 0)
        # MEXC returns priceChangePercent as a ratio (0.0123 == 1.23%), unlike
        # Binance. Prefer computing from openPrice and fall back with a heuristic.
        if last > 0 and open_price > 0:
            change_pct = (last / open_price - 1) * 100
        else:
            raw = float(data.get("priceChangePercent") or 0)
            change_pct = raw * 100 if abs(raw) <= 1.5 else raw
        return {
            "symbol": data.get("symbol", symbol.upper()),
            "price": last,
            "change_pct": change_pct,
            "high": float(data.get("highPrice") or 0),
            "low": float(data.get("lowPrice") or 0),
            "volume": float(data.get("volume") or 0),
            "quote_volume": float(data.get("quoteVolume") or 0),
        }

    async def tickers(self, symbols: list[str]) -> dict[str, dict]:
        results = await asyncio.gather(*(self.ticker(s) for s in symbols), return_exceptions=True)
        out: dict[str, dict] = {}
        for symbol, res in zip(symbols, results, strict=True):
            if isinstance(res, dict):
                out[symbol.upper()] = res
        return out

    async def depth(self, symbol: str, limit: int = 20) -> dict:
        return await self._request("GET", "/api/v3/depth", {"symbol": symbol.upper(), "limit": limit})

    async def exchange_info(self, symbol: str | None = None) -> dict:
        params = {"symbol": symbol.upper()} if symbol else {}
        return await self._request("GET", "/api/v3/exchangeInfo", params)

    async def symbols(self, quote: str = "USDT") -> list[dict]:
        """All tradable symbols for a quote asset (cached for 1h)."""
        if self._symbols_cache is not None and time.time() - self._info_ts < 3600:
            return [s for s in self._symbols_cache if s["quote"] == quote]
        info = await self.exchange_info()
        out = []
        for s in info.get("symbols", []):
            if s.get("status") not in (None, "ENABLED", "1", "TRADING"):
                continue
            base = s.get("baseAsset") or ""
            q = s.get("quoteAsset") or ""
            if not base or not q:
                continue
            out.append(
                {
                    "symbol": s.get("symbol"),
                    "base": base,
                    "quote": q,
                    "status": s.get("status"),
                }
            )
        self._symbols_cache = out
        self._info_ts = time.time()
        return [s for s in out if s["quote"] == quote]

    async def top_symbols(
        self,
        quote: str = "USDT",
        limit: int = 15,
        min_quote_volume: float = 2_500_000,
        max_abs_change: float = 20.0,
        min_history_days: int = 30,
    ) -> list[dict]:
        """Pares com maior fluxo (quote volume 24h) que passam por filtros de risco.

        - fora stablecoins (o par não tem tendência)
        - fora símbolos não alfanuméricos e pares não negociáveis
        - fora movimentos extremos do dia (listagens/deslistagens, dump)
        - exige histórico mínimo diário (evita listagens novas)
        """
        key = (
            quote,
            int(limit),
            round(float(min_quote_volume), 2),
            round(float(max_abs_change), 2),
            int(min_history_days),
        )
        cached = self._top_cache.get(key)
        if cached and time.time() - cached[0] < 600:
            return cached[1]

        rows = await self._request("GET", "/api/v3/ticker/24hr")
        if isinstance(rows, dict):
            rows = [rows]
        try:
            tradable = {s["symbol"] for s in await self.symbols(quote)}
        except MexcError:
            tradable = set()

        stable_bases = {
            "USDC",
            "USD1",
            "USDT",
            "DAI",
            "TUSD",
            "FDUSD",
            "PYUSD",
            "USDD",
            "USDP",
            "GUSD",
            "BUSD",
            "EUR",
            "EURI",
        }
        candidates: list[dict] = []
        for row in rows:
            symbol = str(row.get("symbol") or "").upper()
            if not symbol.endswith(quote) or not symbol.isalnum():
                continue
            if tradable and symbol not in tradable:
                continue
            base = symbol[: -len(quote)]
            if not base or base in stable_bases:
                continue
            try:
                last = float(row.get("lastPrice") or 0)
                open_price = float(row.get("openPrice") or 0)
                volume = float(row.get("quoteVolume") or 0)
            except (TypeError, ValueError):
                continue
            if last <= 0 or volume < min_quote_volume:
                continue
            change = (last / open_price - 1) * 100 if open_price > 0 else 0.0
            if abs(change) > max_abs_change:
                continue
            candidates.append(
                {
                    "symbol": symbol,
                    "base": base,
                    "price": last,
                    "change_pct": round(change, 3),
                    "quote_volume": volume,
                }
            )

        candidates.sort(key=lambda item: item["quote_volume"], reverse=True)
        pool = candidates[: max(limit * 3, limit)]
        if not pool:
            self._top_cache[key] = (time.time(), [])
            return []

        if min_history_days > 0:
            sem = asyncio.Semaphore(8)

            async def has_history(item: dict) -> bool:
                async with sem:
                    try:
                        series = await self.klines(item["symbol"], "1d", min(int(min_history_days) + 1, 500))
                    except MexcError:
                        return False
                return len(series) >= min_history_days

            checks = await asyncio.gather(*(has_history(item) for item in pool))
            pool = [item for item, ok in zip(pool, checks, strict=True) if ok]

        result = pool[:limit]
        self._top_cache[key] = (time.time(), result)
        return result

    async def symbol_rules(self, symbol: str) -> dict:
        symbol = symbol.upper()
        cached = self._rules.get(symbol)
        if cached and time.time() - cached.get("_ts", 0) < 3600:
            return cached
        info = await self.exchange_info(symbol)
        symbols = info.get("symbols") or []
        if not symbols:
            raise MexcError(f"Par {symbol} não encontrado na MEXC")
        s = symbols[0]
        base_precision = int(s.get("baseAssetPrecision") or 8)
        quote_precision = int(s.get("quoteAssetPrecision") or s.get("quotePrecision") or 8)
        step = f"1e-{base_precision}"
        min_qty = float(s.get("baseSizePrecision") or 0) or 10**-base_precision
        min_notional = float(s.get("quoteAmountPrecisionMarket") or s.get("quoteAmountPrecision") or 1.0)
        tick = f"1e-{quote_precision}"
        for f in s.get("filters", []):
            ftype = f.get("filterType")
            if ftype == "LOT_SIZE":
                step = str(f.get("stepSize") or step)
                min_qty = float(f.get("minQty") or min_qty)
            elif ftype == "PRICE_FILTER":
                tick = str(f.get("tickSize") or tick)
            elif ftype in ("MIN_NOTIONAL", "NOTIONAL"):
                min_notional = float(f.get("minNotional") or f.get("notional") or min_notional)
        try:
            taker_fee = float(s.get("takerCommission") or 0) * 100
        except (TypeError, ValueError):
            taker_fee = 0.0
        try:
            maker_fee = float(s.get("makerCommission") or 0) * 100
        except (TypeError, ValueError):
            maker_fee = 0.0
        rules = {
            "symbol": symbol,
            "base": s.get("baseAsset"),
            "quote": s.get("quoteAsset"),
            "step_size": step,
            "min_qty": min_qty,
            "min_notional": max(1.0, min_notional),
            "tick_size": tick,
            "base_precision": base_precision,
            "quote_precision": quote_precision,
            "taker_fee_pct": taker_fee,
            "maker_fee_pct": maker_fee,
            "_ts": time.time(),
        }
        self._rules[symbol] = rules
        return rules

    # --------------------------------------------------------------- account
    async def account(self) -> dict:
        return await self._request("GET", "/api/v3/account", {}, signed=True)

    async def balances(self) -> list[dict]:
        data = await self.account()
        out = []
        for b in data.get("balances", []):
            try:
                free = float(b.get("free") or 0)
                locked = float(b.get("locked") or 0)
            except (TypeError, ValueError):
                continue
            if free > 0 or locked > 0:
                out.append({"asset": b.get("asset"), "free": free, "locked": locked})
        return out

    async def open_orders(self, symbol: str | None = None) -> list[dict]:
        params = {"symbol": symbol.upper()} if symbol else {}
        return await self._request("GET", "/api/v3/openOrders", params, signed=True)

    async def place_order(
        self,
        symbol: str,
        side: str,
        order_type: str = "MARKET",
        quantity: float | None = None,
        quote_order_qty: float | None = None,
        price: float | None = None,
    ) -> dict:
        params: dict[str, Any] = {
            "symbol": symbol.upper(),
            "side": side.upper(),
            "type": order_type.upper(),
        }
        if quantity is not None:
            params["quantity"] = format_decimal(quantity)
        if quote_order_qty is not None:
            params["quoteOrderQty"] = format_decimal(quote_order_qty)
        if price is not None:
            params["price"] = format_decimal(price)
            if order_type.upper() == "LIMIT":
                params["timeInForce"] = "GTC"
        return await self._request("POST", "/api/v3/order", params, signed=True)

    async def get_order(self, symbol: str, order_id: str) -> dict:
        return await self._request("GET", "/api/v3/order", {"symbol": symbol.upper(), "orderId": order_id}, signed=True)

    async def cancel_order(self, symbol: str, order_id: str) -> dict:
        return await self._request(
            "DELETE", "/api/v3/order", {"symbol": symbol.upper(), "orderId": order_id}, signed=True
        )

    # ------------------------------------------------------------------ utils
    async def test_credentials(self) -> dict:
        await self.ping()
        account = await self.account()
        balances = [
            b for b in account.get("balances", []) if float(b.get("free") or 0) > 0 or float(b.get("locked") or 0) > 0
        ]
        return {
            "ok": True,
            "account_type": account.get("accountType", "SPOT"),
            "can_trade": bool(account.get("canTrade", True)),
            "assets": len(balances),
        }


def round_step(value: float, step: str, rounding=ROUND_DOWN) -> float:
    try:
        step_d = Decimal(str(step))
        if step_d <= 0:
            return value
        value_d = Decimal(str(value))
        return float((value_d / step_d).to_integral_value(rounding=rounding) * step_d)
    except Exception:
        return value


def format_decimal(value: float) -> str:
    d = Decimal(str(value))
    text = format(d.normalize(), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"
