"""Execution brokers: virtual (paper) and real MEXC spot."""

from __future__ import annotations

import asyncio

from .config import clamp
from .db import Database, now_iso
from .mexc import MexcClient, MexcError, round_step


class BrokerError(Exception):
    pass


class BaseBroker:
    mode = "base"

    def __init__(self, db: Database, cfg: dict, mexc: MexcClient) -> None:
        self.db = db
        self.cfg = cfg
        self.mexc = mexc

    async def account(self, prices: dict[str, float]) -> dict:
        raise NotImplementedError

    async def buy(self, **kwargs) -> dict:
        raise NotImplementedError

    async def sell(self, position: dict, price: float, **kwargs) -> dict:
        raise NotImplementedError

    # --------------------------------------------------------------- helpers
    def _record_buy(
        self,
        symbol: str,
        qty: float,
        price: float,
        quote: float,
        fee: float,
        stop: float | None,
        take: float | None,
        strategy: str,
        order_id: str | None,
        note: str | None = None,
    ) -> dict:
        pid = self.db.open_position(
            mode=self.mode,
            symbol=symbol,
            qty=qty,
            entry_price=price,
            quote_invested=quote,
            opened_at=now_iso(),
            stop_price=stop,
            take_price=take,
            trail_high=price,
            strategy=strategy,
            fees=fee,
        )
        self.db.add_trade(
            mode=self.mode,
            symbol=symbol,
            side="BUY",
            price=price,
            qty=qty,
            quote_qty=quote,
            fee=fee,
            strategy=strategy,
            order_id=order_id,
            status="filled",
            note=note,
        )
        return self.db.get_position(pid) or {}

    def _record_sell(
        self,
        position: dict,
        qty: float,
        price: float,
        quote: float,
        fee: float,
        pnl: float,
        reason: str,
        order_id: str | None,
        note: str | None = None,
    ) -> dict:
        self.db.close_position(position["id"], price, pnl, reason, fees=fee + float(position.get("fees") or 0))
        self.db.add_trade(
            mode=self.mode,
            symbol=position["symbol"],
            side="SELL",
            price=price,
            qty=qty,
            quote_qty=quote,
            fee=fee,
            pnl=pnl,
            strategy=position.get("strategy"),
            order_id=order_id,
            status="filled",
            note=note or reason,
        )
        closed = self.db.get_position(position["id"]) or {}
        return closed


class PaperBroker(BaseBroker):
    mode = "paper"

    def _fee_pct(self) -> float:
        return clamp(float(self.cfg["paper"].get("fee_pct", 0.1)), 0.0, 2.0)

    def _slip(self) -> float:
        return clamp(float(self.cfg["paper"].get("slippage_bps", 5.0)), 0.0, 200.0) / 10_000.0

    async def account(self, prices: dict[str, float]) -> dict:
        cash = self.db.get_paper_cash()
        positions = self.db.open_positions("paper")
        positions_value = 0.0
        unrealized = 0.0
        for p in positions:
            price = prices.get(p["symbol"], p["entry_price"])
            value = p["qty"] * price
            positions_value += value
            unrealized += value - p["quote_invested"]
        starting = self.db.get_paper_starting_balance() or float(self.cfg["paper"].get("balance", 1000))
        return {
            "currency": "USDT",
            "cash": round(cash, 8),
            "positions_value": round(positions_value, 8),
            "equity": round(cash + positions_value, 8),
            "starting_balance": round(starting, 8),
            "unrealized_pnl": round(unrealized, 8),
            "balances": [{"asset": "USDT", "free": round(cash, 8), "locked": 0.0}],
        }

    async def buy(
        self,
        symbol: str,
        quote_amount: float,
        price: float,
        *,
        strategy: str = "manual",
        stop_price: float | None = None,
        take_price: float | None = None,
        reason: str = "",
        note: str | None = None,
        **_ignored,
    ) -> dict:
        if price <= 0:
            raise BrokerError("Preço de mercado indisponível")
        cash = self.db.get_paper_cash()
        spend = min(float(quote_amount), cash)
        if spend <= 0:
            raise BrokerError("Saldo virtual insuficiente")
        fee_pct = self._fee_pct()
        fill = price * (1 + self._slip())
        fee = spend * fee_pct / 100.0
        net = spend - fee
        qty = net / fill
        if qty <= 0:
            raise BrokerError("Quantidade calculada inválida")
        self.db.set_paper_cash(cash - spend)
        position = self._record_buy(
            symbol=symbol,
            qty=qty,
            price=fill,
            quote=spend,
            fee=fee,
            stop=stop_price,
            take=take_price,
            strategy=strategy,
            order_id=None,
            note=note or reason or "Compra simulada",
        )
        return position

    async def sell(
        self, position: dict, price: float, *, reason: str = "", note: str | None = None, **_ignored
    ) -> dict:
        if price <= 0:
            raise BrokerError("Preço de mercado indisponível")
        fee_pct = self._fee_pct()
        fill = price * (1 - self._slip())
        gross = position["qty"] * fill
        fee = gross * fee_pct / 100.0
        net = gross - fee
        pnl = net - float(position["quote_invested"])
        self.db.set_paper_cash(self.db.get_paper_cash() + net)
        return self._record_sell(
            position,
            position["qty"],
            fill,
            gross,
            fee,
            pnl,
            reason,
            order_id=None,
            note=note,
        )


class RealBroker(BaseBroker):
    mode = "real"

    def _fee_pct(self, rules: dict | None = None) -> float:
        if rules and float(rules.get("taker_fee_pct") or 0) > 0:
            return clamp(float(rules["taker_fee_pct"]), 0.0, 2.0)
        return clamp(float(self.cfg["paper"].get("fee_pct", 0.1)), 0.0, 2.0)

    async def account(self, prices: dict[str, float]) -> dict:
        try:
            data = await self.mexc.account()
        except MexcError as exc:
            raise BrokerError(f"Conta MEXC: {exc.message}") from exc
        balances = []
        usdt_free = 0.0
        for b in data.get("balances", []):
            try:
                free = float(b.get("free") or 0)
                locked = float(b.get("locked") or 0)
            except (TypeError, ValueError):
                continue
            if free > 0 or locked > 0:
                balances.append({"asset": b.get("asset"), "free": free, "locked": locked})
            if b.get("asset") == "USDT":
                usdt_free = free
        positions = self.db.open_positions("real")
        positions_value = 0.0
        for p in positions:
            positions_value += p["qty"] * prices.get(p["symbol"], p["entry_price"])
        return {
            "currency": "USDT",
            "cash": round(usdt_free, 8),
            "positions_value": round(positions_value, 8),
            "equity": round(usdt_free + positions_value, 8),
            "unrealized_pnl": round(
                sum(p["qty"] * prices.get(p["symbol"], p["entry_price"]) - p["quote_invested"] for p in positions), 8
            ),
            "balances": sorted(balances, key=lambda x: x["free"], reverse=True)[:12],
            "can_trade": bool(data.get("canTrade", True)),
        }

    async def buy(
        self,
        symbol: str,
        quote_amount: float,
        price: float,
        *,
        strategy: str = "manual",
        stop_price: float | None = None,
        take_price: float | None = None,
        reason: str = "",
        note: str | None = None,
        **_ignored,
    ) -> dict:
        if price <= 0:
            raise BrokerError("Preço de mercado indisponível")
        try:
            rules = await self.mexc.symbol_rules(symbol)
            qty = round_step(float(quote_amount) / price, rules["step_size"])
            if qty <= 0 or qty < rules["min_qty"]:
                raise BrokerError(f"Quantidade abaixo do mínimo da MEXC para {symbol}")
            if qty * price < rules["min_notional"]:
                raise BrokerError(f"Valor abaixo do mínimo ({rules['min_notional']} USDT)")
            order = await self.mexc.place_order(symbol, "BUY", "MARKET", quantity=qty)
            order = await self._await_fill(symbol, order)
        except MexcError as exc:
            raise BrokerError(f"MEXC recusou a compra: {exc.message}") from exc
        executed = float(order.get("executedQty") or 0)
        quote = float(order.get("cummulativeQuoteQty") or 0)
        if executed <= 0:
            raise BrokerError("Ordem enviada mas sem execução confirmada")
        avg = quote / executed if quote > 0 else price
        fee = quote * self._fee_pct(rules) / 100.0
        return self._record_buy(
            symbol=symbol,
            qty=executed,
            price=avg,
            quote=quote,
            fee=fee,
            stop=stop_price,
            take=take_price,
            strategy=strategy,
            order_id=str(order.get("orderId")),
            note=note or reason or "Compra real MEXC",
        )

    async def sell(
        self, position: dict, price: float, *, reason: str = "", note: str | None = None, **_ignored
    ) -> dict:
        try:
            rules = await self.mexc.symbol_rules(position["symbol"])
            qty = round_step(float(position["qty"]), rules["step_size"])
            if qty <= 0:
                raise BrokerError("Quantidade para venda inválida")
            order = await self.mexc.place_order(position["symbol"], "SELL", "MARKET", quantity=qty)
            order = await self._await_fill(position["symbol"], order)
        except MexcError as exc:
            raise BrokerError(f"MEXC recusou a venda: {exc.message}") from exc
        executed = float(order.get("executedQty") or 0)
        quote = float(order.get("cummulativeQuoteQty") or 0)
        if executed <= 0:
            raise BrokerError("Ordem de venda sem execução confirmada")
        avg = quote / executed if quote > 0 else price
        fee = quote * self._fee_pct(rules) / 100.0
        net = quote - fee
        pnl = net - float(position["quote_invested"])
        return self._record_sell(
            position,
            executed,
            avg,
            quote,
            fee,
            pnl,
            reason,
            order_id=str(order.get("orderId")),
            note=note,
        )

    async def _await_fill(self, symbol: str, order: dict, tries: int = 6) -> dict:
        status = str(order.get("status") or "").upper()
        if status in ("FILLED", "PARTIALLY_FILLED") and float(order.get("executedQty") or 0) > 0:
            return order
        order_id = order.get("orderId")
        if not order_id:
            return order
        for _ in range(tries):
            await asyncio.sleep(0.6)
            try:
                fresh = await self.mexc.get_order(symbol, str(order_id))
            except MexcError:
                break
            if float(fresh.get("executedQty") or 0) > 0:
                return fresh
            if str(fresh.get("status", "")).upper() in ("CANCELED", "REJECTED", "EXPIRED"):
                return fresh
        return order


def make_broker(db: Database, cfg: dict, mexc: MexcClient) -> BaseBroker:
    if cfg.get("mode") == "real":
        return RealBroker(db, cfg, mexc)
    return PaperBroker(db, cfg, mexc)
