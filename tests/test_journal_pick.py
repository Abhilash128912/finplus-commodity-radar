import pandas as pd

from src.analytics.commodity_luxalgo_engine import drop_forming_bar
from src.notifications import journal_sender
from src.scheduler.commodity_scheduler import build_journal_pick

BASE = {"entry_price": 6000.0, "stop_loss": 5950.0, "target_1": 6100.0, "confluence_score": 85,
        "broker_trading_symbol": "CRUDEOILM25DECFUT", "reason": "box breakout"}


def test_confirmed_breakout_becomes_long_pick():
    pick = build_journal_pick("CRUDEOIL", dict(BASE, directive="BUY LONG (BREAKOUT)"), {"scrip_code": "MCX_576265"})
    assert pick["direction"] == "LONG" and pick["market"] == "MCX" and pick["source"] == "commodity"
    assert pick["scrip_code"] == "MCX_576265" and pick["target"] == 6100.0 and pick["score"] == 85


def test_confirmed_breakdown_becomes_short_pick():
    pick = build_journal_pick("GOLD", dict(BASE, directive="SELL SHORT (BREAKDOWN)", stop_loss=6050.0), {})
    assert pick["direction"] == "SHORT"


def test_pre_ignition_and_standby_are_not_sent():
    for d in ("⚡ PRE-IGNITION LAUNCHPAD (BUY CALL / LONG)", "⚡ PRE-IGNITION LAUNCHPAD (BUY PUT / SHORT)",
              "HOLD CASH / STANDBY", "STANDBY (MARKET CLOSED)", "PAUSED (EIA NEWS SHIELD)"):
        assert build_journal_pick("CRUDEOIL", dict(BASE, directive=d), {}) is None


def test_missing_stop_is_not_sent():
    assert build_journal_pick("CRUDEOIL", dict(BASE, directive="BUY LONG (BREAKOUT)", stop_loss=0), {}) is None


def test_same_pick_sent_once(monkeypatch):
    calls = []
    monkeypatch.setattr(journal_sender, "_post", lambda p: calls.append(p))
    journal_sender._sent.clear()
    p = {"source": "commodity", "symbol": "CRUDEOIL", "direction": "LONG"}
    assert journal_sender.send_pick(p, "2026-12-01 18:15") is True
    assert journal_sender.send_pick(p, "2026-12-01 18:15") is False
    assert journal_sender.send_pick(p, "2026-12-01 18:30") is True


def test_forming_bar_dropped_closed_bar_kept():
    now = pd.Timestamp.now(tz="Asia/Kolkata").floor("15min")
    idx = pd.date_range(end=now, periods=3, freq="15min")
    df = pd.DataFrame({"Close": [1, 2, 3]}, index=idx)
    assert len(drop_forming_bar(df)) == 2  # bar starting "now" is still forming
    old = pd.DataFrame({"Close": [1, 2]}, index=idx[:2])
    assert len(drop_forming_bar(old)) == 2
