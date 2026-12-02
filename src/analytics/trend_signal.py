"""
Live trend-continuation (pullback) signal for MCX - TEST mode.

Same rules as the trend study (src/analytics/trend_study.py), with the two filters that tested best over
6 weeks: volume >= 1.3x the 20-bar average and a strong trend (EMA20-EMA50 gap >= 0.5 ATR).
Only crude and natural gas (gold petal lost money in the test), only 12:00-22:30 IST (the morning tested
weak). Target 1R. Picks go to the Journal with score 85, so they are paper-traded and appear in the
scorecard but never reach the phone until the live results prove >= 70%.
"""
from __future__ import annotations

import datetime
from typing import Any, Dict, Optional

import pandas as pd

TREND_SYMBOLS = ("CRUDEOILM", "NATGASMINI")
TREND_FROM = datetime.time(12, 0)
TREND_TO = datetime.time(22, 30)
TEST_SCORE = 85.0          # below the Journal's 90 phone bar: scorecard only
MIN_VOLUME_RATIO = 1.3
MIN_GAP_ATR = 0.5


def closed_bars(df: pd.DataFrame, now: datetime.datetime) -> pd.DataFrame:
    """Drops the still-forming 15m bar, if any."""
    if df is None or df.empty:
        return df
    last = df.index[-1]
    try:
        if last + pd.Timedelta(minutes=15) > pd.Timestamp(now).tz_convert(last.tz):
            return df.iloc[:-1]
    except Exception:
        pass
    return df


def latest(symbol: str, df: pd.DataFrame, now: datetime.datetime) -> Optional[Dict[str, Any]]:
    """A signal on the last CLOSED bar, or None."""
    if symbol not in TREND_SYMBOLS or df is None or df.empty:
        return None
    if not (TREND_FROM <= now.time() < TREND_TO):
        return None
    from src.analytics.trend_study import _signals
    bars = closed_bars(df, now)
    if bars is None or len(bars) < 230:
        return None
    sig = _signals(bars, last_only=True)
    sig = [s for s in sig if s["vol_ratio"] >= MIN_VOLUME_RATIO and s["gap_atr"] >= MIN_GAP_ATR]
    if not sig:
        return None
    s = sig[-1]
    s["bar_time"] = bars.index[-1]
    return s


def journal_pick(symbol: str, s: Dict[str, Any], quote: Dict[str, Any], scrip_code: Optional[str]) -> Dict[str, Any]:
    d = s["dir"]
    risk = abs(s["entry"] - s["stop"])
    side = "uptrend: pullback to EMA20 bought" if d > 0 else "downtrend: bounce to EMA20 sold"
    return {
        "source": "commodity",
        "market": "MCX",
        "symbol": symbol,
        "direction": "LONG" if d > 0 else "SHORT",
        "entry": round(s["entry"], 2),
        "stop_loss": round(s["stop"], 2),
        "target": round(s["entry"] + d * risk, 2),
        "scrip_code": quote.get("scrip_code") or scrip_code,
        "instrument": quote.get("trading_symbol") or symbol,
        "score": TEST_SCORE,
        "reason": (f"MCX trend pullback TEST (scorecard only) - {side}; volume {s['vol_ratio']}x, "
                   f"EMA gap {s['gap_atr']} ATR; target 1R")[:300],
        "lot_size": quote.get("lot_size"),
    }
