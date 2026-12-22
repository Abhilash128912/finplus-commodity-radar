"""
Crude Oil Mini 20/50 EMA cross PAPER TEST (added 22 Dec 2026; replaces the 11:45 PM BTST test).

On closed 30-minute candles: 20 EMA crosses above the 50 EMA -> buy, crosses below -> sell. The Journal holds the
trade until the opposite cross, overnight if needed, and closes it when this app moves to the next contract.
The stop sent here is 2% away and only sizes the trade: the Journal ignores it unless INBOX_EMA_SAFETY_STOP=1 there.
Backtest 4 - 22 Dec 2026 (all the history saved): 5 trades, 2 won, about +Rs 6,900 after costs. Far too few to judge.
Set MCX_CRUDE_EMA_TEST=0 to switch it off.
"""
from __future__ import annotations

import datetime
import os
from typing import Any, Dict, Optional, Tuple

import pandas as pd

SYMBOL = "CRUDEOILM"
FAST, SLOW = 20, 50
CANDLE = pd.Timedelta(minutes=30)
QUARTER = pd.Timedelta(minutes=15)
SETTLE = pd.Timedelta(seconds=90)     # the 15m candles are cached for 60 s: wait until the closing price is final
MIN_CANDLES = 150                     # about five sessions, so the 50 EMA has settled
RESEND_MINUTES = 10                   # sent again while the cross is fresh, in case the Journal was asleep; it drops repeats
STOP_PCT = 0.02
TARGET_PCT = 0.50                     # never meant to be reached: the exit is the reverse cross
SCORE = 60.0


def closed_30m(df15: pd.DataFrame, now: datetime.datetime) -> pd.Series:
    """Closing prices of the finished 30-minute candles (:00 and :30), indexed by candle start."""
    t_now = pd.Timestamp(now).tz_convert(df15.index.tz)
    closes = df15.Close.groupby(df15.index.floor("30min")).last()
    closes = closes[closes.index + CANDLE + SETTLE <= t_now]
    # the newest candle counts only once the broker has given its second 15 minutes
    if len(closes) and closes.index[-1] + QUARTER not in df15.index:
        closes = closes.iloc[:-1]
    return closes


def latest_cross(df15: Optional[pd.DataFrame], now: datetime.datetime) -> Optional[Tuple[int, pd.Timestamp]]:
    """(1 up / -1 down, candle start) when the newest finished candle made the EMAs cross, else None."""
    if df15 is None or df15.empty:
        return None
    closes = closed_30m(df15, now)
    if len(closes) < MIN_CANDLES:
        return None
    above = closes.ewm(span=FAST, adjust=False).mean() > closes.ewm(span=SLOW, adjust=False).mean()
    if above.iloc[-1] == above.iloc[-2]:
        return None
    return (1 if above.iloc[-1] else -1), closes.index[-1]


def run(symbol: str, df15: Optional[pd.DataFrame], now: datetime.datetime, quote: Dict[str, Any],
        contract: Dict[str, Any]) -> Optional[Tuple[Dict[str, Any], str]]:
    """(journal pick, send key) while the newest finished candle is a cross, else None."""
    if symbol != SYMBOL or os.getenv("MCX_CRUDE_EMA_TEST", "1") == "0":
        return None
    ltp = float((quote or {}).get("ltp") or 0)
    cross = latest_cross(df15, now) if ltp > 0 else None
    if not cross:
        return None
    d, start = cross
    pick = {
        "source": "commodity",
        "market": "MCX",
        "symbol": f"{SYMBOL} EMA-TEST",
        "direction": "LONG" if d > 0 else "SHORT",
        "entry": round(ltp, 2),
        "stop_loss": round(ltp * (1 - d * STOP_PCT), 1),
        "target": round(ltp * (1 + d * TARGET_PCT), 1),
        "scrip_code": (quote or {}).get("scrip_code") or contract.get("scrip_code"),
        "instrument": (quote or {}).get("trading_symbol") or contract.get("trading_symbol"),   # names the expiry
        "score": SCORE,
        "reason": (f"Crude EMA cross TEST (scorecard only) - 20 EMA went {'above' if d > 0 else 'below'} the 50 EMA "
                   f"on the 30-minute chart; exit on the reverse cross"),
        "lot_size": 10,
    }
    return pick, f"ema {start:%Y-%m-%d %H:%M} {now.minute // RESEND_MINUTES}"
