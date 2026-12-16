"""
Natural Gas Mini small-target PAPER TEST (added 16 Dec 2026).

No range box and no 17:00 window: takes the trend-pullback entry (trend_study._signals, base rules, no volume or
trend-strength filter) at any hour MCX is open, with a fixed 3-point target and 4-point stop from the live price.
Goes to the Journal as a scorecard test under its own symbol, so it never blocks or is blocked by other calls,
and its score is far below the Journal's phone bar. Set NATGAS_3PT_TEST=0 to switch it off.
"""
from __future__ import annotations

import datetime
import os
from typing import Any, Dict, Optional, Tuple

import pandas as pd

TARGET_PTS = 3.0
STOP_PTS = 4.0
SCORE = 60.0                      # the Journal alerts the phone at 90+
SYMBOL = "NATGASMINI 3PT-TEST"
MIN_BARS = 230
MAX_SIGNAL_AGE = pd.Timedelta(minutes=5)


def build(symbol: str, df: pd.DataFrame, now: datetime.datetime, quote: Dict[str, Any],
          scrip_code: Optional[str]) -> Optional[Tuple[Dict[str, Any], str]]:
    """(journal pick, bar key) for a fresh setup on the last closed 15m bar, else None."""
    if symbol != "NATGASMINI" or os.getenv("NATGAS_3PT_TEST", "1") == "0" or df is None or df.empty:
        return None
    from src.analytics import trend_study
    from src.analytics.session_clock import MCXSessionClock
    from src.analytics.trend_signal import closed_bars

    session = MCXSessionClock.get_session_info(now)
    if not session.get("is_open") or session.get("phase") == "INTRADAY_SQUARE_OFF":
        return None
    ltp = float((quote or {}).get("ltp") or 0)
    if ltp <= 0:
        return None
    bars = closed_bars(df, now)
    if bars is None or len(bars) < MIN_BARS:
        return None
    last = bars.index[-1]
    if pd.Timestamp(now).tz_convert(last.tz) - (last + pd.Timedelta(minutes=15)) > MAX_SIGNAL_AGE:
        return None  # the setup is old: the price it was seen at is gone
    sig = trend_study._signals(bars, last_only=True)
    if not sig:
        return None
    d = sig[-1]["dir"]
    pick = {
        "source": "commodity",
        "market": "MCX",
        "symbol": SYMBOL,
        "direction": "LONG" if d > 0 else "SHORT",
        "entry": round(ltp, 2),
        "stop_loss": round(ltp - d * STOP_PTS, 2),
        "target": round(ltp + d * TARGET_PTS, 2),
        "scrip_code": (quote or {}).get("scrip_code") or scrip_code,
        "instrument": f"NATGASMINI {'buy' if d > 0 else 'sell'} - 3 point test",
        "score": SCORE,
        "reason": "Natural Gas 3-point TEST (scorecard only) - no box needed, any hour; target 3 points, stop 4 points",
        "lot_size": 250,
    }
    return pick, "3pt " + last.strftime("%Y-%m-%d %H:%M")
