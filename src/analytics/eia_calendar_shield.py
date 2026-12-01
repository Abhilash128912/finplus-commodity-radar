"""
FinPlus+ EIA Inventory Calendar & News Shield
Prevents costly slippage & spread blowouts around weekly US Energy Information Administration releases.
- Wednesday 20:00 IST: Weekly Petroleum Status Report (Crude Oil)
- Thursday 20:00 IST: Weekly Natural Gas Storage Report (Natural Gas)
"""

from datetime import datetime
from typing import Dict, Any
from src.utils.time_and_logger import get_ist_now
from src.analytics.session_clock import ny_time_in_ist_hhmm


def _fmt(hhmm: int) -> str:
    return f"{hhmm // 100:02d}:{hhmm % 100:02d} IST"


def _add(hhmm: int, mins: int) -> int:
    t = (hhmm // 100) * 60 + hhmm % 100 + mins
    return (t // 60) * 100 + t % 60

class EIACalendarShield:
    @staticmethod
    def get_shield_status(symbol: str, now_dt: datetime = None) -> Dict[str, Any]:
        """
        Evaluates whether the EIA News Shield should freeze new trading entries for the given symbol.
        """
        if now_dt is None:
            now_dt = get_ist_now()
            
        weekday = now_dt.weekday() # 2=Wednesday, 3=Thursday
        hour = now_dt.hour
        minute = now_dt.minute
        time_int = hour * 100 + minute
        
        is_crude = (symbol == "CRUDEOILM")
        is_natgas = (symbol == "NATGASMINI")
        
        # Gold is not directly governed by EIA weekly inventories
        if not is_crude and not is_natgas:
            return {
                "shield_active": False,
                "status": "CLEAR",
                "badge_class": "text-slate-400 bg-slate-800/40 border-slate-700",
                "message": "N/A (Metals not subject to EIA storage reports)",
                "next_event": "FOMC / US CPI / Non-Farm Payrolls"
            }
            
        # Target day & time:
        # Wednesday (weekday 2) for Crude
        # Thursday (weekday 3) for Natgas
        event_weekday = 2 if is_crude else 3
        event_name = "EIA Petroleum Inventory" if is_crude else "EIA Natural Gas Storage"
        
        # EIA reports are released at 10:30 New York time: 20:00 IST in US summer, 21:00 IST in US winter
        release = ny_time_in_ist_hhmm(now_dt, 10, 30)
        shield_from, shield_to = _add(release, -10), _add(release, 10)
        if weekday == event_weekday:
            # Shield freezes new entries from 10 min before to 10 min after the release
            if shield_from <= time_int <= shield_to:
                return {
                    "shield_active": True,
                    "status": "SHIELD_ACTIVE",
                    "badge_class": "text-rose-300 bg-rose-950/80 border-rose-500/60 animate-pulse",
                    "message": f"🚨 EIA SHIELD ACTIVE ({event_name}). Trading frozen until {_fmt(shield_to)} to avoid spread blowouts.",
                    "next_event": f"Report releasing NOW ({now_dt.strftime('%I:%M %p')})"
                }
            elif _add(release, -120) <= time_int < shield_from:
                mins_left = ((shield_from // 100) * 60 + shield_from % 100) - (hour * 60 + minute)
                return {
                    "shield_active": False,
                    "status": "UPCOMING",
                    "badge_class": "text-amber-300 bg-amber-950/80 border-amber-500/60",
                    "message": f"⚠️ {event_name} due in {mins_left} mins ({_fmt(release)}). Prepare for elevated volatility.",
                    "next_event": f"Today at {_fmt(release)}"
                }
            elif shield_to < time_int <= _add(release, 30):
                return {
                    "shield_active": False,
                    "status": "POST_RELEASE",
                    "badge_class": "text-emerald-300 bg-emerald-950/80 border-emerald-500/60",
                    "message": f"✅ {event_name} landed. Institutional direction confirmed; normal trading resumed.",
                    "next_event": "Complete for this week"
                }
                
        # Non-event days / outside window
        days_ahead = (event_weekday - weekday) % 7
        day_str = "Wednesday" if is_crude else "Thursday"
        return {
            "shield_active": False,
            "status": "CLEAR",
            "badge_class": "text-emerald-400 bg-emerald-950/30 border-emerald-600/30",
            "message": f"Clear • Next {event_name}: {day_str} {_fmt(release)}",
            "next_event": f"{day_str} {_fmt(release)}"
        }

