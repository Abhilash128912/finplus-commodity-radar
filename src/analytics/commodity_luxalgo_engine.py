"""
FinPlus+ Commodity LuxAlgo Quantitative Engine
15-Minute Range Compression + 20/50 EMA Trend Gate + Volume Expansion.
Specifically calibrated for MCX Mini/Petal contracts (Crude Mini, NatGas Mini, Gold Petal).
"""

import math
import numpy as np
import pandas as pd
from typing import Dict, Any, Tuple

from config.settings import (
    LUXALGO_LOOKBACK,
    LUXALGO_ATR_PERIOD,
    LUXALGO_ATR_MULT,
    EMA_FAST_PERIOD,
    EMA_TREND_PERIOD,
    VOLUME_EXPANSION_THRESHOLD,
    RISK_REWARD_RATIO,
    MAX_STOP_LOSS_PCT,
    COMMODITY_SPECS
)
from src.analytics.session_clock import MCXSessionClock
from src.analytics import luxalgo_range, order_flow
from src.analytics.eia_calendar_shield import EIACalendarShield

def calc_rma(series: pd.Series, length: int) -> pd.Series:
    alpha = 1.0 / length
    return series.ewm(alpha=alpha, adjust=False).mean()

def calc_atr(df: pd.DataFrame, length: int = 200) -> pd.Series:
    high = df['High']
    low = df['Low']
    close = df['Close']
    prev_close = close.shift(1)
    
    tr1 = high - low
    tr2 = (high - prev_close).abs()
    tr3 = (low - prev_close).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    eff_len = min(length, max(14, len(df) // 2))
    return calc_rma(tr, eff_len)

MIN_BAR_FRACTION = 0.2      # judge volume pace only after 3 of the 15 minutes
MAX_CHASE_ATR = 0.5         # skip if live price is already > 0.5 ATR beyond the box edge
# Volume filter: forming-bar volume, scaled to a full bar, must be at least this multiple of the 20-bar average.
# Raised from 1.0 to 1.3 on 15-Dec-2026 (10-week study: calls with volume >= 1.3x hit their first target more often).
# Set COMMODITY_MIN_VOLUME_PACE to change it.
MIN_VOLUME_PACE = float(__import__('os').getenv('COMMODITY_MIN_VOLUME_PACE', '1.3'))

# Choppy-market filter (15-Dec-2026): when the last CHOP_BARS closed 15m bars (about two days) are going nowhere (Choppiness Index at or
# above CHOP_LEVEL, 61.8 as in the Index Breadth app), no call is shown. COMMODITY_CHOP_LEVEL=0 switches it off.
CHOP_BARS = int(__import__("os").getenv("COMMODITY_CHOP_BARS", "100"))  # about two MCX trading days of 15m bars
CHOP_LEVEL = float(__import__('os').getenv('COMMODITY_CHOP_LEVEL', '61.8'))


def choppiness(highs, lows, closes, n: int = None):
    """Choppiness Index over the last n closed bars (100 = fully sideways, low = trending); None if not computable."""
    n = n or CHOP_BARS
    if len(closes) < n + 1:
        return None
    h, l, c = highs[-n:], lows[-n:], closes[-n - 1:]
    tr = sum(max(h[i] - l[i], abs(h[i] - c[i]), abs(l[i] - c[i])) for i in range(n))
    span = float(max(h) - min(l))
    if span <= 0 or tr <= 0:
        return None
    return float(100.0 * math.log10(tr / span) / math.log10(n))


def split_forming_bar(df: pd.DataFrame):
    """Returns (closed_bars, forming_row_or_None, elapsed_fraction_of_forming_bar)."""
    if isinstance(df.index, pd.DatetimeIndex) and len(df):
        last = df.index[-1]
        now = pd.Timestamp.now(tz=last.tz) if last.tz is not None else pd.Timestamp.now()
        if last + pd.Timedelta(minutes=15) > now:
            frac = max(0.0, min(1.0, (now - last).total_seconds() / 900.0))
            return df.iloc[:-1].copy(), df.iloc[-1], frac
    return df.copy(), None, 1.0


def volume_pace(forming_volume: float, elapsed_fraction: float, vol_ma: float) -> float:
    """Forming-bar volume projected to a full 15m bar, as a multiple of the average."""
    if vol_ma <= 0:
        return 0.0
    return (forming_volume / max(elapsed_fraction, MIN_BAR_FRACTION)) / vol_ma


def drop_forming_bar(df: pd.DataFrame) -> pd.DataFrame:
    """Signals use closed 15m bars only. The broker's last row is often the bar still forming."""
    df = df.copy()
    if isinstance(df.index, pd.DatetimeIndex) and len(df):
        last = df.index[-1]
        now = pd.Timestamp.now(tz=last.tz) if last.tz is not None else pd.Timestamp.now()
        if last + pd.Timedelta(minutes=15) > now:
            df = df.iloc[:-1]
    return df


class CommodityLuxAlgoEngine:
    def __init__(
        self,
        lookback: int = LUXALGO_LOOKBACK,
        atr_period: int = LUXALGO_ATR_PERIOD,
        atr_mult: float = LUXALGO_ATR_MULT
    ):
        self.lookback = lookback
        self.atr_period = atr_period
        self.atr_mult = atr_mult

    def analyze_commodity(self, symbol: str, df: pd.DataFrame, live_ltp: float = None) -> Dict[str, Any]:
        """
        Runs comprehensive quantitative analysis on 15m candle dataframe for a commodity.
        """
        spec = COMMODITY_SPECS.get(symbol, {})
        rupee_mult = spec.get("rupee_multiplier_per_point", 1.0)
        lot_unit = spec.get("lot_unit", "1 Lot")
        
        if df.empty or len(df) < 50:
            return self._empty_result(symbol, "Insufficient candle history for analysis")

        df, forming, bar_frac = split_forming_bar(df)
        if len(df) < 50:
            return self._empty_result(symbol, "Insufficient closed candles for analysis")

        # Calculate Technical Indicators
        df['ema20'] = df['Close'].ewm(span=EMA_FAST_PERIOD, adjust=False).mean()
        df['ema50'] = df['Close'].ewm(span=EMA_TREND_PERIOD, adjust=False).mean()
        df['vol_ma'] = df['Volume'].rolling(20).mean()
        df['atr'] = calc_atr(df, self.atr_period) * self.atr_mult
        
        # LuxAlgo Range Detector, same rules as on TradingView (length 20, mult 1.0, ATR 500)
        closes = df['Close'].values
        highs = df['High'].values
        lows = df['Low'].values
        volumes = df['Volume'].values
        vol_mas = df['vol_ma'].values
        ema20s = df['ema20'].values
        ema50s = df['ema50'].values
        rng_box = luxalgo_range.detect(highs, lows, closes, length=self.lookback, mult=self.atr_mult,
                                       atr_len=self.atr_period)
        box_live = bool(rng_box["live"])
        bx_top = rng_box["top"] if rng_box["has_box"] else np.nan
        bx_bottom = rng_box["bottom"] if rng_box["has_box"] else np.nan
        bx_mid = rng_box["mid"] if rng_box["has_box"] else np.nan
        is_compressed = bool(rng_box["coiling"])

        last_close = float(closes[-1])
        last_high = float(highs[-1])
        last_low = float(lows[-1])
        last_vol = float(volumes[-1])
        last_vol_ma = float(vol_mas[-1]) if not np.isnan(vol_mas[-1]) else 1.0
        last_ema20 = float(ema20s[-1])
        last_ema50 = float(ema50s[-1])
        chop = choppiness(highs, lows, closes)
        is_choppy = CHOP_LEVEL > 0 and chop is not None and chop >= CHOP_LEVEL
        raw_atr = float(rng_box["atr"] or (last_close * 0.005))

        # Live trigger: box, EMAs and average volume come from closed bars; the decision uses the
        # live broker price and the forming bar's volume pace, so entry is not delayed to bar close.
        live_price = float(live_ltp) if live_ltp and live_ltp > 0 else (
            float(forming["Close"]) if forming is not None else last_close)
        if forming is not None:
            vol_ratio_live = volume_pace(float(forming["Volume"]), bar_frac, last_vol_ma)
        else:
            vol_ratio_live = (last_vol / last_vol_ma) if last_vol_ma > 0 else 0.0
        last_close = live_price
        
        # No LuxAlgo range yet: nothing to break (no made-up box from recent highs/lows)
        if np.isnan(bx_top):
            bx_top = bx_bottom = bx_mid = last_close
            
        box_width_pct = ((bx_top - bx_bottom) / last_close) * 100.0
        
        # Session and EIA Shield Checks
        session_info = MCXSessionClock.get_session_info()
        eia_info = EIACalendarShield.get_shield_status(symbol)
        
        # Confluence Scoring (0 - 100)
        # 1. Compression (35 pts): tight consolidation < 2.5% band
        compression_pts = 35 if (box_width_pct <= 2.5) else (20 if box_width_pct <= 3.5 else 5)
        
        # 2. EMA Trend Gate (30 pts):
        bull_trend = (last_close > last_ema20 and last_close > last_ema50)
        bear_trend = (last_close < last_ema20 and last_close < last_ema50)
        trend_pts = 30 if (bull_trend or bear_trend) else 10
        
        # 3. Volume Expansion (20 pts):
        vol_ratio = vol_ratio_live
        volume_pts = 20 if (vol_ratio >= VOLUME_EXPANSION_THRESHOLD) else (10 if vol_ratio >= 1.0 else 0)
        
        # 4. US Session Alignment (15 pts):
        is_us_prime = (session_info["phase"] == "US_SESSION_PRIME")
        session_pts = 15 if is_us_prime else (5 if session_info["is_open"] else 0)
        
        total_score = compression_pts + trend_pts + volume_pts + session_pts
        
        # Directives
        directive = "HOLD CASH / STANDBY"
        reason = "Consolidating inside compression box"
        entry_price = None
        stop_loss = None
        target_1 = None
        target_2 = None
        risk_per_lot = 0.0
        gain_per_lot = 0.0
        
        # EIA News Shield Veto
        # Pre-Ignition Launchpad Squeeze Gate for Commodities (Crude, NatGas, Gold)
        dist_to_top_pct = round(((bx_top - last_close) / max(1.0, bx_top)) * 100.0, 2)
        dist_to_bot_pct = round(((last_close - bx_bottom) / max(1.0, bx_bottom)) * 100.0, 2)
        is_pre_ignition_long = box_live and (0.0 <= dist_to_top_pct <= 0.5) and bull_trend and session_info["is_open"]
        is_pre_ignition_short = box_live and (0.0 <= dist_to_bot_pct <= 0.5) and bear_trend and session_info["is_open"]

        if eia_info["shield_active"]:
            directive = "PAUSED (EIA NEWS SHIELD)"
            reason = eia_info["message"]
        elif not session_info["is_open"]:
            directive = "STANDBY (MARKET CLOSED)"
            reason = session_info["guidance"]
        elif is_choppy:
            directive = "STANDBY (CHOPPY MARKET)"
            reason = f"Choppy market: the last {CHOP_BARS} 15m candles are going nowhere (choppiness {chop:.0f}, limit {CHOP_LEVEL:.0f}). No calls until a trend forms."
        elif is_pre_ignition_long:
            directive = "WATCH (NEAR BOX TOP)"
            reason = f"Price ({last_close:,.1f}) is {dist_to_top_pct}% below the box top ({bx_top:,.1f}). Watch only - no trade until it breaks."
        elif is_pre_ignition_short:
            directive = "WATCH (NEAR BOX BOTTOM)"
            reason = f"Price ({last_close:,.1f}) is {dist_to_bot_pct}% above the box bottom ({bx_bottom:,.1f}). Watch only - no trade until it breaks."
        else:
            # Check Breakout Triggers
            chase_long = (last_close - bx_top) > MAX_CHASE_ATR * raw_atr
            chase_short = (bx_bottom - last_close) > MAX_CHASE_ATR * raw_atr
            brk_up = box_live and last_close > bx_top
            brk_dn = box_live and last_close < bx_bottom
            flow = None
            if (brk_up and bull_trend and not chase_long) or (brk_dn and bear_trend and not chase_short):
                frow = None
                if forming is not None:
                    frow = forming.copy()
                    frow["High"] = max(float(forming["High"]), last_close)
                    frow["Low"] = min(float(forming["Low"]), last_close)
                flow = order_flow.analyze(df, frow, last_close, 1 if brk_up else -1)
            if flow is not None and not flow["ok"]:
                reason = f"{'Breakout' if brk_up else 'Breakdown'} skipped - order flow against it: " + "; ".join(flow["reasons"])
            elif brk_up and bull_trend and vol_ratio >= MIN_VOLUME_PACE and not chase_long:
                directive = "BUY LONG (BREAKOUT)"
                reason = f"Live breakout above {bx_top:,.2f} with 20 & 50 EMA trend and volume pace {vol_ratio:.1f}x"
                entry_price = round(last_close, 2)
                
                # SL at box midline or bottom
                risk_pts = last_close - bx_mid
                max_risk_pts = last_close * MAX_STOP_LOSS_PCT
                if risk_pts <= 0 or risk_pts > max_risk_pts:
                    risk_pts = last_close * 0.008 # 0.8% default
                    
                stop_loss = round(entry_price - risk_pts, 2)
                target_1 = round(entry_price + (risk_pts * RISK_REWARD_RATIO), 2)
                target_2 = round(entry_price + (risk_pts * 2.0), 2)
                risk_per_lot = round(risk_pts * rupee_mult, 2)
                gain_per_lot = round((target_1 - entry_price) * rupee_mult, 2)
                
            elif brk_dn and bear_trend and vol_ratio >= MIN_VOLUME_PACE and not chase_short:
                directive = "SELL SHORT (BREAKDOWN)"
                reason = f"Live breakdown below {bx_bottom:,.2f} with 20 & 50 EMA trend and volume pace {vol_ratio:.1f}x"
                entry_price = round(last_close, 2)
                
                risk_pts = bx_mid - last_close
                max_risk_pts = last_close * MAX_STOP_LOSS_PCT
                if risk_pts <= 0 or risk_pts > max_risk_pts:
                    risk_pts = last_close * 0.008
                    
                stop_loss = round(entry_price + risk_pts, 2)
                target_1 = round(entry_price - (risk_pts * RISK_REWARD_RATIO), 2)
                target_2 = round(entry_price - (risk_pts * 2.0), 2)
                risk_per_lot = round(risk_pts * rupee_mult, 2)
                gain_per_lot = round((entry_price - target_1) * rupee_mult, 2)
            else:
                if not box_live and (last_close > bx_top or last_close < bx_bottom):
                    reason = "No live range box (the last range ended more than 5 candles ago). Waiting for a new range."
                elif (last_close > bx_top and chase_long) or (last_close < bx_bottom and chase_short):
                    reason = f"Move already extended beyond the box (> {MAX_CHASE_ATR} ATR): skipped, no chasing"
                elif last_close > bx_top and not bull_trend:
                    reason = f"Breakout above {bx_top:,.2f} VETOED: Price below 50 EMA (Counter-Trend Trap)"
                elif last_close < bx_bottom and not bear_trend:
                    reason = f"Breakdown below {bx_bottom:,.2f} VETOED: Price above 50 EMA (Counter-Trend Trap)"
                elif vol_ratio < MIN_VOLUME_PACE and (last_close > bx_top or last_close < bx_bottom):
                    reason = f"Breakout lacks volume conviction (Vol: {vol_ratio:.2f}x avg)"
                elif not rng_box["has_box"]:
                    reason = "No 15m range on the chart. Waiting for a range to form."
                elif not box_live:
                    reason = "No live range box (the last range ended more than 5 candles ago). Waiting for a new range."
                else:
                    reason = f"Inside the live range ({bx_bottom:,.2f} - {bx_top:,.2f}). Waiting for a breakout."
                    
        return {
            "symbol": symbol,
            "display_name": spec.get("display_name", symbol),
            "lot_unit": lot_unit,
            "rupee_multiplier": rupee_mult,
            "typical_margin_inr": spec.get("typical_margin_inr", 0),
            "ltp": last_close,
            "ema20": round(last_ema20, 2),
            "ema50": round(last_ema50, 2),
            # No box on the chart: send nothing, not the price twice (it showed as "8,166 - 8,166")
            "box_top": round(bx_top, 2) if rng_box["has_box"] else None,
            "box_bottom": round(bx_bottom, 2) if rng_box["has_box"] else None,
            "box_mid": round(bx_mid, 2),
            "box_width_pct": round(box_width_pct, 2),
            "range_box": {"live": box_live, "has_box": rng_box["has_box"], "age_bars": rng_box["age_bars"],
                          "atr_len_used": rng_box["atr_len_used"]},
            "vol_ratio": round(vol_ratio, 2),
            "choppiness": round(chop, 1) if chop is not None else None,
            "confluence_score": total_score,
            "score_breakdown": {
                "compression_pts": compression_pts,
                "trend_pts": trend_pts,
                "volume_pts": volume_pts,
                "session_pts": session_pts
            },
            "directive": directive,
            "reason": reason,
            "entry_price": entry_price,
            "stop_loss": stop_loss,
            "target_1": target_1,
            "target_2": target_2,
            "risk_per_lot_inr": risk_per_lot,
            "gain_per_lot_inr": gain_per_lot,
            "session_info": session_info,
            "eia_info": eia_info
        }

    def _empty_result(self, symbol: str, msg: str) -> Dict[str, Any]:
        spec = COMMODITY_SPECS.get(symbol, {})
        return {
            "symbol": symbol,
            "display_name": spec.get("display_name", symbol),
            "lot_unit": spec.get("lot_unit", "1 Lot"),
            "rupee_multiplier": spec.get("rupee_multiplier_per_point", 1.0),
            "typical_margin_inr": spec.get("typical_margin_inr", 0),
            "ltp": 0.0,
            "ema20": 0.0,
            "ema50": 0.0,
            "box_top": 0.0,
            "box_bottom": 0.0,
            "box_mid": 0.0,
            "box_width_pct": 0.0,
            "vol_ratio": 0.0,
            "confluence_score": 0,
            "score_breakdown": {"compression_pts": 0, "trend_pts": 0, "volume_pts": 0, "session_pts": 0},
            "directive": "HOLD CASH / STANDBY",
            "reason": msg,
            "entry_price": None,
            "stop_loss": None,
            "target_1": None,
            "target_2": None,
            "risk_per_lot_inr": 0.0,
            "gain_per_lot_inr": 0.0,
            "session_info": MCXSessionClock.get_session_info(),
            "eia_info": EIACalendarShield.get_shield_status(symbol)
        }

