"""Commodity breakouts wait for a confirming 15-minute candle (17 Dec 2026)."""
import pandas as pd
import pytest

from src.analytics.candle_confirm import CandleConfirm, stop_and_target

DAY = "2026-12-17"
BOX = {"box_top": 12600.0, "box_bottom": 12500.0, "box_mid": 12550.0}


def t(hm, sec=0):
    return pd.Timestamp(f"{DAY} {hm}:{sec:02d}", tz="Asia/Kolkata")


def candles(rows):
    """rows: [(start 'HH:MM', open, high, low, close)]"""
    idx = [t(r[0]) for r in rows]
    return pd.DataFrame({"Open": [r[1] for r in rows], "High": [r[2] for r in rows], "Low": [r[3] for r in rows],
                         "Close": [r[4] for r in rows], "Volume": [1000.0] * len(rows)}, index=idx)


def pick(direction, entry):
    return {"source": "commodity", "market": "MCX", "symbol": "GOLDPETAL", "direction": direction,
            "entry": entry, "stop_loss": 0, "target": None, "scrip_code": "MCX_1", "reason": "Live breakout"}


@pytest.fixture(autouse=True)
def close_level(monkeypatch):
    monkeypatch.delenv("COMMODITY_CONFIRM_LEVEL", raising=False)


def run_long(confirm_row, level=None, monkeypatch=None):
    c = CandleConfirm()
    # 19:30 candle forming, live breakout above 12600 at 19:39
    df = candles([("19:15", 12580, 12595, 12570, 12590), ("19:30", 12590, 12612, 12588, 12610)])
    out, note = c.update("GOLDPETAL", pick("LONG", 12610), BOX, df, t("19:39"))
    assert out is None and note.startswith("WAITING FOR CONFIRMATION")
    # 19:45: breakout candle closed at 12620, 19:45 candle forming
    df = candles([("19:15", 12580, 12595, 12570, 12590), ("19:30", 12590, 12625, 12588, 12620),
                  ("19:45", 12621, 12623, 12619, 12622)])
    out, note = c.update("GOLDPETAL", None, BOX, df, t("19:46"))
    assert out is None and "waiting for the 19:45 candle" in note
    # 20:00: confirmation candle closed
    df = candles([("19:15", 12580, 12595, 12570, 12590), ("19:30", 12590, 12625, 12588, 12620),
                  confirm_row, ("20:00", 12640, 12641, 12639, 12640)])
    return c.update("GOLDPETAL", None, BOX, df, t("20:00", 40))


def test_confirmed_long_enters_at_confirmation_close():
    out, note = run_long(("19:45", 12626, 12650, 12624, 12645))
    assert note.startswith("CONFIRMED LONG")
    assert out["entry"] == 12645 and out["direction"] == "LONG"
    assert out["stop_loss"] < 12645 < out["target"]
    assert out["_bar_key"] == f"confirm {DAY} 19:45"


def test_long_cancelled_when_confirmation_candle_is_red():
    out, note = run_long(("19:45", 12630, 12640, 12610, 12621))
    assert out is None and note.startswith("CANCELLED") and "not green" in note


def test_long_cancelled_when_confirmation_opens_below_breakout_high():
    # opens at 12622: above the breakout close (12620) but below its high (12625)
    out, note = run_long(("19:45", 12622, 12650, 12620, 12645))
    assert out is None and "opened at 12622.0, below the breakout candle's high 12625.0" in note


def test_close_level_option(monkeypatch):
    monkeypatch.setenv("COMMODITY_CONFIRM_LEVEL", "close")
    out, note = run_long(("19:45", 12622, 12650, 12620, 12645))     # at/above the close is enough
    assert note.startswith("CONFIRMED LONG") and out["entry"] == 12645
    out, note = run_long(("19:45", 12615, 12650, 12612, 12645))
    assert out is None and "below the breakout candle's close 12620.0" in note


def test_confirmed_short():
    c = CandleConfirm()
    df = candles([("14:00", 12520, 12525, 12505, 12510), ("14:15", 12510, 12512, 12490, 12495)])
    assert c.update("GOLDPETAL", pick("SHORT", 12495), BOX, df, t("14:17"))[0] is None
    df = candles([("14:00", 12520, 12525, 12505, 12510), ("14:15", 12510, 12512, 12470, 12480),
                  ("14:30", 12468, 12470, 12450, 12455)])
    out, note = c.update("GOLDPETAL", None, BOX, df, t("14:47", 30))   # 14:30 closed 2+ min ago, no later candle
    assert note.startswith("CONFIRMED SHORT") and out["entry"] == 12455
    assert out["target"] < 12455 < out["stop_loss"]


def test_short_cancelled_when_confirmation_opens_above_breakout_low():
    c = CandleConfirm()
    df = candles([("14:15", 12510, 12512, 12490, 12495)])
    c.update("GOLDPETAL", pick("SHORT", 12495), BOX, df, t("14:17"))
    df = candles([("14:15", 12510, 12512, 12470, 12480), ("14:30", 12485, 12488, 12450, 12455),
                  ("14:45", 12455, 12456, 12454, 12455)])
    out, note = c.update("GOLDPETAL", None, BOX, df, t("14:46"))
    assert out is None and "above the breakout candle's low 12470.0" in note


def test_breakout_candle_closing_back_inside_box_cancels():
    c = CandleConfirm()
    df = candles([("19:30", 12590, 12612, 12588, 12610)])
    c.update("GOLDPETAL", pick("LONG", 12610), BOX, df, t("19:39"))
    df = candles([("19:30", 12590, 12612, 12588, 12595), ("19:45", 12595, 12597, 12594, 12596)])
    out, note = c.update("GOLDPETAL", None, BOX, df, t("19:45", 20))
    assert out is None and "back inside the box" in note


def test_pick_arriving_mid_candle_waits_for_the_close():
    c = CandleConfirm()
    df = candles([("19:30", 12590, 12612, 12588, 12610)])
    assert c.update("GOLDPETAL", pick("LONG", 12610), BOX, df, t("19:39"))[0] is None
    # later scans in the same candle, breakout still live: nothing sent, still one wait
    for m in ("19:40", "19:42", "19:44"):
        out, _ = c.update("GOLDPETAL", pick("LONG", 12615), BOX, df, t(m))
        assert out is None
    assert c.pending["GOLDPETAL"]["bar"] == t("19:30")
    # 19:45:20: the old (cached) download still shows the 19:30 candle as last row: not treated as closed yet
    out, note = c.update("GOLDPETAL", None, BOX, df, t("19:45", 20))
    assert out is None and c.pending["GOLDPETAL"]["stage"] == "breakout"


def test_confirmed_outside_trade_window_is_not_sent():
    c = CandleConfirm()
    df = candles([("19:30", 12590, 12612, 12588, 12610)])
    c.update("GOLDPETAL", pick("LONG", 12610), BOX, df, t("19:39"))
    df = candles([("19:30", 12590, 12625, 12588, 12620), ("19:45", 12626, 12650, 12624, 12645),
                  ("20:00", 12645, 12646, 12644, 12645)])
    out, note = c.update("GOLDPETAL", None, BOX, df, t("20:01"), allow_entry=False)
    assert out is None and "outside the radar's trade window" in note


def test_stop_and_target_same_rule_as_engine():
    assert stop_and_target("LONG", 12645.0, 12550.0) == (12550.0, 12787.5)   # risk 95, target 1.5R
    assert stop_and_target("SHORT", 12455.0, 12550.0) == (12550.0, 12312.5)
    s, tg = stop_and_target("LONG", 10000.0, 9000.0)                         # too wide: 0.8% default
    assert (s, tg) == (9920.0, 10120.0)
