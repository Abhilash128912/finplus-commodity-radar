"""
Crude Oil Mini BTST PAPER TEST (added 16 Dec 2026).

Ten minutes before the MCX close (23:45 IST in US winter, 23:15 in US summer), compare the live price with the
20-day average and with yesterday's close:
    above the average but DOWN today -> buy        below the average but UP today -> sell
The Journal holds it to the same time on the next trading day, with a fixed 3% safety stop.
Backtest 1 Sep - 15 Dec 2026 at these times: 27 trades, 67% won, profitable in Sep-Oct and in Nov-Dec.
Set MCX_CRUDE_BTST_TEST=0 to switch it off.
"""
from __future__ import annotations

import datetime
import os
import time
from typing import Any, Dict, Optional, Tuple

import pandas as pd
import requests

SYMBOL = "CRUDEOILM"
AVERAGE_DAYS = 20
STOP_PCT = 0.03
TARGET_PCT = 0.10          # far away on purpose: the exit is the next evening
SCORE = 60.0               # the Journal alerts the phone at 90+


def in_window(now: datetime.datetime) -> bool:
    from src.analytics.session_clock import mcx_close_hhmm
    from src.utils.indian_market_calendar import MCX_FULL_DAY_HOLIDAYS
    if now.weekday() >= 5 or now.strftime("%Y-%m-%d") in MCX_FULL_DAY_HOLIDAYS:
        return False
    start = datetime.time(23, 15) if mcx_close_hhmm(now) == 2330 else datetime.time(23, 45)
    mins = (now.hour - start.hour) * 60 + now.minute - start.minute
    return 0 <= mins <= 6


def build(closes: pd.Series, now: datetime.datetime, quote: Dict[str, Any],
          scrip_code: Optional[str]) -> Optional[Tuple[Dict[str, Any], str]]:
    """closes: daily closing prices indexed by date. Returns (journal pick, day key) or None."""
    if os.getenv("MCX_CRUDE_BTST_TEST", "1") == "0" or closes is None:
        return None
    ltp = float((quote or {}).get("ltp") or 0)
    past = closes[[d < now.date() for d in closes.index]].dropna()
    if ltp <= 0 or len(past) < 20:
        return None
    avg = pd.concat([past, pd.Series([ltp])], ignore_index=True).ewm(span=AVERAGE_DAYS, adjust=False).mean().iloc[-1]
    prev = float(past.iloc[-1])
    if ltp > avg and ltp <= prev:
        d, why = 1, "above its 20-day average but down today: buy"
    elif ltp < avg and ltp > prev:
        d, why = -1, "below its 20-day average but up today: sell"
    else:
        return None
    pick = {
        "source": "commodity",
        "market": "MCX",
        "symbol": f"{SYMBOL} BTST-TEST",
        "direction": "LONG" if d > 0 else "SHORT",
        "entry": round(ltp, 2),
        "stop_loss": round(ltp * (1 - d * STOP_PCT), 1),
        "target": round(ltp * (1 + d * TARGET_PCT), 1),
        "scrip_code": (quote or {}).get("scrip_code") or scrip_code,
        "instrument": f"{SYMBOL} {'buy' if d > 0 else 'sell'} - BTST test",
        "score": SCORE,
        "reason": f"Crude BTST TEST (scorecard only) - {why}; exit tomorrow night, 3% safety stop",
        "lot_size": 10,
    }
    return pick, "btst " + now.strftime("%Y-%m-%d")


_cache: Dict[str, Tuple[float, pd.Series]] = {}


def fetch_daily_closes(feed, scrip: str) -> Optional[pd.Series]:
    """Daily closes of this contract from the broker, cached 10 min. None on failure (never invented)."""
    hit = _cache.get(scrip)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    day = 86400000
    end = int(time.time() * 1000)
    rows: Dict[int, Dict] = {}
    for w in range(2):
        resp = requests.get(f"{feed.BASE_URL}/market/historical/1day", headers=feed._get_ind_feed()._get_valid_headers(),
                            params={"scrip-codes": scrip, "start_time": end - (w + 1) * 90 * day, "end_time": end - w * 90 * day}, timeout=10)
        if resp.status_code != 200:
            return None
        for x in ((resp.json().get("data") or {}).get(scrip) or {}).get("candles") or []:
            if float(x.get("v") or 0) > 0:
                rows[x["ts"]] = x
    if not rows:
        return None
    df = pd.DataFrame(list(rows.values())).sort_values("ts")
    s = pd.Series(df["c"].astype(float).values, index=pd.to_datetime(df["ts"], unit="s", utc=True).dt.tz_convert("Asia/Kolkata").dt.date.values)
    s = s[~s.index.duplicated(keep="last")]
    _cache[scrip] = (time.time(), s)
    return s


def run(feed, symbol: str, now: datetime.datetime, quote: Dict[str, Any], scrip_code: Optional[str]):
    """Called once per scan and symbol; does nothing outside the few minutes before the close."""
    if symbol != SYMBOL or not scrip_code or os.getenv("MCX_CRUDE_BTST_TEST", "1") == "0" or not in_window(now):
        return None
    return build(fetch_daily_closes(feed, scrip_code), now, quote, scrip_code)
