"""Thin client for Polymarket public APIs (read-only, no keys needed)."""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

import requests

GAMMA = "https://gamma-api.polymarket.com"
CLOB = "https://clob.polymarket.com"
CACHE_DIR = Path(os.environ.get("PM_CACHE", Path.home() / ".cache" / "polymarket"))

_session = requests.Session()
_session.headers.update({"Accept-Encoding": "gzip", "User-Agent": "pm-quant/0.1"})


def _get(url: str, params: dict | None = None, retries: int = 5):
    for i in range(retries):
        try:
            r = _session.get(url, params=params, timeout=60)
            if r.status_code == 429 or r.status_code >= 500:
                raise requests.HTTPError(f"{r.status_code}")
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError):
            if i == retries - 1:
                raise
            time.sleep(1.5 * 2 ** i)


def _cached(key: str, fn):
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    f = CACHE_DIR / (hashlib.sha1(key.encode()).hexdigest() + ".json")
    if f.exists():
        return json.loads(f.read_text())
    data = fn()
    f.write_text(json.dumps(data))
    return data


def events(closed: bool, end_min: str, end_max: str, cache: bool = False) -> list[dict]:
    """All events (with nested markets and tags) whose endDate is in [end_min, end_max]."""
    def fetch():
        out, cur = [], None
        while True:
            p = dict(closed=str(closed).lower(), limit=100, end_date_min=end_min, end_date_max=end_max)
            if cur:
                p["after_cursor"] = cur
            d = _get(f"{GAMMA}/events/keyset", p)
            out += d.get("events") or []
            cur = d.get("next_cursor")
            if not cur or not d.get("events"):
                return out
    if cache:
        return _cached(f"events|{closed}|{end_min}|{end_max}", fetch)
    return fetch()


def market(market_id: str) -> dict | None:
    d = _get(f"{GAMMA}/markets/{market_id}")
    return d if isinstance(d, dict) and d.get("id") else None


def price_history(token_id: str, start_ts: int, end_ts: int, fidelity: int = 60) -> list[tuple[int, float]]:
    """Hourly (fidelity minutes) price series for one outcome token. Cached (history is immutable)."""
    key = f"ph|{token_id}|{start_ts}|{end_ts}|{fidelity}"

    def fetch():
        d = _get(f"{CLOB}/prices-history",
                 dict(market=token_id, startTs=start_ts, endTs=end_ts, fidelity=fidelity))
        return [(h["t"], h["p"]) for h in d.get("history", [])]
    return [tuple(x) for x in _cached(key, fetch)]


def book_asks(token_id: str) -> list[tuple[float, float]]:
    """Live ask ladder for one outcome token, cheapest first: [(price, size), ...]."""
    d = _get(f"{CLOB}/book", dict(token_id=token_id), retries=2)
    asks = [(float(a["price"]), float(a["size"])) for a in d.get("asks") or []]
    return sorted(asks)
