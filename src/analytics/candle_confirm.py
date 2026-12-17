"""
Commodity breakout confirmation on closed 15-minute candles (added 17 Dec 2026).

Commodities sit in a range most of the time, so a live breakout alone no longer opens a paper trade:

    1. The radar sees a live breakout (or breakdown) of the range box. The pick is marked
       "waiting for confirmation". Nothing is sent to the Journal.
    2. The breakout candle must CLOSE beyond the box edge (above the top for LONG, below the bottom for SHORT).
       If it closes back inside the box, the pick is cancelled.
    3. The NEXT 15-minute candle must close in the same direction and must open from the breakout candle's
       level:
           LONG : green candle (close > open) that opens at or above the breakout candle's close
           SHORT: red candle (close < open) that opens at or below the breakout candle's close
       Otherwise the pick is cancelled.
    4. Only then is the pick sent to the Journal, with entry = the confirming candle's close. Stop and target use
       the same rule as before (stop at the box midline, capped at MAX_STOP_LOSS_PCT, else 0.8%; target 1.5R).

COMMODITY_CONFIRM_LEVEL=close (default) compares the confirming candle's open with the breakout candle's CLOSE.
COMMODITY_CONFIRM_LEVEL=high compares it with the breakout candle's HIGH (LONG) / LOW (SHORT) instead.

A candle counts as closed only when the broker already shows the candle after it, or two minutes after its
close time (the candle download is cached for up to a minute, so an older copy could still show it unfinished).
"""
from __future__ import annotations

import datetime
import os
from typing import Any, Dict, Optional, Tuple

import pandas as pd

from config.settings import MAX_STOP_LOSS_PCT, RISK_REWARD_RATIO
from src.utils.time_and_logger import setup_logger

logger = setup_logger("CandleConfirm")

BAR = pd.Timedelta(minutes=15)
SETTLE = pd.Timedelta(minutes=2)      # a candle with no later candle yet counts as closed this long after its close
GIVE_UP = pd.Timedelta(minutes=15)    # no candle data this long after it should have closed: cancel


def confirm_level() -> str:
    lvl = os.getenv("COMMODITY_CONFIRM_LEVEL", "close").strip().lower()
    return "high" if lvl in ("high", "high_low", "extreme") else "close"


def stop_and_target(direction: str, entry: float, box_mid: Optional[float]) -> Tuple[float, float]:
    """Same stop / target rule as the radar engine, applied to the confirmed entry."""
    d = 1 if direction == "LONG" else -1
    risk = d * (entry - float(box_mid)) if box_mid else 0.0
    if risk <= 0 or risk > entry * MAX_STOP_LOSS_PCT:
        risk = entry * 0.008
    return round(entry - d * risk, 2), round(entry + d * risk * RISK_REWARD_RATIO, 2)


def _bar(df: pd.DataFrame, start: pd.Timestamp, now: pd.Timestamp) -> Tuple[Optional[pd.Series], bool]:
    """(row, closed) for the 15m candle starting at `start`. row is None when the broker has no such candle."""
    if df is None or df.empty or start not in df.index:
        return None, False
    later = bool((df.index > start).any())
    return df.loc[start], later or now >= start + BAR + SETTLE


class CandleConfirm:
    """Holds one waiting breakout per commodity until its confirming candle closes."""

    def __init__(self):
        self.pending: Dict[str, Dict[str, Any]] = {}
        self.last_note: Dict[str, str] = {}

    def status(self, symbol: str) -> Optional[str]:
        return self.last_note.get(symbol)

    def _note(self, symbol: str, text: str) -> str:
        self.last_note[symbol] = text
        logger.info("%s: %s", symbol, text)
        return text

    def _cancel(self, symbol: str, why: str) -> Tuple[None, str]:
        p = self.pending.pop(symbol)
        return None, self._note(symbol, f"CANCELLED {p['pick']['direction']} pick ({p['bar'].strftime('%H:%M')} breakout): {why}")

    def update(self, symbol: str, pick: Optional[Dict[str, Any]], analysis: Dict[str, Any], df: pd.DataFrame,
               now: datetime.datetime, allow_entry: bool = True) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Call once per scan. Returns (pick to send now or None, what happened or None).

        pick       : the live breakout pick from build_journal_pick (None when there is no breakout now)
        analysis   : the engine result for this scan (gives the box)
        df         : 15m candles, IST index, the forming candle may be last
        allow_entry: False outside the radar's trade window; a confirmation then is cancelled, not sent
        """
        t_now = pd.Timestamp(now)
        if df is not None and not df.empty and df.index.tz is not None:
            t_now = t_now.tz_convert(df.index.tz)

        p = self.pending.get(symbol)
        if p is None:
            if not pick:
                return None, None
            box_top, box_bottom = analysis.get("box_top"), analysis.get("box_bottom")
            if box_top is None or box_bottom is None:
                return None, None
            self.pending[symbol] = {"pick": dict(pick), "bar": t_now.floor("15min"), "stage": "breakout",
                                    "box_top": float(box_top), "box_bottom": float(box_bottom),
                                    "box_mid": analysis.get("box_mid")}
            p = self.pending[symbol]
            return None, self._note(symbol, f"WAITING FOR CONFIRMATION: {pick['direction']} breakout seen in the "
                                            f"{p['bar'].strftime('%H:%M')} candle at {pick['entry']}; needs this candle "
                                            f"to close beyond the box and the next candle to confirm")
        long = p["pick"]["direction"] == "LONG"
        note = None

        if p["stage"] == "breakout":
            row, closed = _bar(df, p["bar"], t_now)
            if row is None:
                if t_now >= p["bar"] + BAR + GIVE_UP:
                    return self._cancel(symbol, "no candle data for the breakout candle")
                return None, None
            if not closed:
                return None, None
            close = float(row["Close"])
            if (long and close <= p["box_top"]) or (not long and close >= p["box_bottom"]):
                edge = p["box_top"] if long else p["box_bottom"]
                return self._cancel(symbol, f"breakout candle closed at {close} back inside the box (edge {edge})")
            p.update(stage="confirm", b_close=close, b_high=float(row["High"]), b_low=float(row["Low"]))
            note = self._note(symbol, f"WAITING FOR CONFIRMATION: {p['bar'].strftime('%H:%M')} candle closed at {close} "
                                      f"beyond the box; waiting for the {(p['bar'] + BAR).strftime('%H:%M')} candle")

        c_start = p["bar"] + BAR
        row, closed = _bar(df, c_start, t_now)
        if row is None:
            if t_now >= c_start + BAR + GIVE_UP:
                return self._cancel(symbol, f"no candle data for the {c_start.strftime('%H:%M')} confirmation candle")
            return None, note
        if not closed:
            return None, note
        o, c = float(row["Open"]), float(row["Close"])
        level_name = confirm_level()
        if level_name == "high":
            level = p["b_high"] if long else p["b_low"]
            level_word = "high" if long else "low"
        else:
            level = p["b_close"]
            level_word = "close"
        if long and not c > o:
            return self._cancel(symbol, f"{c_start.strftime('%H:%M')} candle was not green (open {o}, close {c})")
        if not long and not c < o:
            return self._cancel(symbol, f"{c_start.strftime('%H:%M')} candle was not red (open {o}, close {c})")
        if long and o < level:
            return self._cancel(symbol, f"{c_start.strftime('%H:%M')} candle opened at {o}, below the breakout candle's {level_word} {level}")
        if not long and o > level:
            return self._cancel(symbol, f"{c_start.strftime('%H:%M')} candle opened at {o}, above the breakout candle's {level_word} {level}")
        if not allow_entry:
            return self._cancel(symbol, "confirmed, but outside the radar's trade window")

        self.pending.pop(symbol)
        out = dict(p["pick"])
        stop, target = stop_and_target(out["direction"], c, p["box_mid"])
        out.update(entry=round(c, 2), stop_loss=stop, target=target)
        out["reason"] = (f"Confirmed on 15m close: {p['bar'].strftime('%H:%M')} breakout candle closed {p['b_close']}, "
                         f"{c_start.strftime('%H:%M')} candle {'green' if long else 'red'} from {o} to {c}. "
                         + str(p["pick"].get("reason") or ""))[:300]
        out["_bar_key"] = "confirm " + c_start.strftime("%Y-%m-%d %H:%M")
        note = self._note(symbol, f"CONFIRMED {out['direction']} at {out['entry']} on the {c_start.strftime('%H:%M')} "
                                  f"candle close (stop {stop}, target {target})")
        return out, note
