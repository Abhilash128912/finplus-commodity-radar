"""Crude 20/50 EMA cross paper test: buy an up cross, sell a down cross, on closed 30-minute candles only."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

from src.analytics import crude_ema_cross as C

IST = ZoneInfo("Asia/Kolkata")
CONTRACT = {"scrip_code": "MCX_1", "trading_symbol": "CRUDEOILM 19 Jan Fut"}
START = datetime(2026, 12, 1, 9, 0, tzinfo=IST)


def bars(closes):
    """15-minute candles, two per 30-minute close."""
    idx = pd.date_range(START, periods=2 * len(closes), freq="15min")
    c = [x for v in closes for x in (v, v)]
    return pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Volume": 1}, index=idx)


def after(n, minutes=2):
    return START + timedelta(minutes=30 * n + minutes)


UP = [8000 - i for i in range(200)] + [8300]          # long fall, then one candle that lifts the 20 EMA over the 50
DOWN = [7000 + i for i in range(200)] + [6700]


def run(closes, now=None, ltp=7000, df=None):
    return C.run("CRUDEOILM", bars(closes) if df is None else df, now or after(len(closes)), {"ltp": ltp}, CONTRACT)


def test_up_cross_buys_and_down_cross_sells():
    p, _ = run(UP)
    assert (p["symbol"], p["direction"], p["entry"], p["stop_loss"]) == ("CRUDEOILM EMA-TEST", "LONG", 7000, 6860.0)
    assert p["instrument"] == "CRUDEOILM 19 Jan Fut" and p["scrip_code"] == "MCX_1" and p["lot_size"] == 10
    p, _ = run(DOWN)
    assert (p["direction"], p["stop_loss"]) == ("SHORT", 7140.0)


def test_no_trade_without_a_cross_or_after_it_is_old():
    assert run(UP[:-1]) is None                  # still below
    assert run(UP + [8300]) is None              # crossed one candle ago


def test_an_unfinished_candle_never_counts():
    n = len(UP)
    assert run(UP, now=after(n - 1, 20)) is None                    # candle still forming
    assert run(UP, now=after(n, 1)) is None                         # closed, price not final yet
    assert run(UP, df=bars(UP).iloc[:-1]) is None                   # second 15 minutes not delivered yet


def test_same_cross_is_resent_under_a_new_key_every_ten_minutes():
    keys = {run(UP, now=after(len(UP), m))[1] for m in (2, 5, 12, 25)}
    assert len(keys) == 3


def test_needs_history_a_live_price_and_crude():
    assert run(UP[-100:]) is None
    assert run(UP, ltp=0) is None
    assert C.run("GOLDPETAL", bars(UP), after(len(UP)), {"ltp": 7000}, CONTRACT) is None
    assert C.run("CRUDEOILM", pd.DataFrame(), after(1), {"ltp": 7000}, CONTRACT) is None


def test_marked_as_test():
    assert "TEST (scorecard only)" in run(UP)[0]["reason"]


def test_switch_off(monkeypatch):
    monkeypatch.setenv("MCX_CRUDE_EMA_TEST", "0")
    assert run(UP) is None
