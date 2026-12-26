"""A missing figure must read NO DATA. It must never be shown or used as a real one."""
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import src.api.server as srv
import src.feeds.indmoney_commodity_feed as f
from src.analytics.commodity_luxalgo_engine import *  # noqa: F401,F403
from src.analytics import commodity_luxalgo_engine as eng
from src.analytics.commodity_priority_engine import CommodityPriorityEngine as P

ROOT = Path(__file__).resolve().parent.parent
PAGE = (ROOT / "frontend/index.html").read_text(encoding="utf-8")


def _engine():
    cls = next(v for v in vars(eng).values() if isinstance(v, type) and hasattr(v, "_empty_result"))
    return cls()


def _feed(monkeypatch, quote):
    feed = f.INDMoneyCommodityFeed.__new__(f.INDMoneyCommodityFeed)
    feed.cache_ttl, feed._quote_cache, feed._cache_time, feed._broker_cooldown_until = 15, {}, 0.0, 0.0
    monkeypatch.setattr(feed, "_get_valid_headers", lambda: {})
    code = f.ACTIVE_MCX_CONTRACTS["CRUDEOILM"]["scrip_code"]
    monkeypatch.setattr(f.requests, "get", lambda *a, **k: SimpleNamespace(status_code=200, json=lambda: {"data": {code: quote}}))
    return feed.fetch_live_quotes(force=True)["CRUDEOILM"]


def test_missing_quote_fields_stay_missing(monkeypatch):
    q = _feed(monkeypatch, {"live_price": 5000.0})
    assert q["ltp"] == 5000.0
    assert all(q[k] is None for k in ("high", "low", "open", "prev_close", "change_pct"))


def test_missing_change_is_worked_out_only_from_real_prices(monkeypatch):
    assert _feed(monkeypatch, {"live_price": 5050.0, "prev_close": 5000.0})["change_pct"] == 1.0


def test_empty_result_has_no_zero_prices_and_the_ranking_still_works():
    r = _engine()._empty_result("CRUDEOILM", "no candles")
    assert all(r[k] is None for k in ("ltp", "ema20", "ema50", "box_top", "box_bottom", "box_mid", "vol_ratio", "typical_margin_inr"))
    best = P.select_priority_commodity({"CRUDEOILM": r})
    assert best["ltp"] is None and best["option_directive"]["strike_name"] == "ATM: NO DATA"


@pytest.mark.parametrize("age,stale", [(None, True), (600, True), (5, False)])
def test_price_age_is_real(age, stale):
    at = 0.0 if age is None else time.time() - age
    got = srv._price_age(SimpleNamespace(ind_feed=SimpleNamespace(_cache_time=at)))
    assert got["prices_stale"] is stale and (got["prices_as_of"] is None) == (age is None)


def test_failed_contract_list_keeps_the_last_real_one_and_asks_again(monkeypatch):
    feed = f.INDMoneyCommodityFeed.__new__(f.INDMoneyCommodityFeed)
    real = object()
    feed._instruments_df, feed._instruments_date, feed._instruments_retry_at = real, "2020-01-01", 0.0
    feed.auth_client = SimpleNamespace(get_auth_headers=lambda: {})
    feed.contracts_source = "INDstocks list of 2020-01-01"
    monkeypatch.setattr(f.requests, "get", lambda *a, **k: SimpleNamespace(status_code=500, content=b""))
    feed.refresh_instruments()
    assert feed._instruments_df is real and feed._instruments_date == "2020-01-01" and feed._instruments_retry_at > time.time()


@pytest.mark.parametrize("claim", ["GATEWAY: ONLINE<", "~₹22K", "~₹28K", "~₹1K", ">CONFIRMED<", "-eia-text\">Clear<", "MCX ACTIVE"])
def test_page_starts_without_fixed_claims(claim):
    assert claim not in PAGE


def test_no_unproven_win_rates():
    assert "% won" not in "".join(l for l in (ROOT / "src/analytics/session_clock.py").read_text(encoding="utf-8").splitlines() if "guidance" in l)
