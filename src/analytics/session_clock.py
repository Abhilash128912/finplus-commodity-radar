"""
FinPlus+ MCX Session Clock & Market Phase Classifier
Classifies the 14-hour MCX commodity trading day into institutional phases.
"""

import os
from datetime import datetime
from typing import Dict, Any
from src.utils.time_and_logger import get_ist_now
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
IST_TZ = ZoneInfo("Asia/Kolkata")


def us_dst_active(now_dt: datetime) -> bool:
    """True while the US is on daylight saving time (mid-March to early November)."""
    aware = now_dt if now_dt.tzinfo else now_dt.replace(tzinfo=IST_TZ)
    return bool(aware.astimezone(NY).dst())


def mcx_close_hhmm(now_dt: datetime) -> int:
    """MCX non-agri close: 23:30 IST during US daylight saving, 23:55 IST otherwise."""
    return 2330 if us_dst_active(now_dt) else 2355


def ny_time_in_ist_hhmm(now_dt: datetime, hour: int, minute: int) -> int:
    """A New York clock time (today) expressed as IST HHMM - handles US daylight saving."""
    aware = now_dt if now_dt.tzinfo else now_dt.replace(tzinfo=IST_TZ)
    ny = aware.astimezone(NY).replace(hour=hour, minute=minute, second=0, microsecond=0)
    ist = ny.astimezone(IST_TZ)
    return ist.hour * 100 + ist.minute


def _sub_minutes(hhmm: int, mins: int) -> int:
    total = (hhmm // 100) * 60 + hhmm % 100 - mins
    return (total // 60) * 100 + total % 60

class MCXSessionClock:
    @staticmethod
    def get_session_info(now_dt: datetime = None) -> Dict[str, Any]:
        if now_dt is None:
            now_dt = get_ist_now()
            
        weekday = now_dt.weekday() # 0=Mon, 4=Fri, 5=Sat, 6=Sun
        hour = now_dt.hour
        minute = now_dt.minute
        time_int = hour * 100 + minute
        
        # 1. Weekend
        is_weekend = weekday in (5, 6)
        if is_weekend:
            return {
                "is_open": False,
                "phase": "MARKET_CLOSED",
                "phase_label": "MCX: CLOSED (WEEKEND)",
                "trade_permission": False,
                "badge_class": "bg-slate-800 text-slate-400 border-slate-700",
                "guidance": "Commodity exchange closed for weekend. Next session opens Monday 09:00 AM IST.",
                "ist_time": now_dt.strftime("%I:%M:%S %p IST")
            }

        close_hhmm = mcx_close_hhmm(now_dt)
        squareoff_hhmm = _sub_minutes(close_hhmm, 25)          # brokers square off 25 min before close
        prime_start = ny_time_in_ist_hhmm(now_dt, 8, 30)       # US energy/metals day session
        prime_end = ny_time_in_ist_hhmm(now_dt, 12, 0)
        # 2. Overnight closure
        if time_int < 900 or time_int >= close_hhmm:
            return {
                "is_open": False,
                "phase": "MARKET_CLOSED",
                "phase_label": "MCX: CLOSED (OVERNIGHT)",
                "trade_permission": False,
                "badge_class": "bg-slate-800 text-slate-400 border-slate-700",
                "guidance": "Overnight session closed. MCX trading reopens at 09:00 AM IST.",
                "ist_time": now_dt.strftime("%I:%M:%S %p IST")
            }

        # 3. Check Official Indian MCX Holiday Calendar
        date_str = now_dt.strftime("%Y-%m-%d")
        from src.utils.indian_market_calendar import MCX_FULL_DAY_HOLIDAYS, MCX_MORNING_CLOSED_HOLIDAYS
        if date_str in MCX_FULL_DAY_HOLIDAYS:
            return {
                "is_open": False,
                "phase": "MCX_HOLIDAY_CLOSED",
                "phase_label": "🏛️ MCX: CLOSED (HOLIDAY)",
                "trade_permission": False,
                "badge_class": "bg-amber-950 text-amber-300 border-amber-500/50",
                "guidance": f"MCX Full-Day Holiday ({MCX_FULL_DAY_HOLIDAYS[date_str]})",
                "ist_time": now_dt.strftime("%I:%M:%S %p IST")
            }
        if date_str in MCX_MORNING_CLOSED_HOLIDAYS and time_int < 1700:
            return {
                "is_open": False,
                "phase": "MCX_HOLIDAY_CLOSED",
                "phase_label": "🏛️ MCX: CLOSED (MORNING HOLIDAY)",
                "trade_permission": False,
                "badge_class": "bg-amber-950 text-amber-300 border-amber-500/50",
                "guidance": f"MCX Morning Session Holiday ({MCX_MORNING_CLOSED_HOLIDAYS[date_str]}). Evening opens 17:00 IST.",
                "ist_time": now_dt.strftime("%I:%M:%S %p IST")
            }
            
        # Mandatory square-off
        if squareoff_hhmm <= time_int < close_hhmm:
            return {
                "is_open": True,
                "phase": "INTRADAY_SQUARE_OFF",
                "phase_label": "🛑 MANDATORY SQUARE-OFF",
                "trade_permission": False,
                "badge_class": "bg-rose-950 text-rose-300 border-rose-500/50",
                "guidance": f"Intraday square-off window active (from {squareoff_hhmm // 100:02d}:{squareoff_hhmm % 100:02d} IST). Exit all open MIS positions.",
                "ist_time": now_dt.strftime("%I:%M:%S %p IST")
            }
            
        # US Prime Session (Golden Trading Window)
        if prime_start <= time_int <= prime_end:
            return {
                "is_open": True,
                "phase": "US_SESSION_PRIME",
                "phase_label": "🔥 US SESSION PRIME IGNITION",
                "trade_permission": True,
                "badge_class": "bg-emerald-950 text-emerald-300 border-emerald-500/50",
                "guidance": "NYMEX & COMEX open. Trading window (6-week replay: 5 calls, 60% won at 1R).",
                "ist_time": now_dt.strftime("%I:%M:%S %p IST")
            }
            
        # Europe session: the 6-week replay (/api/session-study, 2 Dec 2026) found 17:00-19:00 IST the best
        # window (12 calls, 58% won at 1R, +0.5R at 2R), so new trades are allowed from 17:00 (MCX_TRADE_FROM).
        trade_from = int(os.getenv("MCX_TRADE_FROM", "1700"))
        if trade_from <= time_int < prime_start:
            return {
                "is_open": True,
                "phase": "EUROPE_SESSION",
                "phase_label": "🌍 EUROPE SESSION (TRADING)",
                "trade_permission": True,
                "badge_class": "bg-emerald-950 text-emerald-300 border-emerald-500/50",
                "guidance": "Europe session. Best window in the 6-week replay of our rules. New trades allowed.",
                "ist_time": now_dt.strftime("%I:%M:%S %p IST")
            }

        # Pre-US Compression Window
        if 1400 <= time_int < prime_start:
            return {
                "is_open": True,
                "phase": "PRE_US_COMPRESSION",
                "phase_label": "📦 PRE-US COMPRESSION",
                "trade_permission": False,
                "badge_class": "bg-amber-950 text-amber-300 border-amber-500/50",
                "guidance": "Afternoon: our rules lost money in this window in the 6-week replay (5 calls, 1 won). No new trades until 17:00.",
                "ist_time": now_dt.strftime("%I:%M:%S %p IST")
            }
            
        # Late US Session
        if prime_end < time_int < squareoff_hhmm:
            return {
                "is_open": True,
                "phase": "US_LATE_SESSION",
                "phase_label": "🌙 US LATE CONSOLIDATION",
                "trade_permission": False,
                "badge_class": "bg-blue-950 text-blue-300 border-blue-500/50",
                "guidance": "Late US session. Manage existing positions with trailing stops; no new breakout entries.",
                "ist_time": now_dt.strftime("%I:%M:%S %p IST")
            }
            
        # Morning / Asian session
        return {
            "is_open": True,
            "phase": "ASIAN_MORNING",
            "phase_label": "☕ ASIAN SESSION (STANDBY)",
            "trade_permission": False,
            "badge_class": "bg-slate-800 text-slate-300 border-slate-700",
            "guidance": "Morning: our rules lost money here in the 6-week replay (2 calls, both lost). No new trades until 17:00.",
            "ist_time": now_dt.strftime("%I:%M:%S %p IST")
        }

