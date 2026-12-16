"""Crude BTST paper test: buy a down day above the 20-day average, sell an up day below it."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from src.analytics import crude_btst as C

IST = ZoneInfo("Asia/Kolkata")


def daily(closes, last_day="2026-12-15"):
    idx = pd.bdate_range(end=last_day, periods=len(closes)).date
    return pd.Series(closes, index=idx, dtype=float)


UP = daily([6000 + 20 * i for i in range(60)])       # last close 7180, average well below
DOWN = daily([8000 - 20 * i for i in range(60)])     # last close 6820, average well above
NOW = datetime(2026, 12, 16, 23, 46, tzinfo=IST)


def pick(closes, ltp, now=NOW):
    return C.build(closes, now, {"ltp": ltp}, "MCX_1")


def test_buys_a_down_day_in_an_uptrend():
    p, key = pick(UP, 7150)
    assert (p["symbol"], p["direction"], p["entry"], p["stop_loss"], p["target"]) == \
           ("CRUDEOILM BTST-TEST", "LONG", 7150, 6935.5, 7865.0)
    assert p["lot_size"] == 10 and key == "btst 2026-12-16"


def test_sells_an_up_day_in_a_downtrend():
    p, _ = pick(DOWN, 6860)
    assert (p["direction"], p["stop_loss"], p["target"]) == ("SHORT", 7065.8, 6174.0)


def test_no_trade_on_an_up_day_in_an_uptrend():
    assert pick(UP, 7220) is None


def test_no_trade_on_a_down_day_in_a_downtrend():
    assert pick(DOWN, 6780) is None


def test_todays_own_daily_bar_is_not_used_as_yesterday():
    with_today = pd.concat([UP, daily([7100], "2026-12-16")])
    p, _ = pick(with_today, 7150)
    assert p["direction"] == "LONG"        # compared with 15 Dec (7180), not with today's running bar (7100)


@pytest.mark.parametrize("when,ok", [
    (datetime(2026, 12, 16, 23, 44), False), (datetime(2026, 12, 16, 23, 45), True), (datetime(2026, 12, 16, 23, 50), True),
    (datetime(2026, 12, 16, 23, 52), False), (datetime(2026, 12, 16, 15, 0), False),
    (datetime(2026, 12, 19, 23, 46), False), (datetime(2026, 12, 25, 23, 46), False),
    (datetime(2027, 6, 2, 23, 15), True), (datetime(2027, 6, 2, 23, 46), False),
])
def test_window(when, ok):
    assert C.in_window(when.replace(tzinfo=IST)) is ok


def test_marked_as_test_and_below_the_phone_score():
    p, _ = pick(UP, 7150)
    assert "TEST (scorecard only)" in p["reason"] and p["score"] < 90


def test_needs_history_and_a_live_price():
    assert pick(UP.iloc[-10:], 7150) is None
    assert pick(UP, 0) is None


def test_switch_off(monkeypatch):
    monkeypatch.setenv("MCX_CRUDE_BTST_TEST", "0")
    assert pick(UP, 7150) is None
