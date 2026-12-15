"""SQLite persistence layer (config, positions, trades, equity, logs)."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from .config import DB_PATH, DEFAULTS, deep_merge


def utcnow() -> datetime:
    return datetime.now(UTC)


def now_iso() -> str:
    return utcnow().isoformat(timespec="seconds")


SCHEMA = """
CREATE TABLE IF NOT EXISTS config (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS paper_account (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    cash REAL NOT NULL,
    starting_balance REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS positions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mode TEXT NOT NULL,
    symbol TEXT NOT NULL,
    qty REAL NOT NULL,
    entry_price REAL NOT NULL,
    quote_invested REAL NOT NULL,
    opened_at TEXT NOT NULL,
    stop_price REAL,
    take_price REAL,
    trail_high REAL,
    strategy TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    exit_price REAL,
    closed_at TEXT,
    pnl REAL,
    fees REAL NOT NULL DEFAULT 0,
    close_reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_positions_mode_status ON positions(mode, status);

CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    mode TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    price REAL NOT NULL,
    qty REAL NOT NULL,
    quote_qty REAL NOT NULL,
    fee REAL NOT NULL DEFAULT 0,
    pnl REAL,
    strategy TEXT,
    order_id TEXT,
    status TEXT NOT NULL DEFAULT 'filled',
    note TEXT
);
CREATE INDEX IF NOT EXISTS idx_trades_ts ON trades(ts);

CREATE TABLE IF NOT EXISTS equity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    mode TEXT NOT NULL,
    equity REAL NOT NULL,
    cash REAL NOT NULL,
    positions_value REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_equity_mode_ts ON equity(mode, ts);

CREATE TABLE IF NOT EXISTS logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    level TEXT NOT NULL,
    message TEXT NOT NULL
);
"""


class Database:
    def __init__(self, path=DB_PATH) -> None:
        self.path = str(path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    # ------------------------------------------------------------------ utils
    def _exec(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._conn.execute(sql, tuple(params))
            self._conn.commit()
            return cur

    def _query(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return list(self._conn.execute(sql, tuple(params)).fetchall())

    # ----------------------------------------------------------------- config
    def get_config(self) -> dict:
        rows = self._query("SELECT json FROM config WHERE id = 1")
        if not rows:
            cfg = deep_merge(DEFAULTS, {})
            self.save_config(cfg)
            return cfg
        try:
            stored = json.loads(rows[0]["json"])
        except (json.JSONDecodeError, TypeError):
            stored = {}
        return deep_merge(DEFAULTS, stored)

    def save_config(self, cfg: dict) -> None:
        self._exec(
            "INSERT INTO config (id, json) VALUES (1, ?) ON CONFLICT(id) DO UPDATE SET json = excluded.json",
            (json.dumps(cfg),),
        )

    # ---------------------------------------------------------- paper account
    def ensure_paper_account(self, balance: float) -> None:
        row = self._query("SELECT cash FROM paper_account WHERE id = 1")
        if not row:
            self._exec(
                "INSERT INTO paper_account (id, cash, starting_balance) VALUES (1, ?, ?)",
                (balance, balance),
            )

    def get_paper_cash(self) -> float:
        row = self._query("SELECT cash FROM paper_account WHERE id = 1")
        return float(row[0]["cash"]) if row else 0.0

    def get_paper_starting_balance(self) -> float:
        row = self._query("SELECT starting_balance FROM paper_account WHERE id = 1")
        return float(row[0]["starting_balance"]) if row else 0.0

    def set_paper_cash(self, cash: float) -> None:
        self._exec("UPDATE paper_account SET cash = ? WHERE id = 1", (cash,))

    def reset_paper(self, balance: float) -> None:
        with self._lock:
            self._exec(
                "INSERT INTO paper_account (id, cash, starting_balance) VALUES (1, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET cash = excluded.cash, "
                "starting_balance = excluded.starting_balance",
                (balance, balance),
            )
            self._exec("DELETE FROM positions WHERE mode = 'paper'")
            self._exec("DELETE FROM trades WHERE mode = 'paper'")
            self._exec("DELETE FROM equity WHERE mode = 'paper'")

    # --------------------------------------------------------------- positions
    def open_position(self, **fields: Any) -> int:
        cols = [
            "mode",
            "symbol",
            "qty",
            "entry_price",
            "quote_invested",
            "opened_at",
            "stop_price",
            "take_price",
            "trail_high",
            "strategy",
            "fees",
        ]
        values = [fields.get(c) for c in cols]
        cur = self._exec(
            f"INSERT INTO positions ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            values,
        )
        return int(cur.lastrowid)

    def update_position(self, position_id: int, **fields: Any) -> None:
        if not fields:
            return
        assignments = ", ".join(f"{k} = ?" for k in fields)
        self._exec(
            f"UPDATE positions SET {assignments} WHERE id = ?",
            [*fields.values(), position_id],
        )

    def close_position(
        self, position_id: int, exit_price: float, pnl: float, reason: str, fees: float | None = None
    ) -> None:
        sets = "status = 'closed', exit_price = ?, closed_at = ?, pnl = ?, close_reason = ?"
        params: list[Any] = [exit_price, now_iso(), pnl, reason]
        if fees is not None:
            sets += ", fees = ?"
            params.append(fees)
        params.append(position_id)
        self._exec(f"UPDATE positions SET {sets} WHERE id = ?", params)

    def get_position(self, position_id: int) -> dict | None:
        rows = self._query("SELECT * FROM positions WHERE id = ?", (position_id,))
        return dict(rows[0]) if rows else None

    def open_positions(self, mode: str | None = None) -> list[dict]:
        if mode:
            rows = self._query(
                "SELECT * FROM positions WHERE status = 'open' AND mode = ? ORDER BY id",
                (mode,),
            )
        else:
            rows = self._query("SELECT * FROM positions WHERE status = 'open' ORDER BY id")
        return [dict(r) for r in rows]

    def find_open_position(self, mode: str, symbol: str) -> dict | None:
        rows = self._query(
            "SELECT * FROM positions WHERE status = 'open' AND mode = ? AND symbol = ? ORDER BY id DESC LIMIT 1",
            (mode, symbol),
        )
        return dict(rows[0]) if rows else None

    def closed_positions(self, mode: str | None = None, limit: int = 200) -> list[dict]:
        if mode:
            rows = self._query(
                "SELECT * FROM positions WHERE status = 'closed' AND mode = ? ORDER BY closed_at DESC LIMIT ?",
                (mode, limit),
            )
        else:
            rows = self._query(
                "SELECT * FROM positions WHERE status = 'closed' ORDER BY closed_at DESC LIMIT ?",
                (limit,),
            )
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ trades
    def add_trade(self, **fields: Any) -> int:
        cols = [
            "ts",
            "mode",
            "symbol",
            "side",
            "price",
            "qty",
            "quote_qty",
            "fee",
            "pnl",
            "strategy",
            "order_id",
            "status",
            "note",
        ]
        values = [fields.get(c) for c in cols]
        if not values[0]:
            values[0] = now_iso()
        if not values[11]:
            values[11] = "filled"
        cur = self._exec(
            f"INSERT INTO trades ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            values,
        )
        return int(cur.lastrowid)

    def recent_trades(self, mode: str | None = None, limit: int = 100) -> list[dict]:
        if mode:
            rows = self._query(
                "SELECT * FROM trades WHERE mode = ? ORDER BY id DESC LIMIT ?",
                (mode, limit),
            )
        else:
            rows = self._query("SELECT * FROM trades ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ equity
    def add_equity(self, mode: str, equity: float, cash: float, positions_value: float, ts: str | None = None) -> None:
        self._exec(
            "INSERT INTO equity (ts, mode, equity, cash, positions_value) VALUES (?, ?, ?, ?, ?)",
            (ts or now_iso(), mode, equity, cash, positions_value),
        )

    def equity_history(self, mode: str, limit: int = 720) -> list[dict]:
        rows = self._query(
            "SELECT ts, equity, cash, positions_value FROM equity WHERE mode = ? ORDER BY id DESC LIMIT ?",
            (mode, limit),
        )
        return [dict(r) for r in reversed(rows)]

    def equity_before(self, mode: str, ts: str) -> float | None:
        rows = self._query(
            "SELECT equity FROM equity WHERE mode = ? AND ts < ? ORDER BY id DESC LIMIT 1",
            (mode, ts),
        )
        return float(rows[0]["equity"]) if rows else None

    def first_equity(self, mode: str) -> float | None:
        rows = self._query(
            "SELECT equity FROM equity WHERE mode = ? ORDER BY id ASC LIMIT 1",
            (mode,),
        )
        return float(rows[0]["equity"]) if rows else None

    # -------------------------------------------------------------------- logs
    def add_log(self, level: str, message: str, ts: str | None = None) -> None:
        self._exec(
            "INSERT INTO logs (ts, level, message) VALUES (?, ?, ?)",
            (ts or now_iso(), level.upper(), message),
        )

    def recent_logs(self, limit: int = 200) -> list[dict]:
        rows = self._query("SELECT * FROM logs ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in reversed(rows)]

    def prune(self) -> None:
        self._exec("DELETE FROM logs WHERE id NOT IN (SELECT id FROM logs ORDER BY id DESC LIMIT 4000)")
        self._exec("DELETE FROM equity WHERE id NOT IN (SELECT id FROM equity ORDER BY id DESC LIMIT 20000)")

    def close(self) -> None:
        with self._lock:
            self._conn.close()
