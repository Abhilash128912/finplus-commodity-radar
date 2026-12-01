"""
FinPlus+ INDstocks MCX Commodity Feed
Direct, official broker integration with INDstocks API (https://api.indstocks.com).
Fetches live MCX quotes, Open Interest, Day High/Low, and Options chains for:
  - Crude Oil Mini (CRUDEOILM)
  - Natural Gas Mini (NATGASMINI)
  - Gold Petal (GOLDPETAL)
"""

import os
import sys

_RADAR_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _RADAR_DIR not in sys.path:
    sys.path.insert(0, _RADAR_DIR)

import time
import json
import pandas as pd
import requests
from typing import Dict, Any, List, Optional
from datetime import datetime

# Import INDstocks authentication client from finplus_core
from finplus_core.auth import INDMoneyAuthClient
from src.utils.time_and_logger import setup_logger

logger = setup_logger("INDMoneyCommodityFeed")

# Verified Active MCX Contract Security IDs on INDstocks
ACTIVE_MCX_CONTRACTS = {
    "CRUDEOILM": {
        "security_id": "576265",
        "scrip_code": "MCX_576265",
        "trading_symbol": "CRUDEOILM 18 Dec Fut",
        "lot_size": 10,
        "tick_size": 1.0,
        "rupee_multiplier": 10.0,
        "strike_step": 50,
        "display_name": "Crude Oil Mini"
    },
    "NATGASMINI": {
        "security_id": "578250",
        "scrip_code": "MCX_578250",
        "trading_symbol": "NATGASMINI 28 Dec Fut",
        "lot_size": 250,
        "tick_size": 0.10,
        "rupee_multiplier": 250.0,
        "strike_step": 5,
        "display_name": "Natural Gas Mini"
    },
    "GOLDPETAL": {
        "security_id": "574841",
        "scrip_code": "MCX_574841",
        "trading_symbol": "GOLDPETAL 30 Nov Fut",
        "lot_size": 1,
        "tick_size": 1.0,
        "rupee_multiplier": 1.0,
        "strike_step": 500,
        "display_name": "Gold Petal"
    }
}

ROLL_DAYS_BEFORE_EXPIRY = 3


class INDMoneyCommodityFeed:
    BASE_URL = "https://api.indstocks.com"
    QUOTES_ENDPOINT = "/market/quotes/full"
    INSTRUMENTS_ENDPOINT = "/market/instruments?source=mcx"

    def __init__(self, cache_ttl_seconds: int = 15):
        self.cache_ttl = cache_ttl_seconds
        self.auth_client = INDMoneyAuthClient()
        self._quote_cache: Dict[str, Any] = {}
        self._cache_time: float = 0.0
        self._broker_cooldown_until: float = 0.0
        self._instruments_df: Optional[pd.DataFrame] = None
        self._instruments_date: Optional[str] = None
        self.refresh_instruments()

    def refresh_instruments(self) -> None:
        """Today's MCX contract list from the broker (once a day); bundled copy only as a fallback."""
        today = time.strftime("%Y-%m-%d")
        if self._instruments_date == today and self._instruments_df is not None:
            return
        df = None
        try:
            headers = self.auth_client.get_auth_headers()
            resp = requests.get(f"{self.BASE_URL}{self.INSTRUMENTS_ENDPOINT}", headers=headers, timeout=45)
            if resp.status_code == 200 and len(resp.content) > 1000:
                import io
                df = pd.read_csv(io.BytesIO(resp.content), low_memory=False)
                logger.info(f"Downloaded today's MCX contract list ({len(df)} rows).")
            else:
                logger.warning(f"MCX contract list download HTTP {resp.status_code}; using bundled copy.")
        except Exception as e:
            logger.warning(f"MCX contract list download failed ({type(e).__name__}); using bundled copy.")
        if df is None:
            dump_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "mcx_instruments_sample.txt")
            if os.path.exists(dump_path):
                try:
                    df = pd.read_csv(dump_path, low_memory=False)
                except Exception as e:
                    logger.warning(f"Could not load bundled MCX list: {e}")
        if df is not None and not df.empty:
            self._instruments_df = df
            self._instruments_date = today
            self._resolve_active_front_month_contracts()

    def _resolve_active_front_month_contracts(self) -> None:
        """Automatically rolls over ACTIVE_MCX_CONTRACTS to the nearest non-expired Fut contract."""
        if self._instruments_df is None or self._instruments_df.empty:
            return
        try:
            df = self._instruments_df
            futs = df[df["TRADING_SYMBOL"].astype(str).str.endswith(" Fut", na=False)].copy()
            futs["exp_dt"] = pd.to_datetime(futs["EXPIRY_DATE"], errors="coerce")
            today_str = time.strftime("%Y-%m-%d")
            # Roll ROLL_DAYS_BEFORE_EXPIRY days early: the expiring contract gets thin and erratic
            roll_cutoff = pd.Timestamp(today_str) + pd.Timedelta(days=ROLL_DAYS_BEFORE_EXPIRY)
            futs = futs[futs["exp_dt"] >= roll_cutoff].sort_values("exp_dt")
            for sym in list(ACTIVE_MCX_CONTRACTS.keys()):
                matches = futs[futs["TRADING_SYMBOL"].astype(str).str.startswith(f"{sym} ", na=False)]
                if not matches.empty:
                    row = matches.iloc[0]
                    sec_id = str(int(row["SECURITY_ID"])) if str(row["SECURITY_ID"]).isdigit() else str(row["SECURITY_ID"])
                    ACTIVE_MCX_CONTRACTS[sym]["security_id"] = sec_id
                    ACTIVE_MCX_CONTRACTS[sym]["scrip_code"] = f"MCX_{sec_id}"
                    ACTIVE_MCX_CONTRACTS[sym]["trading_symbol"] = str(row["TRADING_SYMBOL"])
        except Exception as e:
            logger.warning(f"Could not auto-resolve front-month MCX contracts: {e}")

    def _get_valid_headers(self) -> Dict[str, str]:
        """Gets valid authorization headers, refreshing token with TOTP if needed."""
        try:
            return self.auth_client.get_auth_headers()
        except Exception:
            logger.info("Generating fresh INDstocks token via TOTP...")
            self.auth_client.generate_fresh_token()
            return self.auth_client.get_auth_headers()

    def fetch_live_quotes(self, force: bool = False) -> Dict[str, Any]:
        """
        Fetches real-time quotes directly from INDstocks API for all active MCX contracts.
        """
        now = time.time()
        if not force and self._quote_cache and (now - self._cache_time) < self.cache_ttl:
            return self._quote_cache

        if not force and now < self._broker_cooldown_until:
            return self._quote_cache

        try:
            headers = self._get_valid_headers()
        except Exception as e:
            logger.warning(f"Failed to get INDstocks headers ({e}). Cooling down broker quotes for 120s.")
            self._broker_cooldown_until = now + 120
            return self._quote_cache

        formatted = {}
        refreshed_once = False

        for symbol, meta in ACTIVE_MCX_CONTRACTS.items():
            scrip = meta["scrip_code"]
            url = f"{self.BASE_URL}{self.QUOTES_ENDPOINT}?scrip-codes={scrip}"
            
            try:
                resp = requests.get(url, headers=headers, timeout=2.0)
                if resp.status_code in (401, 403) and not refreshed_once:
                    refreshed_once = True
                    logger.warning(f"INDstocks quote HTTP {resp.status_code}. Refreshing token once and retrying...")
                    try:
                        self.auth_client.force_refresh_token()
                        headers = self.auth_client.get_auth_headers()
                        resp = requests.get(url, headers=headers, timeout=2.0)
                    except Exception as ref_err:
                        logger.warning(f"Token refresh failed ({ref_err}). Setting 120s cooldown and falling back.")
                        self._broker_cooldown_until = time.time() + 120
                        break

                if resp.status_code in (401, 403, 429):
                    logger.warning(f"INDstocks quote HTTP {resp.status_code}. Setting 120s cooldown and falling back.")
                    self._broker_cooldown_until = time.time() + 120
                    break

                if resp.status_code == 200:
                    payload = resp.json()
                    q = payload.get("data", {}).get(scrip, {})
                    
                    ltp = float(q.get("live_price", 0.0))
                    high = float(q.get("day_high", ltp))
                    low = float(q.get("day_low", ltp))
                    open_p = float(q.get("day_open", ltp))
                    prev_c = float(q.get("prev_close", ltp))
                    chg_pct = float(q.get("day_change_percentage", 0.0))
                    oi = int(q.get("open_interest", 0))
                    vol = int(q.get("volume", 0))
                    
                    formatted[symbol] = {
                        "symbol": symbol,
                        "display_name": meta["display_name"],
                        "trading_symbol": meta["trading_symbol"],
                        "security_id": meta["security_id"],
                        "scrip_code": scrip,
                        "ltp": ltp,
                        "high": high,
                        "low": low,
                        "open": open_p,
                        "prev_close": prev_c,
                        "change_pct": chg_pct,
                        "open_interest": oi,
                        "volume": vol,
                        "lot_size": meta["lot_size"],
                        "rupee_multiplier": meta["rupee_multiplier"],
                        "source": "INDstocks MCX API"
                    }
                else:
                    logger.warning(f"INDstocks quote error for {scrip}: HTTP {resp.status_code}")
            except Exception as e:
                logger.error(f"Error fetching quote for {scrip}: {e}")

        if formatted:
            self._quote_cache = formatted
            self._cache_time = now
            logger.info(f"Updated live MCX quotes from INDstocks: Crude ₹{formatted.get('CRUDEOILM', {}).get('ltp', 0):,.0f}, NatGas ₹{formatted.get('NATGASMINI', {}).get('ltp', 0):,.1f}, Gold ₹{formatted.get('GOLDPETAL', {}).get('ltp', 0):,.0f}")

        return self._quote_cache

    def find_atm_option_contract(self, symbol: str, option_type: str, atm_strike: int) -> Optional[Dict[str, Any]]:
        """
        Searches the INDstocks MCX instrument master for the exact matching ATM Option contract.
        Returns trading symbol and security ID.
        """
        if self._instruments_df is None or self._instruments_df.empty:
            return None

        # Clean symbol matching (e.g. CRUDEOILM or NATGASMINI)
        df = self._instruments_df
        sub = df[(df['SYMBOL_NAME'] == symbol) & (df['INSTRUMENT_NAME'] == 'OPTFUT') & (df['OPTION_TYPE'] == option_type)].copy()
        if sub.empty:
            # Fallback to base commodity (e.g. NATURALGAS if NATGASMINI options share root)
            base_sym = "NATURALGAS" if "NATGAS" in symbol else ("CRUDEOIL" if "CRUDE" in symbol else symbol)
            sub = df[(df['SYMBOL_NAME'] == base_sym) & (df['INSTRUMENT_NAME'] == 'OPTFUT') & (df['OPTION_TYPE'] == option_type)].copy()
            
        if sub.empty:
            return None

        # Only contracts that have not expired; nearest expiry first, then the closest strike
        sub.loc[:, 'exp_dt'] = pd.to_datetime(sub['EXPIRY_DATE'], errors='coerce')
        sub = sub[sub['exp_dt'] >= pd.Timestamp(time.strftime("%Y-%m-%d")) + pd.Timedelta(days=1)]
        if sub.empty:
            return None
        sub = sub[sub['exp_dt'] == sub['exp_dt'].min()].copy()
        sub.loc[:, 'strike_diff'] = (sub['STRIKE_PRICE'] - atm_strike).abs()
        nearest = sub.sort_values(by=['strike_diff']).iloc[0]
        
        return {
            "security_id": str(nearest['SECURITY_ID']),
            "scrip_code": f"MCX_{nearest['SECURITY_ID']}",
            "trading_symbol": str(nearest['TRADING_SYMBOL']),
            "strike_price": float(nearest['STRIKE_PRICE']),
            "option_type": str(nearest['OPTION_TYPE']),
            "expiry_date": str(nearest['EXPIRY_DATE']),
            "lot_units": int(nearest['LOT_UNITS'])
        }
