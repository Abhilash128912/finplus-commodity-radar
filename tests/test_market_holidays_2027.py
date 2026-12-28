import datetime
from zoneinfo import ZoneInfo

import pytest

from src.analytics.session_clock import MCXSessionClock
from src.utils import indian_market_calendar as cal


@pytest.mark.parametrize("day,hour,is_open", [((1, 26), 11, False), ((1, 26), 20, False), ((1, 1), 11, True), ((1, 1), 18, False),
                                              ((3, 22), 11, False), ((3, 22), 18, True), ((3, 26), 18, False), ((1, 27), 20, True)])
def test_2027_sessions(monkeypatch, day, hour, is_open):
    now = datetime.datetime(2027, *day, hour, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    monkeypatch.setattr(cal, "get_current_ist_datetime", lambda: now)
    assert cal.is_mcx_market_open_ist()[0] is is_open
    assert MCXSessionClock.get_session_info(now)["is_open"] is is_open
