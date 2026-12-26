"""
FinPlus+ Commodity Scheduler
Executes automated 15-minute quantitative scanning, EIA shield monitoring, and alert dispatch.
"""

import time
import threading
from typing import Dict, Any, List
from datetime import datetime

from config.settings import COMMODITY_SPECS
from src.feeds.commodity_feed import CommodityMarketFeed
from src.feeds.indmoney_commodity_feed import INDMoneyCommodityFeed, PRICE_STALE_SECONDS
from src.analytics.commodity_luxalgo_engine import CommodityLuxAlgoEngine
from src.analytics.commodity_priority_engine import CommodityPriorityEngine
from src.analytics.session_clock import MCXSessionClock
from src.analytics.eia_calendar_shield import EIACalendarShield
from src.notifications.journal_sender import send_pick
from src.analytics.book_queue import add_to_reason
from src.analytics.candle_confirm import CandleConfirm
from src.utils.time_and_logger import setup_logger, get_utc_iso, get_ist_now

logger = setup_logger("CommodityScheduler")

class HoldConfirm:
    """A live breakout counts only if it is still there on a later scan 45 s - 4 min after first seen."""

    def __init__(self, min_gap: float = 45.0, max_gap: float = 240.0):
        self.min_gap, self.max_gap = min_gap, max_gap
        self.first_seen: Dict[str, float] = {}

    def confirm(self, symbol: str, direction: str, now: float = None) -> bool:
        now = time.time() if now is None else now
        key = f"{symbol}|{direction}"
        for k in [k for k in self.first_seen if k.startswith(symbol + "|") and k != key]:
            del self.first_seen[k]  # direction flipped: start again
        seen = self.first_seen.get(key)
        if seen is None or now - seen > self.max_gap:
            self.first_seen[key] = now
            return False
        return now - seen >= self.min_gap

    def reset(self, symbol: str) -> None:
        for k in [k for k in self.first_seen if k.startswith(symbol + "|")]:
            del self.first_seen[k]


CONFIRMED_DIRECTIONS = {"BUY LONG (BREAKOUT)": "LONG", "SELL SHORT (BREAKDOWN)": "SHORT"}


def _contract_scrip(symbol: str):
    from src.feeds.indmoney_commodity_feed import ACTIVE_MCX_CONTRACTS
    return (ACTIVE_MCX_CONTRACTS.get(symbol) or {}).get("scrip_code")


def build_journal_pick(symbol: str, analysis: Dict[str, Any], quote: Dict[str, Any]):
    """Returns the journal payload for a confirmed breakout/breakdown, else None."""
    direction = CONFIRMED_DIRECTIONS.get(str(analysis.get("directive", "")).strip())
    entry = float(analysis.get("entry_price") or 0)
    stop = float(analysis.get("stop_loss") or 0)
    if not direction or entry <= 0 or stop <= 0:
        return None
    target = float(analysis.get("target_1") or 0) or None
    return {
        "source": "commodity",
        "market": "MCX",
        "symbol": symbol,
        "direction": direction,
        "entry": round(entry, 2),
        "stop_loss": round(stop, 2),
        "target": round(target, 2) if target else None,
        "scrip_code": quote.get("scrip_code") or _contract_scrip(symbol),
        "instrument": analysis.get("broker_trading_symbol") or symbol,
        "score": float(analysis.get("confluence_score") or 0),
        "reason": str(analysis.get("reason") or "")[:300],
        "lot_size": quote.get("lot_size"),
    }


class CommodityScheduler:
    def __init__(self):
        self.feed = CommodityMarketFeed(cache_ttl_seconds=60)
        self.ind_feed = INDMoneyCommodityFeed(cache_ttl_seconds=3)
        self.engine = CommodityLuxAlgoEngine()
        self.hold = HoldConfirm()   # no longer used for picks (kept for its tests); see CandleConfirm
        self.confirm = CandleConfirm()
        
        self.latest_scan_results: Dict[str, Any] = {}
        self.last_scan_time_utc: str = ""
        self._lock = threading.Lock()
        self.is_running = False
        self._thread: threading.Thread = None

    def get_latest_scan_results(self) -> Dict[str, Any]:
        """Thread-safe accessor for the latest scan results."""
        with self._lock:
            return dict(self.latest_scan_results) if self.latest_scan_results else {}

    def run_full_scan(self) -> Dict[str, Any]:
        """
        Executes an instant scan across Crude Oil Mini, Nat Gas Mini, and Gold Petal.
        Grounds live quotes, Open Interest, and contracts strictly on INDstocks API.
        """
        logger.info("Executing comprehensive MCX Commodity scan with INDstocks live broker feed...")
        results = {}
        
        session_info = MCXSessionClock.get_session_info()
        self.ind_feed.refresh_instruments()  # once a day: today's contracts + roll
        ind_quotes = self.ind_feed.fetch_live_quotes()
        if time.time() - self.ind_feed._cache_time > PRICE_STALE_SECONDS:
            ind_quotes = {}  # older than 2 minutes: NO DATA, an old price is never traded as a live one
        
        for symbol in COMMODITY_SPECS.keys():
            try:
                df = self.feed.fetch_15m_candles(symbol, period="5d")
                live = float((ind_quotes.get(symbol) or {}).get("ltp") or 0)
                analysis = self.engine.analyze_commodity(symbol, df, live_ltp=live or None)
                try:  # permanent copy of candles + every breakout decision (Journal archive)
                    from src.notifications import archive_sender
                    archive_sender.push_df(f"MCX:{symbol}", df)
                    d_ = str(analysis.get("directive", ""))
                    r_ = str(analysis.get("reason", ""))
                    if "BREAKOUT" in d_ or "BREAKDOWN" in d_ or "skipped" in r_ or "VETOED" in r_ or "lacks volume" in r_ or "No live range" in r_:
                        state = ("BULLISH_IGNITION" if "LONG" in d_ else "BEARISH_IGNITION") if ("BREAKOUT" in d_ or "BREAKDOWN" in d_) else (
                            "REJECTED_ORDER_FLOW" if "order flow" in r_ else "LATE_SKIPPED" if "extended" in r_ else
                            "AWAITING_VOLUME" if "volume" in r_ else "NO_LIVE_BOX" if "No live range" in r_ else "REJECTED_EMA50")
                        archive_sender.log_decision(f"MCX:{symbol}", "MCX", state,
                                                    1 if ("LONG" in d_ or "above" in r_ or "Breakout" in r_) else -1,
                                                    analysis.get("ltp"), analysis.get("box_top"), analysis.get("stop_loss"), r_,
                                                    {"box": analysis.get("range_box"), "box_top": analysis.get("box_top"),
                                                     "box_bottom": analysis.get("box_bottom")})
                except Exception as arch_err:
                    logger.debug(f"Archive skipped for {symbol}: {arch_err}")
                
                # Ground LTP, High, Low, and OI with INDstocks live broker quote
                if symbol in ind_quotes:
                    iq = ind_quotes[symbol]
                    if iq.get("ltp", 0) > 0:
                        analysis["ltp"] = iq["ltp"]
                        analysis["high"] = iq["high"]
                        analysis["low"] = iq["low"]
                        analysis["open_interest"] = iq["open_interest"]
                        analysis["volume"] = iq["volume"]
                        analysis["broker_trading_symbol"] = iq["trading_symbol"]
                        analysis["broker_security_id"] = iq["security_id"]
                        analysis["source"] = "INDstocks Broker API"
                
                # Determine associated Option Directive (CE / PE)
                opt_directive = CommodityPriorityEngine.determine_option_directive(symbol, analysis)
                
                # Attach exact INDstocks option contract details
                if opt_directive.get("type") in ("CALL", "PUT"):
                    opt_type = "CE" if opt_directive["type"] == "CALL" else "PE"
                    atm_strike = opt_directive.get("strike_price", 0)
                    exact_contract = self.ind_feed.find_atm_option_contract(symbol, opt_type, atm_strike)
                    if exact_contract:
                        opt_directive["trading_symbol"] = exact_contract["trading_symbol"]
                        opt_directive["security_id"] = exact_contract["security_id"]
                        opt_directive["scrip_code"] = exact_contract["scrip_code"]
                        opt_directive["contract"] = exact_contract["trading_symbol"]
                        opt_directive["recommended_action"] = f"BUY {exact_contract['trading_symbol']} ({opt_directive['type']})"
                
                analysis["option_directive"] = opt_directive
                results[symbol] = analysis
                
                # Confirmed breakouts only go to the Journal (the paper trader), and only in the US
                # session window (the app's own trade window; Asian morning / late session = no new entries).
                # Since 17-Dec-2026 a live breakout only starts a wait: the breakout candle must close beyond the box
                # and the next 15m candle must confirm it (src/analytics/candle_confirm.py). Entry = that candle's close.
                pick = build_journal_pick(symbol, analysis, ind_quotes.get(symbol, {})) if session_info.get("trade_permission") else None
                confirmed, note = self.confirm.update(symbol, pick, analysis, df, get_ist_now(),
                                                      allow_entry=bool(session_info.get("trade_permission")))
                analysis["confirmation"] = self.confirm.status(symbol)
                if confirmed:
                    bar_key = confirmed.pop("_bar_key")
                    send_pick(add_to_reason(confirmed, ind_quotes.get(symbol)), bar_key=bar_key)
                # TEST: trend-continuation pullback (scorecard only, never the phone). Own window 12:00-22:30.
                try:
                    from src.analytics import trend_signal
                    now_t = get_ist_now()
                    ts = trend_signal.latest(symbol, df, now_t)
                    analysis["trend_test"] = ({"direction": "LONG" if ts["dir"] > 0 else "SHORT", "entry": round(ts["entry"], 2),
                                               "stop": round(ts["stop"], 2), "bar": ts["bar_time"].strftime("%H:%M")}
                                              if ts else None)
                    if ts:
                        tpick = trend_signal.journal_pick(symbol, ts, ind_quotes.get(symbol, {}), _contract_scrip(symbol))
                        send_pick(add_to_reason(tpick, ind_quotes.get(symbol)), bar_key="trend " + ts["bar_time"].strftime("%Y-%m-%d %H:%M"))
                except Exception as trend_err:
                    logger.debug(f"Trend test skipped for {symbol}: {trend_err}")
                # TEST: 30-minute breakout paper trades, Natural Gas and Gold Petal (scorecard only, never the phone)
                try:
                    from src.analytics import breakout_test
                    bt = breakout_test.run(self.feed, symbol, df, get_ist_now(), ind_quotes.get(symbol, {}), _contract_scrip(symbol))
                    if bt:
                        send_pick(add_to_reason(bt[0], ind_quotes.get(symbol)), bar_key=bt[1])
                except Exception as bt_err:
                    logger.warning(f"Breakout test skipped for {symbol}: {type(bt_err).__name__}: {bt_err}")
                # TEST: Crude 20/50 EMA cross on 30-minute candles, held until the reverse cross (scorecard only)
                try:
                    from src.analytics import crude_ema_cross
                    from src.feeds.indmoney_commodity_feed import ACTIVE_MCX_CONTRACTS
                    ec = crude_ema_cross.run(symbol, df, get_ist_now(), ind_quotes.get(symbol, {}), ACTIVE_MCX_CONTRACTS.get(symbol) or {})
                    if ec:
                        send_pick(add_to_reason(ec[0], ind_quotes.get(symbol)), bar_key=ec[1])
                except Exception as ec_err:
                    logger.warning(f"Crude EMA cross test skipped: {type(ec_err).__name__}: {ec_err}")
            except Exception as e:
                logger.error(f"Error during scan of {symbol}: {e}")
                err_res = self.engine._empty_result(symbol, f"Scan error: {str(e)}")
                err_res["option_directive"] = CommodityPriorityEngine.determine_option_directive(symbol, err_res)
                results[symbol] = err_res

        # Select the single #1 Best Commodity to Trade right now
        priority_trade = CommodityPriorityEngine.select_priority_commodity(results)

        scan_payload = {
            "timestamp_utc": get_utc_iso(),
            "timestamp_ist": get_ist_now().strftime("%I:%M:%S %p IST"),
            "session": session_info,
            "priority_trade": priority_trade,
            "commodities": results
        }
        with self._lock:
            self.latest_scan_results = scan_payload
            self.last_scan_time_utc = scan_payload["timestamp_utc"]
        logger.info("Scan completed successfully across all 3 commodity derivatives.")
        return scan_payload

    def start_background_loop(self, interval_seconds: int = 60):
        """Starts background monitoring loop."""
        if self.is_running:
            return
            
        self.is_running = True
        
        def _loop():
            logger.info(f"Commodity background daemon started (polling interval: {interval_seconds}s)")
            # Run initial scan immediately
            self.run_full_scan()
            
            while self.is_running:
                try:
                    time.sleep(interval_seconds)
                    session = MCXSessionClock.get_session_info()
                    # If MCX is open, run scheduled refresh
                    if session["is_open"]:
                        self.run_full_scan()
                except Exception as e:
                    logger.error(f"Error in background scheduler loop: {e}")
                    
        self._thread = threading.Thread(target=_loop, daemon=True)
        self._thread.start()

    def stop(self):
        """Stops background loop."""
        self.is_running = False

