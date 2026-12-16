"""Range-free Natural Gas paper test: target 3 points, stop 4 points, all day, never a phone alert."""
import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from src.analytics import natgas_scalp, trend_study

IST = ZoneInfo("Asia/Kolkata")


def bars(last="2026-12-16 10:30", n=260):
    idx = pd.date_range(end=pd.Timestamp(last, tz=IST), periods=n, freq="15min")
    return pd.DataFrame({"Open": 360.0, "High": 361.0, "Low": 359.0, "Close": 360.0, "Volume": 100.0}, index=idx)


def at(hh, mm):
    return datetime.datetime(2026, 12, 16, hh, mm, tzinfo=IST)


@pytest.fixture
def setup_found(monkeypatch):
    def use(direction):
        monkeypatch.setattr(trend_study, "_signals", lambda df, last_only=False: [
            {"dir": direction, "entry": 360.0, "stop": 357.0, "vol_ratio": 0.4, "gap_atr": 0.1}])
    use(1)
    return use


def pick(now=at(10, 46), symbol="NATGASMINI", ltp=360.4, df=None):
    return natgas_scalp.build(symbol, bars() if df is None else df, now, {"ltp": ltp}, "MCX_578250")


def test_long_is_priced_from_the_live_price(setup_found):
    p, key = pick()
    assert (p["direction"], p["entry"], p["target"], p["stop_loss"]) == ("LONG", 360.4, 363.4, 356.4)
    assert key == "3pt 2026-12-16 10:30"


def test_short(setup_found):
    setup_found(-1)
    p, _ = pick()
    assert (p["direction"], p["target"], p["stop_loss"]) == ("SHORT", 357.4, 364.4)


def test_is_marked_as_a_test_under_its_own_symbol_below_the_phone_score(setup_found):
    p, _ = pick()
    assert p["symbol"] == "NATGASMINI 3PT-TEST"
    assert "TEST (scorecard only)" in p["reason"]
    assert p["score"] < 90
    assert (p["market"], p["source"], p["lot_size"], p["scrip_code"]) == ("MCX", "commodity", 250, "MCX_578250")


@pytest.mark.parametrize("symbol", ["CRUDEOILM", "GOLDPETAL"])
def test_natural_gas_only(setup_found, symbol):
    assert pick(symbol=symbol) is None


def test_no_live_price_no_trade(setup_found):
    assert pick(ltp=0) is None


def test_stale_candles_no_trade(setup_found):
    assert pick(now=at(11, 30)) is None


def test_forming_bar_is_not_used(setup_found):
    assert pick(df=bars(last="2026-12-16 10:45")) is not None
    assert natgas_scalp.build("NATGASMINI", bars(last="2026-12-16 10:45", n=230), at(10, 46), {"ltp": 360.4}, "x") is None


def test_market_closed_no_trade(setup_found):
    assert pick(now=at(8, 46), df=bars(last="2026-12-16 08:30")) is None


def test_no_setup_no_trade(monkeypatch):
    monkeypatch.setattr(trend_study, "_signals", lambda df, last_only=False: [])
    assert pick() is None


def test_can_be_switched_off(setup_found, monkeypatch):
    monkeypatch.setenv("NATGAS_3PT_TEST", "0")
    assert pick() is None
