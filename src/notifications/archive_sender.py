"""
FinPlus+ - copy candles and breakout decisions to the Journal's permanent archive.

POST {JOURNAL_URL}/api/archive/candles and /api/archive/scans (Bearer ADMIN_TOKEN), in background
threads. Candles are sent once per 15-minute bar (closed bars only); a decision once per symbol/state/bar.
Symbols are stored with a prefix (e.g. "MCX:CRUDEOILM") so they never mix with NSE stocks.
Only the cloud copy writes (RENDER is set there); set ARCHIVE_PUSH=1 to force elsewhere.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any, Dict, List

import requests

from src.utils.time_and_logger import setup_logger

logger = setup_logger("ArchiveSender")
DEFAULT_JOURNAL_URL = "https://finplus-trading-journal.onrender.com"
_last_bucket: Dict[str, str] = {}


def enabled() -> bool:
    return bool(os.getenv("ADMIN_TOKEN", "").strip()) and (bool(os.getenv("RENDER")) or os.getenv("ARCHIVE_PUSH") == "1")


def _post(path: str, items: List[Dict[str, Any]]) -> None:
    """Retries twice (after 5 s and 20 s) so candles are not lost when the Journal is busy or restarting."""
    url = os.getenv("JOURNAL_URL", DEFAULT_JOURNAL_URL).rstrip("/") + path
    for attempt, wait in enumerate((0, 5, 20)):
        if wait:
            time.sleep(wait)
        try:
            r = requests.post(url, json={"items": items},
                              headers={"Authorization": f"Bearer {os.getenv('ADMIN_TOKEN', '').strip()}"}, timeout=60)
            if r.status_code == 200:
                return
            err = f"HTTP {r.status_code}"
        except requests.RequestException as e:
            err = type(e).__name__
        if attempt == 2:
            logger.warning("Archive %s failed after 3 tries: %s", path, err)


def _bucket() -> str:
    t = time.time()
    return str(int(t // 900))


def push_df(symbol: str, df) -> None:
    """df: DatetimeIndex + Open/High/Low/Close/Volume (closed bars). Sent at most once per 15m bar."""
    if not enabled() or df is None or df.empty:
        return
    key, b = f"c|{symbol}", _bucket()
    if _last_bucket.get(key) == b:
        return
    _last_bucket[key] = b
    now_ms = time.time() * 1000
    candles = []
    for ts, row in df.tail(120).iterrows():
        ms = int(ts.timestamp() * 1000)
        if ms + 900_000 <= now_ms:
            candles.append({"ts": ms, "o": float(row["Open"]), "h": float(row["High"]), "l": float(row["Low"]),
                            "c": float(row["Close"]), "v": float(row["Volume"])})
    if candles:
        threading.Thread(target=_post, args=("/api/archive/candles", [{"symbol": symbol, "candles": candles}]),
                         daemon=True).start()


def log_decision(symbol: str, category: str, state: str, direction: int, price, level, stop, reason: str,
                 detail: Dict[str, Any]) -> None:
    if not enabled() or not state:
        return
    key, b = f"s|{symbol}|{state}", _bucket()
    if _last_bucket.get(key) == b:
        return
    _last_bucket[key] = b
    item = {"symbol": symbol, "category": category, "state": state, "direction": direction, "price": price,
            "level": level, "stop": stop, "reason": reason, "detail": detail}
    threading.Thread(target=_post, args=("/api/archive/scans", [item]), daemon=True).start()
