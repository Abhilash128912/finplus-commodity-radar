import numpy as np
import pandas as pd
from src.analytics import session_study as ss


def _fake_history(feed, symbol, weeks):
    rng = np.random.default_rng(7)
    idx = []
    day = pd.Timestamp("2026-10-26", tz="Asia/Kolkata")
    while len(idx) < 1500:
        if day.weekday() < 5:
            t = day + pd.Timedelta(hours=9)
            while t.hour < 23:
                idx.append(t)
                t += pd.Timedelta(minutes=15)
        day += pd.Timedelta(days=1)
    px = 8000 + np.cumsum(rng.normal(0, 8, len(idx)))
    df = pd.DataFrame({"Open": px, "High": px + rng.uniform(1, 15, len(idx)), "Low": px - rng.uniform(1, 15, len(idx)),
                       "Close": px + rng.normal(0, 4, len(idx)), "Volume": rng.uniform(100, 2000, len(idx))}, index=idx)
    df["High"] = df[["Open", "High", "Close"]].max(axis=1)
    df["Low"] = df[["Open", "Low", "Close"]].min(axis=1)
    return df


def test_study_runs_and_groups(monkeypatch):
    monkeypatch.setattr(ss, "_history", _fake_history)
    out = ss.run(weeks=3)
    assert set(out["by_window"]) >= {"09:00-12:00", "19:00-22:30"}
    assert all(v is None or v["calls"] > 0 for v in out["by_window"].values())
    for c in out["calls"]:
        assert c["o1.0"] in ("TARGET", "STOP", "TIME")
