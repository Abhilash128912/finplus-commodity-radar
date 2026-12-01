"""15m candles come only from the documented INDstocks historical endpoint; no synthetic bars."""
import pandas as pd

import src.feeds.commodity_feed as cf


class _Resp:
    def __init__(self, code, payload):
        self.status_code = code
        self._p = payload
        self.text = str(payload)

    def json(self):
        return self._p


class _Ind:
    def _get_valid_headers(self):
        return {"Authorization": "T"}


def _feed():
    return cf.CommodityMarketFeed(cache_ttl_seconds=0, ind_feed=_Ind())


def test_parses_documented_format(monkeypatch):
    scrip = cf.ACTIVE_MCX_CONTRACTS["CRUDEOILM"]["scrip_code"]
    seen = {}

    def fake_get(url, headers=None, params=None, timeout=None):
        seen["url"], seen["params"] = url, params
        bars = [{"ts": 1796100000 + i * 900, "o": 100 + i, "h": 101 + i, "l": 99 + i, "c": 100.5 + i, "v": 10} for i in range(60)]
        return _Resp(200, {"success": True, "data": {scrip: {"candles": bars}}})

    monkeypatch.setattr(cf.requests, "get", fake_get)
    df = _feed().fetch_15m_candles("CRUDEOILM")
    assert seen["url"].endswith("/market/historical/15minute")
    assert seen["params"]["scrip-codes"] == scrip and isinstance(seen["params"]["start_time"], int)
    assert len(df) == 60 and list(df.columns) == ["Open", "High", "Low", "Close", "Volume"]
    assert df["Close"].iloc[-1] == 159.5


def test_no_synthetic_bars_when_broker_fails(monkeypatch):
    monkeypatch.setattr(cf.requests, "get", lambda *a, **k: _Resp(403, {"message": "revoked"}))
    assert _feed().fetch_15m_candles("CRUDEOILM").empty
