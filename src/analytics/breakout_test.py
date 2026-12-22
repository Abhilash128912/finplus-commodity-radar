"""
MCX breakout PAPER TESTS (added 16 Dec 2026, review on 31 Dec).

A closed 5-minute candle that closes beyond the high (low) of the previous 30 minutes, in the direction of the
15-minute trend (EMA20 vs EMA50). No range box. Only in the hours that made money in both halves of the
2 Nov - 15 Dec backtest:
    Natural Gas Mini  12:00-14:00 and 17:00-19:00 IST   target 5   stop 4   (1 lot)
    Gold Petal        14:00-17:00 IST                   target 166 stop 95  (Journal sizes it at ~10 lots)
    Crude Oil Mini    19:00-21:00 IST                   target 100 stop 50  (1 lot; added 16 Dec, review mid-January.
                      7 Oct - 15 Dec backtest: 53 trades, +Rs 4,755. Runs next to the crude EMA cross test)
Sent to the Journal as scorecard tests under their own symbols (fixed stop and target there), score far below the
phone bar. Set MCX_BREAKOUT_TESTS=0 to switch both off.
"""
from __future__ import annotations

import datetime
import os
import time
from typing import Any, Dict, Optional, Tuple

import pandas as pd
import requests

SETUPS = {
    "NATGASMINI": {"name": "Natural Gas", "hours": ((12, 14), (17, 19)), "target": 5.0, "stop": 4.0, "lot_size": 250},
    "GOLDPETAL": {"name": "Gold Petal", "hours": ((14, 17),), "target": 166.0, "stop": 95.0, "lot_size": 1},
    "CRUDEOILM": {"name": "Crude Oil Mini", "hours": ((19, 21),), "target": 100.0, "stop": 50.0, "lot_size": 10},
}
SCORE = 60.0                                  # the Journal alerts the phone at 90+
LOOKBACK = 6                                  # 6 x 5 min
BAR = pd.Timedelta(minutes=5)
MAX_SIGNAL_AGE = pd.Timedelta(minutes=3)


def in_window(symbol: str, when: datetime.datetime) -> bool:
    cfg = SETUPS.get(symbol)
    return bool(cfg) and when.weekday() < 5 and any(a <= when.hour < b for a, b in cfg["hours"])


def build(symbol: str, df15: pd.DataFrame, df5: pd.DataFrame, now: datetime.datetime, quote: Dict[str, Any],
          scrip_code: Optional[str]) -> Optional[Tuple[Dict[str, Any], str]]:
    """(journal pick, bar key) when the 5m candle that just closed is a breakout, else None."""
    cfg = SETUPS.get(symbol)
    if not cfg or os.getenv("MCX_BREAKOUT_TESTS", "1") == "0" or df15 is None or df15.empty or df5 is None or df5.empty:
        return None
    ltp = float((quote or {}).get("ltp") or 0)
    if ltp <= 0:
        return None
    t_now = pd.Timestamp(now).tz_convert(df5.index.tz)
    bars = df5[df5.index + BAR <= t_now]
    if len(bars) < LOOKBACK + 1:
        return None
    bars = bars.iloc[-(LOOKBACK + 1):]
    start = bars.index[-1]
    closed_at = start + BAR
    if t_now - closed_at > MAX_SIGNAL_AGE or bars.index[0].date() != start.date():
        return None
    if not in_window(symbol, closed_at.to_pydatetime()):
        return None
    from src.utils.indian_market_calendar import MCX_FULL_DAY_HOLIDAYS
    if closed_at.strftime("%Y-%m-%d") in MCX_FULL_DAY_HOLIDAYS:
        return None
    trend_bars = df15[df15.index + pd.Timedelta(minutes=15) <= closed_at]
    if len(trend_bars) < 100:
        return None
    up = trend_bars.Close.ewm(span=20, adjust=False).mean().iloc[-1] > trend_bars.Close.ewm(span=50, adjust=False).mean().iloc[-1]
    prev, close = bars.iloc[:-1], float(bars.Close.iloc[-1])
    if up and close > float(prev.High.max()):
        d = 1
    elif not up and close < float(prev.Low.min()):
        d = -1
    else:
        return None
    pick = {
        "source": "commodity",
        "market": "MCX",
        "symbol": f"{symbol} BREAKOUT-TEST",
        "direction": "LONG" if d > 0 else "SHORT",
        "entry": round(ltp, 2),
        "stop_loss": round(ltp - d * cfg["stop"], 2),
        "target": round(ltp + d * cfg["target"], 2),
        "scrip_code": (quote or {}).get("scrip_code") or scrip_code,
        "instrument": f"{symbol} {'buy' if d > 0 else 'sell'} - breakout test",
        "score": SCORE,
        "reason": (f"{cfg['name']} breakout TEST (scorecard only) - broke the last 30 min {'high' if d > 0 else 'low'} "
                   f"with the trend; target {cfg['target']:g}, stop {cfg['stop']:g} points"),
        "lot_size": cfg["lot_size"],
    }
    return pick, "breakout " + start.strftime("%Y-%m-%d %H:%M")


_cache: Dict[str, Tuple[float, pd.DataFrame]] = {}


def fetch_5m(feed, symbol: str, scrip: str) -> pd.DataFrame:
    """Last 3 hours of 5-minute broker candles, cached 20 s. Empty on any failure (never invented)."""
    hit = _cache.get(symbol)
    if hit and time.time() - hit[0] < 20:
        return hit[1]
    end = int(time.time() * 1000)
    resp = requests.get(f"{feed.BASE_URL}/market/historical/5minute", headers=feed._get_ind_feed()._get_valid_headers(),
                        params={"scrip-codes": scrip, "start_time": end - 3 * 3600 * 1000, "end_time": end}, timeout=10)
    rows = (((resp.json().get("data") or {}).get(scrip) or {}).get("candles") or []) if resp.status_code == 200 else []
    df = pd.DataFrame()
    if rows:
        df = pd.DataFrame(rows).drop_duplicates("ts", keep="last").sort_values("ts")
        df.index = pd.to_datetime(df["ts"], unit="s", utc=True).dt.tz_convert("Asia/Kolkata")
        df = df.rename(columns={"o": "Open", "h": "High", "l": "Low", "c": "Close", "v": "Volume"})[["Open", "High", "Low", "Close", "Volume"]].astype(float)
    _cache[symbol] = (time.time(), df)
    return df


def run(feed, symbol: str, df15: pd.DataFrame, now: datetime.datetime, quote: Dict[str, Any], scrip_code: Optional[str]):
    """Called once per scan and symbol; asks the broker for 5m candles only inside that symbol's hours."""
    if os.getenv("MCX_BREAKOUT_TESTS", "1") == "0" or not scrip_code or not in_window(symbol, now):
        return None
    return build(symbol, df15, fetch_5m(feed, symbol, scrip_code), now, quote, scrip_code)
