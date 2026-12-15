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
    monkeypatch.setenv("RENDER", "true")  # only the cloud copy sends picks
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


def test_hold_confirm_needs_second_scan():
    from src.scheduler.commodity_scheduler import HoldConfirm
    h = HoldConfirm()
    assert h.confirm("CRUDEOIL", "LONG", now=1000) is False      # first sighting
    assert h.confirm("CRUDEOIL", "LONG", now=1020) is False      # too soon
    assert h.confirm("CRUDEOIL", "LONG", now=1060) is True       # held ~1 min
    h.reset("CRUDEOIL")
    assert h.confirm("CRUDEOIL", "LONG", now=1100) is False      # breakout vanished in between
    assert h.confirm("CRUDEOIL", "SHORT", now=1160) is False     # flip restarts


def test_volume_pace_projects_partial_bar():
    from src.analytics.commodity_luxalgo_engine import volume_pace
    assert round(volume_pace(500, 1 / 3, 1000), 2) == 1.5        # 5 min in, half avg volume
    assert round(volume_pace(100, 0.05, 1000), 2) == 0.5         # first minute: floored at 3 min


def _frame(n=120, last_close=None, forming_vol=0.0, forming=True):
    import numpy as np
    now = pd.Timestamp.now(tz="Asia/Kolkata")
    start = now.floor("15min") - pd.Timedelta(minutes=15 * (n - 1))
    if not forming:
        start -= pd.Timedelta(minutes=15)
    idx = pd.date_range(start=start, periods=n, freq="15min")
    base = 6000 + np.sin(np.arange(n) / 3.0) * 2 + np.arange(n) * 0.05   # tight, slight uptrend
    df = pd.DataFrame({"Open": base, "High": base + 1, "Low": base - 1, "Close": base,
                       "Volume": np.full(n, 1000.0)}, index=idx)
    if last_close is not None:
        df.iloc[-1, df.columns.get_loc("Close")] = last_close
        df.iloc[-1, df.columns.get_loc("High")] = last_close
        df.iloc[-1, df.columns.get_loc("Volume")] = forming_vol
    return df


def test_live_breakout_vs_chase(monkeypatch):
    from src.analytics import commodity_luxalgo_engine as eng
    monkeypatch.setattr(eng.MCXSessionClock, "get_session_info",
                        staticmethod(lambda: {"is_open": True, "phase": "US_SESSION_PRIME", "guidance": ""}))
    monkeypatch.setattr(eng.EIACalendarShield, "get_shield_status",
                        staticmethod(lambda s: {"shield_active": False, "message": ""}))
    monkeypatch.setattr(eng, "CHOP_LEVEL", 0)  # this test is about breakout and chase; the choppy-market filter has its own test
    e = eng.CommodityLuxAlgoEngine()
    probe = e.analyze_commodity("CRUDEOIL", _frame(), live_ltp=None)
    top, atr = probe["box_top"], 0
    raw = eng.calc_atr(eng.split_forming_bar(_frame())[0], e.atr_period).iloc[-1]
    just_above = top + 0.2 * raw
    far_above = top + 3 * raw
    r1 = e.analyze_commodity("CRUDEOIL", _frame(last_close=just_above, forming_vol=5000), live_ltp=just_above)
    assert r1["directive"] == "BUY LONG (BREAKOUT)" and r1["entry_price"] == round(just_above, 2)
    r2 = e.analyze_commodity("CRUDEOIL", _frame(last_close=far_above, forming_vol=5000), live_ltp=far_above)
    assert r2["directive"] != "BUY LONG (BREAKOUT)" and "chasing" in r2["reason"]
    r3 = e.analyze_commodity("CRUDEOIL", _frame(last_close=just_above, forming_vol=1), live_ltp=just_above)
    assert r3["directive"] != "BUY LONG (BREAKOUT)"


def test_choppy_market_shows_no_call(monkeypatch):
    from src.analytics import commodity_luxalgo_engine as eng
    monkeypatch.setattr(eng.MCXSessionClock, "get_session_info",
                        staticmethod(lambda: {"is_open": True, "phase": "US_SESSION_PRIME", "guidance": ""}))
    monkeypatch.setattr(eng.EIACalendarShield, "get_shield_status",
                        staticmethod(lambda s: {"shield_active": False, "message": ""}))
    e = eng.CommodityLuxAlgoEngine()
    top = e.analyze_commodity("CRUDEOIL", _frame(), live_ltp=None)["box_top"]
    r = e.analyze_commodity("CRUDEOIL", _frame(last_close=top + 1, forming_vol=5000), live_ltp=top + 1)
    assert r["directive"] == "STANDBY (CHOPPY MARKET)" and r["entry_price"] is None and "Choppy" in r["reason"]
