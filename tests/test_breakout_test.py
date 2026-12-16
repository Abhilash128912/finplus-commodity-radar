"""Paper tests: 30-minute breakout with the 15m trend. Natural Gas 12-14 & 17-19 IST, Gold Petal 14-17 IST."""
import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from src.analytics import breakout_test as B

IST = ZoneInfo("Asia/Kolkata")


def ts(hh, mm):
    return pd.Timestamp(2026, 12, 16, hh, mm, tz=IST)


def trend(up=True, last=None):
    closes = [300.0 + (i if up else -i) * 0.1 for i in range(120)]
    idx = pd.date_range(end=last if last is not None else ts(12, 30), periods=120, freq="15min")
    return pd.DataFrame({"Open": closes, "High": closes, "Low": closes, "Close": closes, "Volume": 100.0}, index=idx)


def five(close, start=(12, 10)):
    idx = pd.date_range(ts(*start), periods=7, freq="5min")
    d = pd.DataFrame({"Open": 360.0, "High": 361.0, "Low": 359.0, "Close": 360.0, "Volume": 10.0}, index=idx)
    d.iloc[-1, d.columns.get_loc("Close")] = close
    return d


NOW = ts(12, 45).to_pydatetime() + datetime.timedelta(seconds=40)   # trigger bar 12:40-12:45 just closed


def pick(close=361.5, up=True, symbol="NATGASMINI", ltp=361.6, now=NOW, bars=None):
    return B.build(symbol, trend(up), five(close) if bars is None else bars, now, {"ltp": ltp}, "MCX_1")


def test_natgas_long():
    p, key = pick()
    assert (p["symbol"], p["direction"], p["entry"], p["target"], p["stop_loss"]) == \
           ("NATGASMINI BREAKOUT-TEST", "LONG", 361.6, 366.6, 357.6)
    assert p["lot_size"] == 250 and key == "breakout 2026-12-16 12:40"


def test_natgas_short():
    p, _ = pick(close=358.5, up=False, ltp=358.4)
    assert (p["direction"], p["target"], p["stop_loss"]) == ("SHORT", 353.4, 362.4)


def test_no_trade_against_the_trend():
    assert pick(close=361.5, up=False) is None
    assert pick(close=358.5, up=True) is None


def test_no_trade_inside_the_last_30_minutes_range():
    assert pick(close=360.8) is None


def test_gold_levels():
    bars = five(12700.0, start=(14, 10))
    bars[["Open", "High", "Low"]] = [12600.0, 12650.0, 12550.0]
    p, _ = B.build("GOLDPETAL", trend(), bars, ts(14, 45).to_pydatetime(), {"ltp": 12705.0}, "MCX_2")
    assert (p["symbol"], p["target"], p["stop_loss"], p["lot_size"]) == ("GOLDPETAL BREAKOUT-TEST", 12871.0, 12610.0, 1)


@pytest.mark.parametrize("symbol,h,m,ok", [
    ("NATGASMINI", 11, 55, False), ("NATGASMINI", 12, 0, True), ("NATGASMINI", 13, 55, True), ("NATGASMINI", 14, 0, False),
    ("NATGASMINI", 16, 55, False), ("NATGASMINI", 17, 0, True), ("NATGASMINI", 18, 55, True), ("NATGASMINI", 19, 0, False),
    ("GOLDPETAL", 13, 55, False), ("GOLDPETAL", 14, 0, True), ("GOLDPETAL", 16, 55, True), ("GOLDPETAL", 17, 0, False),
    ("CRUDEOILM", 12, 30, False), ("CRUDEOILM", 15, 0, False),
])
def test_hours(symbol, h, m, ok):
    assert B.in_window(symbol, ts(h, m).to_pydatetime()) is ok


def test_marked_as_test_and_below_the_phone_score():
    p, _ = pick()
    assert "TEST (scorecard only)" in p["reason"] and p["score"] < 90


def test_no_live_price():
    assert pick(ltp=0) is None


def test_old_signal_is_not_taken():
    assert pick(now=ts(12, 50).to_pydatetime()) is None


def test_forming_bar_is_ignored():
    b = five(360.5)
    extra = pd.DataFrame({"Open": 360.0, "High": 370.0, "Low": 360.0, "Close": 369.0, "Volume": 10.0}, index=[ts(12, 45)])
    assert pick(bars=pd.concat([b, extra])) is None


def test_needs_30_minutes_of_today():
    assert pick(bars=five(361.5).iloc[1:]) is None


def test_weekend():
    b = five(361.5); b.index = b.index + pd.Timedelta(days=3)
    assert B.build("NATGASMINI", trend(), b, NOW + datetime.timedelta(days=3), {"ltp": 361.6}, "x") is None


def test_switch_off(monkeypatch):
    monkeypatch.setenv("MCX_BREAKOUT_TESTS", "0")
    assert pick() is None


def test_crude_levels():
    bars = five(7230.0, start=(19, 10))
    bars[["Open", "High", "Low"]] = [7190.0, 7200.0, 7180.0]
    p, _ = B.build("CRUDEOILM", trend(last=ts(19, 30)), bars, ts(19, 45).to_pydatetime(), {"ltp": 7232.0}, "MCX_3")
    assert (p["symbol"], p["target"], p["stop_loss"], p["lot_size"]) == ("CRUDEOILM BREAKOUT-TEST", 7332.0, 7182.0, 10)


@pytest.mark.parametrize("h,m,ok", [(18, 55, False), (19, 0, True), (20, 55, True), (21, 0, False)])
def test_crude_hours(h, m, ok):
    assert B.in_window("CRUDEOILM", ts(h, m).to_pydatetime()) is ok
