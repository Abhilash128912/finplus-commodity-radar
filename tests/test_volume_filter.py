from src.analytics import commodity_luxalgo_engine as E


def test_volume_filter_default_is_1_3x():
    assert E.MIN_VOLUME_PACE == 1.3


def test_volume_pace_scales_the_forming_bar_to_a_full_bar():
    # half a bar gone, 65 traded, average 100 per bar: pace = (65 / 0.5) / 100 = 1.3
    assert round(E.volume_pace(65, 0.5, 100), 2) == 1.3


def test_choppiness_flags_a_sideways_market_and_not_a_trend():
    import numpy as np
    n = 120
    flat_c = 100 + np.tile([0.5, -0.5], n // 2)
    flat = E.choppiness(flat_c + 0.4, flat_c - 0.4, flat_c)
    trend_c = 100 + np.arange(n) * 1.0
    trend = E.choppiness(trend_c + 0.4, trend_c - 0.4, trend_c)
    assert flat >= E.CHOP_LEVEL and trend < E.CHOP_LEVEL


def test_choppiness_is_none_without_enough_bars():
    assert E.choppiness([1.0] * 5, [0.5] * 5, [0.8] * 5) is None
