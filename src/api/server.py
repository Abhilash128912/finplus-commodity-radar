"""
FinPlus+ MCX Commodity Radar - FastAPI REST API & Server Layer
Port: 8002
"""

import os
import sys

# This app's own folder first, so its own finplus_core (client-only auth) is always the one used
_RADAR_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _RADAR_DIR not in sys.path:
    sys.path.insert(0, _RADAR_DIR)

from contextlib import asynccontextmanager
import time
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from typing import Dict, Any, Optional

from config.settings import APP_NAME, APP_CODE, SERVER_PORT
import src.utils.alert_guard  # noqa: F401  (only the Journal messages the phone)
from src.scheduler.commodity_scheduler import CommodityScheduler
from src.analytics.session_clock import MCXSessionClock
from src.analytics.eia_calendar_shield import EIACalendarShield
from src.utils.time_and_logger import setup_logger, get_utc_iso, get_ist_now

logger = setup_logger("CommodityServer")

# Lazy/safe global scheduler instance (avoid import-time crash when INDMONEY_* env vars are absent)
scheduler: Optional[CommodityScheduler] = None
_scheduler_init_error: Optional[str] = None


def get_scheduler() -> Optional[CommodityScheduler]:
    global scheduler, _scheduler_init_error
    if scheduler is not None:
        return scheduler
    try:
        scheduler = CommodityScheduler()
        _scheduler_init_error = None
    except Exception as e:
        _scheduler_init_error = str(e)
        logger.warning(f"CommodityScheduler initialization unavailable: {e}")
    return scheduler


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info(f"Starting {APP_NAME} ({APP_CODE}) on port {SERVER_PORT}...")
    sched = get_scheduler()
    if sched is not None:
        sched.start_background_loop(interval_seconds=30)
    else:
        logger.warning(f"Background scheduler not started: {_scheduler_init_error}")
    yield
    logger.info("Shutting down Commodity Radar...")
    if scheduler is not None:
        scheduler.stop()

app = FastAPI(title=APP_NAME, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Paths
BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FRONTEND_DIR = os.path.join(BASE_DIR, "frontend")
os.makedirs(FRONTEND_DIR, exist_ok=True)

# Mount static folder
app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")

@app.api_route("/", methods=["GET", "HEAD"])
def serve_dashboard():
    index_path = os.path.join(FRONTEND_DIR, "index.html")
    if os.path.exists(index_path):
        return FileResponse(index_path)
    return JSONResponse({"status": "ready", "message": "Frontend index.html initializing..."})

@app.api_route("/health", methods=["GET", "HEAD"])
def health_check():
    return {"status": "ok", "app": APP_NAME, "version": os.getenv("RENDER_GIT_COMMIT", "")[:7] or None}

@app.api_route("/launch", methods=["GET", "HEAD"])
def serve_launch_pad():
    """Launch pad: a plain page of links to the other apps. Uses no market data and no login."""
    return FileResponse(os.path.join(FRONTEND_DIR, "launch.html"))

@app.get("/floater")
def serve_floater():
    floater_path = os.path.join(FRONTEND_DIR, "floater.html")
    if os.path.exists(floater_path):
        return FileResponse(floater_path)
    return JSONResponse({"status": "ready", "message": "Frontend floater.html initializing..."})

def _price_age(sched) -> Dict[str, Any]:
    """When the broker last gave a price. Older than 2 minutes (or never) = stale."""
    at = float(getattr(getattr(sched, "ind_feed", None), "_cache_time", 0.0) or 0.0)
    if not at:
        return {"prices_as_of": None, "prices_stale": True}
    from datetime import datetime, timedelta, timezone
    ist = datetime.fromtimestamp(at, timezone(timedelta(hours=5, minutes=30)))
    return {"prices_as_of": ist.strftime("%d %b %I:%M:%S %p IST"), "prices_stale": time.time() - at > 120}


@app.get("/api/status")
def get_system_status() -> Dict[str, Any]:
    session = MCXSessionClock.get_session_info()
    sched = get_scheduler()
    if sched is None:
        gateway_status = f"GATEWAY: DEGRADED ({_scheduler_init_error or 'SCHEDULER UNAVAILABLE'})"
    else:
        auth_client = getattr(getattr(sched, "ind_feed", None), "auth_client", None)
        cooldown_until = getattr(getattr(sched, "ind_feed", None), "_broker_cooldown_until", 0.0)
        if auth_client is None:
            gateway_status = "GATEWAY: DEGRADED (AUTH CLIENT UNAVAILABLE)"
        elif time.time() < cooldown_until:
            gateway_status = "GATEWAY: COOLDOWN (INDSTOCKS RATE/AUTH BACKOFF)"
        elif auth_client.is_token_valid():
            gateway_status = "GATEWAY: ONLINE (INDSTOCKS MCX AUTHENTICATED)"
        elif auth_client.access_token:
            gateway_status = "GATEWAY: TOKEN EXPIRED (REFRESH REQUIRED)"
        else:
            gateway_status = "GATEWAY: UNAUTHENTICATED (NO ACTIVE TOKEN)"

    return {
        "app_name": APP_NAME,
        "app_code": APP_CODE,
        "port": SERVER_PORT,
        "status": "ONLINE",
        "exchange_session": session["phase_label"],
        "exchange_open": session["is_open"],
        "gateway_status": gateway_status,
        "contracts_source": getattr(getattr(sched, "ind_feed", None), "contracts_source", "NO DATA"),
        **_price_age(sched),
        "utc_time": get_utc_iso(),
        "ist_time": get_ist_now().strftime("%I:%M:%S %p IST"),
        "trade_alerts": "Journal -> Pushover (score 90+)"
    }

@app.get("/api/scan")
def get_latest_scan() -> Dict[str, Any]:
    """Read-only view of the latest scan (scans run on the background schedule)."""
    sched = get_scheduler()
    if sched is None:
        raise HTTPException(status_code=503, detail=f"Scheduler unavailable: {_scheduler_init_error}")
    latest = sched.get_latest_scan_results()
    if not latest:
        return sched.run_full_scan()
    return latest

@app.get("/api/live-quotes")
def get_live_quotes() -> Dict[str, Any]:
    """Live MCX prices for the dashboard (broker quotes, cached 3 s). Signals still come from the scan."""
    sched = get_scheduler()
    if sched is None:
        raise HTTPException(status_code=503, detail="Scheduler unavailable")
    q = sched.ind_feed.fetch_live_quotes(max_age_seconds=3)
    return {"ist_time": get_ist_now().strftime("%I:%M:%S %p IST"), **_price_age(sched),
            "quotes": {k: {"ltp": v.get("ltp"), "change_pct": v.get("change_pct")} for k, v in (q or {}).items()}}


@app.get("/api/candles/{symbol}")
def get_candles(symbol: str, bars: int = 120) -> Dict[str, Any]:
    """Recent 15m MCX candles (the same data the scan uses), newest last. For checking why a move was or wasn't traded."""
    sched = get_scheduler()
    if sched is None:
        raise HTTPException(status_code=503, detail="Scheduler unavailable")
    df = sched.feed.fetch_15m_candles(symbol.upper(), period="5d")
    if df is None or df.empty:
        return {"symbol": symbol.upper(), "candles": []}
    df = df.tail(max(10, min(bars, 600)))
    out = []
    for ts, r in df.iterrows():
        out.append({"time_ist": ts.tz_convert("Asia/Kolkata").strftime("%d %b %H:%M") if getattr(ts, "tzinfo", None) else str(ts),
                    "o": float(r["Open"]), "h": float(r["High"]), "l": float(r["Low"]), "c": float(r["Close"]),
                    "v": float(r.get("Volume", 0) or 0)})
    return {"symbol": symbol.upper(), "candles": out}


@app.get("/api/session-study")
def session_study(weeks: int = 6) -> Dict[str, Any]:
    """Replays the rules on the last few weeks and shows which hours give the best trades (runs in the background)."""
    from src.analytics import session_study as ss
    return ss.start(max(3, min(weeks, 10)))


@app.get("/api/trend-study")
def trend_study(weeks: int = 6) -> Dict[str, Any]:
    """Backtest of a trend-continuation (pullback) setup at every hour of the MCX day (runs in the background)."""
    from src.analytics import trend_study as ts
    return ts.start(max(3, min(weeks, 10)))


@app.get("/api/eia-shield")
def get_eia_shield_status() -> Dict[str, Any]:
    crude = EIACalendarShield.get_shield_status("CRUDEOILM")
    natgas = EIACalendarShield.get_shield_status("NATGASMINI")
    return {
        "crude_oil": crude,
        "natural_gas": natgas,
        "timestamp_utc": get_utc_iso()
    }
