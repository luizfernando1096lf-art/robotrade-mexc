"""Candle container shared by the market client, strategies and backtester."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass
class CandleSeries:
    symbol: str
    interval: str
    t: np.ndarray
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray
    v: np.ndarray
    quote_volume: np.ndarray = field(default_factory=lambda: np.array([]))

    def __len__(self) -> int:
        return int(len(self.c))

    @classmethod
    def from_rows(cls, symbol: str, interval: str, rows: list) -> CandleSeries:
        t, o, h, l, c, v, qv = [], [], [], [], [], [], []
        for row in rows:
            try:
                t.append(int(row[0]))
                o.append(float(row[1]))
                h.append(float(row[2]))
                l.append(float(row[3]))
                c.append(float(row[4]))
                v.append(float(row[5]))
                qv.append(float(row[7]) if len(row) > 7 and row[7] not in (None, "") else 0.0)
            except (ValueError, TypeError, IndexError):
                continue
        return cls(
            symbol=symbol,
            interval=interval,
            t=np.asarray(t, dtype=np.int64),
            o=np.asarray(o, dtype=float),
            h=np.asarray(h, dtype=float),
            l=np.asarray(l, dtype=float),
            c=np.asarray(c, dtype=float),
            v=np.asarray(v, dtype=float),
            quote_volume=np.asarray(qv, dtype=float),
        )

    def last(self, n: int = 1) -> CandleSeries:
        n = max(1, min(n, len(self)))
        return CandleSeries(
            symbol=self.symbol,
            interval=self.interval,
            t=self.t[-n:],
            o=self.o[-n:],
            h=self.h[-n:],
            l=self.l[-n:],
            c=self.c[-n:],
            v=self.v[-n:],
            quote_volume=self.quote_volume[-n:] if len(self.quote_volume) else self.quote_volume,
        )

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "interval": self.interval,
            "candles": [
                {
                    "t": int(self.t[i]),
                    "o": float(self.o[i]),
                    "h": float(self.h[i]),
                    "l": float(self.l[i]),
                    "c": float(self.c[i]),
                    "v": float(self.v[i]),
                }
                for i in range(len(self))
            ],
        }
