from src.analytics import commodity_luxalgo_engine as E


def test_volume_filter_default_is_1_3x():
    assert E.MIN_VOLUME_PACE == 1.3


def test_volume_pace_scales_the_forming_bar_to_a_full_bar():
    # half a bar gone, 65 traded, average 100 per bar: pace = (65 / 0.5) / 100 = 1.3
    assert round(E.volume_pace(65, 0.5, 100), 2) == 1.3
