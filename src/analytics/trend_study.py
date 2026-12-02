"""
Trend-continuation study for MCX (crude, natural gas, gold...): does "buy the pullback in an uptrend /
sell the bounce in a downtrend" work, and at which hours? Uses the same real 15m broker candles and the
same scoring as the session study (reached 1R / 1.5R / 2R before the stop, square-off before the close),
with NO time-window filter, so every hour of the MCX day is tested.

Rules fixed before testing (long; short is the mirror):
  trend     close > EMA200, EMA20 > EMA50, EMA50 rising over the last 8 bars
  pullback  one of the last 4 bars touched EMA20 (low within 0.25 ATR of it), none closed below EMA50
  trigger   this bar is green, closes above EMA20 and above the previous bar's high
  stop      lowest low of the last 4 bars - 0.1 ATR (skip if risk is under 0.4 or over 2.5 ATR)
  entry     this bar's close (what the live scanner would see)
Variants add a volume filter (>= 1.3x 20-bar average) and a strong-trend filter (EMA20-EMA50 gap >= 0.5 ATR).

Runs in the background on request (GET /api/trend-study) and keeps the answer for 12 hours.
"""
from __future__ import annotations

import datetime
import logging
import threading
import time
from typing import Any, Dict, List

import pandas as pd

from src.analytics.session_study import _history, _outcome

logger = logging.getLogger("trend_study")
STATE: Dict[str, Any] = {"status": "idle"}
_LOCK = threading.Lock()
WARMUP = 220
WINDOWS = {"09:00-12:00": ("09:00", "12:00"), "12:00-14:00": ("12:00", "14:00"), "14:00-17:00": ("14:00", "17:00"),
           "17:00-19:00": ("17:00", "19:00"), "19:00-22:30": ("19:00", "22:30"), "22:30-close": ("22:30", "23:59")}


def _signals(df: pd.DataFrame, last_only: bool = False) -> List[Dict[str, Any]]:
    c, h, l, o, v = df.Close, df.High, df.Low, df.Open, df.Volume
    e20 = c.ewm(span=20, adjust=False).mean()
    e50 = c.ewm(span=50, adjust=False).mean()
    e200 = c.ewm(span=200, adjust=False).mean()
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(14).mean()
    vavg = v.shift(1).rolling(20).mean()
    out = []
    rng = [len(df) - 1] if last_only else range(WARMUP, len(df) - 1)
    for i in rng:
        if i < WARMUP:
            continue
        a = float(atr.iloc[i])
        if not a or a != a:
            continue
        for d in (1, -1):
            if d > 0:
                trend = c.iloc[i] > e200.iloc[i] and e20.iloc[i] > e50.iloc[i] and e50.iloc[i] > e50.iloc[i - 8]
                touched = any(l.iloc[j] <= e20.iloc[j] + 0.25 * a for j in range(i - 3, i + 1))
                held = all(c.iloc[j] >= e50.iloc[j] for j in range(i - 3, i + 1))
                trig = c.iloc[i] > o.iloc[i] and c.iloc[i] > e20.iloc[i] and c.iloc[i] > h.iloc[i - 1]
                stop = float(l.iloc[i - 3:i + 1].min()) - 0.1 * a
            else:
                trend = c.iloc[i] < e200.iloc[i] and e20.iloc[i] < e50.iloc[i] and e50.iloc[i] < e50.iloc[i - 8]
                touched = any(h.iloc[j] >= e20.iloc[j] - 0.25 * a for j in range(i - 3, i + 1))
                held = all(c.iloc[j] <= e50.iloc[j] for j in range(i - 3, i + 1))
                trig = c.iloc[i] < o.iloc[i] and c.iloc[i] < e20.iloc[i] and c.iloc[i] < l.iloc[i - 1]
                stop = float(h.iloc[i - 3:i + 1].max()) + 0.1 * a
            if not (trend and touched and held and trig):
                continue
            entry = float(c.iloc[i])
            risk = abs(entry - stop)
            if risk < 0.4 * a or risk > 2.5 * a:
                continue
            vr = float(v.iloc[i] / vavg.iloc[i]) if vavg.iloc[i] and vavg.iloc[i] == vavg.iloc[i] else 0.0
            out.append({"i": i, "dir": d, "entry": entry, "stop": stop, "vol_ratio": round(vr, 2),
                        "gap_atr": round(float(abs(e20.iloc[i] - e50.iloc[i]) / a), 2)})
    return out


def _stats(rows):
    n = len(rows)
    if not n:
        return None
    return {"calls": n,
            "won_at_1R_pct": round(100 * sum(r["r1.0"] > 0 for r in rows) / n, 1),
            "won_at_1.5R_pct": round(100 * sum(r["r1.5"] > 0 for r in rows) / n, 1),
            "won_at_2R_pct": round(100 * sum(r["r2.0"] > 0 for r in rows) / n, 1),
            "avg_R_at_1R": round(sum(r["r1.0"] for r in rows) / n, 2),
            "avg_R_at_1.5R": round(sum(r["r1.5"] for r in rows) / n, 2),
            "avg_R_at_2R": round(sum(r["r2.0"] for r in rows) / n, 2),
            "longs": sum(r["dir"] > 0 for r in rows), "shorts": sum(r["dir"] < 0 for r in rows)}


VARIANTS = {
    "base": lambda s: True,
    "volume_1.3x": lambda s: s["vol_ratio"] >= 1.3,
    "strong_trend": lambda s: s["gap_atr"] >= 0.5,
    "volume_and_strong": lambda s: s["vol_ratio"] >= 1.3 and s["gap_atr"] >= 0.5,
}


def run(weeks: int = 6) -> Dict[str, Any]:
    from src.analytics.session_clock import MCXSessionClock
    from src.feeds.commodity_feed import CommodityMarketFeed
    from config.settings import COMMODITY_SPECS

    feed = CommodityMarketFeed(cache_ttl_seconds=60)
    calls: List[Dict[str, Any]] = []
    bars = {}
    for symbol in COMMODITY_SPECS.keys():
        df = _history(feed, symbol, weeks)
        bars[symbol] = len(df)
        if len(df) < WARMUP + 20:
            continue
        last_at = {}
        for s in _signals(df):
            i, t = s["i"], df.index[s["i"]]
            session = MCXSessionClock.get_session_info(t.to_pydatetime())
            if not session.get("is_open") or session.get("phase") == "INTRADAY_SQUARE_OFF":
                continue
            last_minute = 23 * 60 + 5
            try:
                from src.analytics.session_clock import mcx_close_hhmm
                hhmm = mcx_close_hhmm(t.to_pydatetime())
                last_minute = (hhmm // 100) * 60 + hhmm % 100 - 25
            except Exception:
                pass
            if t.hour * 60 + t.minute >= last_minute - 15:
                continue  # no new trade in the last minutes before square-off
            row = {"symbol": symbol, "day": str(t.date()), "time": t.strftime("%H:%M"), "dir": s["dir"],
                   "entry": round(s["entry"], 2), "stop": round(s["stop"], 2), "vol_ratio": s["vol_ratio"],
                   "gap_atr": s["gap_atr"]}
            row.update(_outcome(df, i, s["dir"], s["entry"], s["stop"], last_minute))
            calls.append(row)

    def one_per_hour(rows):
        kept, last = [], {}
        for r in rows:
            k = r["symbol"]
            t = datetime.datetime.fromisoformat(f"{r['day']}T{r['time']}")
            if k in last and (t - last[k]).total_seconds() < 3600:
                continue
            last[k] = t
            kept.append(r)
        return kept

    out = {"weeks": weeks, "bars": bars, "variants": {}}
    for name, keep in VARIANTS.items():
        rows = one_per_hour([r for r in calls if keep(r)])
        out["variants"][name] = {
            "all": _stats(rows),
            "by_window": {k: _stats([c for c in rows if a <= c["time"] < b]) for k, (a, b) in WINDOWS.items()},
            "by_symbol": {s: _stats([c for c in rows if c["symbol"] == s]) for s in bars},
            "by_symbol_window": {f"{s} {k}": _stats([c for c in rows if c["symbol"] == s and a <= c["time"] < b])
                                 for s in bars for k, (a, b) in WINDOWS.items()},
            "calls": rows[-200:],
        }
    return out


def start(weeks: int = 6) -> Dict[str, Any]:
    with _LOCK:
        if STATE.get("status") == "running":
            return {"status": "running", "since": STATE.get("since")}
        if STATE.get("status") == "done" and time.time() - STATE.get("at", 0) < 12 * 3600 and STATE.get("weeks") == weeks:
            return STATE
        STATE.clear()
        STATE.update({"status": "running", "since": datetime.datetime.now().isoformat(timespec="seconds"), "weeks": weeks})

    def work():
        try:
            res = run(weeks)
            STATE.update({"status": "done", "at": time.time(), "result": res})
        except Exception as exc:
            logger.exception("trend study failed")
            STATE.update({"status": "failed", "error": str(exc)})

    threading.Thread(target=work, daemon=True, name="trend-study").start()
    return {"status": "running", "since": STATE["since"]}
