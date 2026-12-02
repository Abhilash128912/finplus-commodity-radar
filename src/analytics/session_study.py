"""
Which part of the MCX day gives the best trades? Replays the live rules (CommodityLuxAlgoEngine) on the
last few weeks of real 15-minute broker candles, with NO time-window filter, and scores every call:
reached 1R / target first or stop first, and the result at square-off. Results are grouped by the hour
(IST) the call was made, so the trading window can be set from evidence instead of a fixed US session.

Runs in the background on request (GET /api/session-study) and keeps the answer for 12 hours.
"""
from __future__ import annotations

import datetime
import logging
import threading
import time
from typing import Any, Dict, List

import pandas as pd

logger = logging.getLogger("session_study")
STATE: Dict[str, Any] = {"status": "idle"}
_LOCK = threading.Lock()
WARMUP_BARS = 520          # ATR(500) needs this many bars before the first call
WINDOW_BARS = 700


def _history(feed, symbol: str, weeks: int) -> pd.DataFrame:
    from src.feeds.indmoney_commodity_feed import ACTIVE_MCX_CONTRACTS
    meta = ACTIVE_MCX_CONTRACTS.get(symbol) or {}
    scrip = meta.get("scrip_code")
    if not scrip:
        return pd.DataFrame()
    now_ms = int(time.time() * 1000)
    week = 7 * 24 * 3600 * 1000
    rows: Dict[int, Dict] = {}
    for w in range(weeks):
        c = feed._fetch_window(symbol, scrip, now_ms - (w + 1) * week, now_ms - w * week) or []
        for x in c:
            rows[x.get("ts")] = x
        time.sleep(1.0)   # gentle on the broker
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(list(rows.values())).rename(columns={"o": "Open", "h": "High", "l": "Low", "c": "Close", "v": "Volume"})
    df = df.dropna(subset=["Open", "High", "Low", "Close"]).sort_values("ts")
    df.index = pd.to_datetime(df["ts"], unit="s", utc=True).dt.tz_convert("Asia/Kolkata")
    return df[["Open", "High", "Low", "Close", "Volume"]].astype(float)


def _outcome(df: pd.DataFrame, i: int, d: int, entry: float, stop: float, last_minute: int) -> Dict[str, Any]:
    risk = abs(entry - stop)
    res = {}
    day = df.index[i].date()
    for r_mult in (1.0, 1.5, 2.0):
        tgt = entry + d * r_mult * risk
        out, ex = "TIME", entry
        for j in range(i + 1, len(df)):
            t = df.index[j]
            if t.date() != day or t.hour * 60 + t.minute >= last_minute:
                break
            b = df.iloc[j]
            if (d > 0 and b.Low <= stop) or (d < 0 and b.High >= stop):
                out, ex = "STOP", stop
                break
            if (d > 0 and b.High >= tgt) or (d < 0 and b.Low <= tgt):
                out, ex = "TARGET", tgt
                break
            ex = float(b.Close)
        res[f"r{r_mult}"] = round(d * (ex - entry) / risk, 2) if risk > 0 else 0.0
        res[f"o{r_mult}"] = out
    return res


def run(weeks: int = 6) -> Dict[str, Any]:
    from src.analytics import commodity_luxalgo_engine as eng_mod
    from src.analytics.session_clock import MCXSessionClock
    from src.feeds.commodity_feed import CommodityMarketFeed
    from config.settings import COMMODITY_SPECS

    feed = CommodityMarketFeed(cache_ttl_seconds=60)
    engine = eng_mod.CommodityLuxAlgoEngine()
    real_session = MCXSessionClock.get_session_info
    real_eia = eng_mod.EIACalendarShield.get_shield_status
    calls: List[Dict[str, Any]] = []
    bars_by_symbol = {}
    try:
        eng_mod.EIACalendarShield.get_shield_status = staticmethod(lambda s, *a, **k: {"shield_active": False, "message": ""})
        for symbol in COMMODITY_SPECS.keys():
            df = _history(feed, symbol, weeks)
            bars_by_symbol[symbol] = len(df)
            last_call_at = None
            for i in range(WARMUP_BARS, len(df) - 1):
                t = df.index[i]
                session = real_session(t.to_pydatetime())
                if not session.get("is_open") or session.get("phase") == "INTRADAY_SQUARE_OFF":
                    continue
                eng_mod.MCXSessionClock.get_session_info = staticmethod(lambda now_dt=None, _s=session: _s)
                sub = df.iloc[max(0, i + 1 - WINDOW_BARS):i + 1]
                try:
                    a = engine.analyze_commodity(symbol, sub, live_ltp=float(sub.Close.iloc[-1]))
                finally:
                    eng_mod.MCXSessionClock.get_session_info = real_session
                d_ = str(a.get("directive", ""))
                if not (a.get("entry_price") and a.get("stop_loss") and ("BUY" in d_ or "SELL" in d_)):
                    continue
                if last_call_at is not None and (t - last_call_at).total_seconds() < 3600:
                    continue   # one call per instrument per hour, like the live duplicate rule
                last_call_at = t
                d = 1 if "BUY" in d_ else -1
                last_minute = 23 * 60 + 5
                try:
                    from src.analytics.session_clock import mcx_close_hhmm
                    hhmm = mcx_close_hhmm(t.to_pydatetime())
                    last_minute = (hhmm // 100) * 60 + hhmm % 100 - 25
                except Exception:
                    pass
                row = {"symbol": symbol, "day": str(t.date()), "time": t.strftime("%H:%M"), "dir": d,
                       "entry": a["entry_price"], "stop": a["stop_loss"], "score": a.get("confluence_score")}
                row.update(_outcome(df, i, d, float(a["entry_price"]), float(a["stop_loss"]), last_minute))
                calls.append(row)
    finally:
        eng_mod.MCXSessionClock.get_session_info = real_session
        eng_mod.EIACalendarShield.get_shield_status = real_eia

    def stats(rows):
        n = len(rows)
        if not n:
            return None
        return {"calls": n,
                "won_at_1R_pct": round(100 * sum(r["r1.0"] > 0 for r in rows) / n, 1),
                "won_at_1.5R_pct": round(100 * sum(r["r1.5"] > 0 for r in rows) / n, 1),
                "won_at_2R_pct": round(100 * sum(r["r2.0"] > 0 for r in rows) / n, 1),
                "avg_R_at_1R": round(sum(r["r1.0"] for r in rows) / n, 2),
                "avg_R_at_1.5R": round(sum(r["r1.5"] for r in rows) / n, 2),
                "avg_R_at_2R": round(sum(r["r2.0"] for r in rows) / n, 2)}

    windows = {"09:00-12:00": ("09:00", "12:00"), "12:00-14:00": ("12:00", "14:00"), "14:00-17:00": ("14:00", "17:00"),
               "17:00-19:00": ("17:00", "19:00"), "19:00-22:30": ("19:00", "22:30"), "22:30-close": ("22:30", "23:59")}
    out = {"weeks": weeks, "bars": bars_by_symbol, "all": stats(calls),
           "by_window": {k: stats([c for c in calls if a <= c["time"] < b]) for k, (a, b) in windows.items()},
           "by_hour": {f"{h:02d}": stats([c for c in calls if c["time"][:2] == f"{h:02d}"]) for h in range(9, 24)},
           "by_symbol": {s: stats([c for c in calls if c["symbol"] == s]) for s in bars_by_symbol},
           "by_symbol_window": {f"{s} {k}": stats([c for c in calls if c["symbol"] == s and a <= c["time"] < b])
                                for s in bars_by_symbol for k, (a, b) in windows.items()},
           "calls": calls[-300:]}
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
            logger.exception("session study failed")
            STATE.update({"status": "failed", "error": str(exc)})

    threading.Thread(target=work, daemon=True, name="session-study").start()
    return {"status": "running", "since": STATE["since"]}
