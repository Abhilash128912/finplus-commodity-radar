"""
FinPlus+ Commodity Market Data Feed (100% INDstocks / INDmoney Broker API)
Fetches MCX 15m historical candles and live quotes directly in INR via INDstocks API.
Zero yfinance dependency.
"""

import time
import datetime
import pandas as pd
import requests
from typing import Dict, Any, Optional

from config.settings import COMMODITY_SPECS
from src.feeds.indmoney_commodity_feed import ACTIVE_MCX_CONTRACTS, INDMoneyCommodityFeed
from src.utils.time_and_logger import setup_logger

logger = setup_logger("CommodityFeed")


class CommodityMarketFeed:
    BASE_URL = "https://api.indstocks.com"
    HISTORICAL_ENDPOINT = "/market/historical/15minute"

    def __init__(self, cache_ttl_seconds: int = 60, ind_feed: Optional[INDMoneyCommodityFeed] = None):
        self.cache_ttl = cache_ttl_seconds
        self._candle_cache: Dict[str, Any] = {}
        self.ind_feed = ind_feed

    def _get_ind_feed(self) -> INDMoneyCommodityFeed:
        if self.ind_feed is None:
            self.ind_feed = INDMoneyCommodityFeed(cache_ttl_seconds=15)
        return self.ind_feed

    def _fetch_window(self, symbol: str, scrip: str, start_ms: int, end_ms: int):
        """One broker call (max 7 days). Returns the candle list, [] when empty, None on error."""
        try:
            headers = self._get_ind_feed()._get_valid_headers()
            resp = requests.get(f"{self.BASE_URL}{self.HISTORICAL_ENDPOINT}", headers=headers,
                                params={"scrip-codes": scrip, "start_time": start_ms, "end_time": end_ms}, timeout=10.0)
        except Exception as e:
            logger.warning(f"Historical candles request failed for {symbol}: {type(e).__name__}")
            return None
        if resp.status_code != 200:
            logger.warning(f"Historical candles for {symbol} ({scrip}): HTTP {resp.status_code} {resp.text[:120]}")
            return None
        try:
            return ((resp.json().get("data") or {}).get(scrip) or {}).get("candles") or []
        except ValueError:
            return []

    def fetch_15m_candles(self, symbol: str, period: str = "5d") -> pd.DataFrame:
        """
        Fetches real 15-minute MCX candles from INDstocks:
            GET /market/historical/15minute?scrip-codes=MCX_x&start_time=<ms>&end_time=<ms>
        (documented at https://api-docs.indstocks.com/historicalData; max 7 days per call).
        Returns an EMPTY frame when the broker gives no candles. Never builds synthetic bars
        (AGENT_RULES: never invent data) - the engine then reports NO DATA instead of a fake signal.
        """
        if symbol not in COMMODITY_SPECS and symbol not in ACTIVE_MCX_CONTRACTS:
            logger.error(f"Unknown commodity symbol: {symbol}")
            return pd.DataFrame()

        cache_key = f"{symbol}_15m"
        now = time.time()
        entry = self._candle_cache.get(cache_key)
        if entry and (now - entry["timestamp"]) < self.cache_ttl:
            return entry["data"].copy()

        meta = ACTIVE_MCX_CONTRACTS.get(symbol)
        if not meta:
            return pd.DataFrame()
        scrip = meta["scrip_code"]
        end_ms = int(now * 1000)
        week_ms = 7 * 24 * 3600 * 1000  # broker maximum per call for 15minute

        candles = self._fetch_window(symbol, scrip, end_ms - week_ms, end_ms)
        if candles is None:
            return pd.DataFrame()
        # Older weeks: ATR 500 (TradingView default) needs ~520 bars, about two weeks of MCX sessions. Three older
        # weeks are kept (so one failed download never leaves too few bars and no range on the chart).
        # They do not change during the day: each is downloaded once every 6 hours, retried after 5 min if it failed.
        older_all = []
        for w in (1, 2, 3):
            old_key = f"{symbol}_15m_older{w}"
            old = self._candle_cache.get(old_key)
            if not old or (now - old["timestamp"]) > (6 * 3600 if old.get("data") else 300):
                got = self._fetch_window(symbol, scrip, end_ms - (w + 1) * week_ms, end_ms - w * week_ms) or []
                if got or not old:
                    old = {"data": got, "timestamp": now}
                else:
                    old["timestamp"] = now  # keep the last good copy, retry later
                self._candle_cache[old_key] = old
            older_all = old["data"] + older_all
        seen = {c.get("ts") for c in candles}
        candles = [c for c in older_all if c.get("ts") not in seen] + candles
        if not candles:
            logger.warning(f"Historical candles for {symbol} ({scrip}): broker returned none")
            return pd.DataFrame()

        df = pd.DataFrame(candles).rename(columns={"o": "Open", "h": "High", "l": "Low", "c": "Close", "v": "Volume"})
        for c in ("Open", "High", "Low", "Close", "Volume"):
            df[c] = pd.to_numeric(df.get(c), errors="coerce")
        df = df.dropna(subset=["Open", "High", "Low", "Close"])
        df["Volume"] = df["Volume"].fillna(0)
        if "ts" in df.columns:
            df = df.drop_duplicates("ts", keep="last").sort_values("ts")
            df.index = pd.to_datetime(df["ts"], unit="s", utc=True).dt.tz_convert("Asia/Kolkata")
            df = df.drop(columns=["ts"])
        df = df[["Open", "High", "Low", "Close", "Volume"]]
        self._candle_cache[cache_key] = {"data": df, "timestamp": now}
        logger.info(f"Historical candles for {symbol}: {len(df)} x 15m bars from INDstocks")
        return df.copy()
