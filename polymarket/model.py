"""Market normalisation, categories, fees, resolution."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone

# Ordered: first match wins. (top category, sub-category label matcher)
TOP_RULES = [
    ("Crypto", {"Crypto", "Crypto Prices", "Bitcoin", "Ethereum"}),
    ("Esports", {"Esports"}),
    ("Sports", {"Sports", "Games", "Soccer", "Basketball", "Tennis", "Hockey", "NFL", "NBA", "MLB"}),
    ("Weather", {"Weather", "Daily Temperature", "Climate"}),
    ("Politics", {"Politics", "Elections", "Trump", "Geopolitics", "World"}),
    ("Economy", {"Economy", "Fed", "Finance", "Stocks", "Business", "Earnings", "Commodities", "Fed Rates"}),
    ("Tech", {"Tech", "AI", "Science"}),
    ("Culture", {"Culture", "Pop Culture", "Movies", "Music", "Awards", "Mentions", "Tweet Markets"}),
]
# Sub-categories: more specific labels worth tracking separately.
SUB_LABELS = [
    "5M", "15M", "1H", "4H", "Multi Strikes", "Up or Down",
    "Table Tennis", "Soccer", "NCAA Basketball", "NBA", "NFL", "CFB", "NHL", "Hockey", "Tennis", "MLB",
    "counter strike 2", "League of Legends", "Valorant", "Dota 2", "Darts", "Boxing", "UFC", "Cricket",
    "Formula 1", "Basketball", "Volleyball",
    "Highest temperature", "Lowest temperature", "Daily Temperature",
    "Elections", "Mentions", "Fed Rates", "Earnings",
]


def categorize(tags: list[str]) -> tuple[str, str]:
    s = set(tags)
    top = next((name for name, keys in TOP_RULES if s & keys), "Other")
    if top == "Crypto":
        sub = next((l for l in ["5M", "15M", "1H", "4H"] if l in s), "")
        kind = "UpDown" if "Up or Down" in s else ("Strikes" if "Multi Strikes" in s else "Other")
        return top, f"{kind} {sub}".strip()
    sub = next((l for l in SUB_LABELS if l in s), "")
    return top, sub or top


def _ts(s: str | None) -> float | None:
    if not s:
        return None
    s = s.replace(" ", "T").replace("Z", "+00:00")
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp()


@dataclass
class Market:
    id: str
    question: str
    event_title: str
    outcomes: list[str]
    tokens: list[str]
    prices: list[float]
    top: str
    sub: str
    created: float
    end: float          # reference time: game start for sports, else endDate
    closed_time: float | None
    volume: float
    fee_rate: float
    fee_exp: float
    best_bid: float | None
    best_ask: float | None
    closed: bool
    accepting: bool = True
    day_change: float | None = None
    raw_tags: list[str] = field(default_factory=list)

    @property
    def is_yes_no(self) -> bool:
        return [o.lower() for o in self.outcomes] == ["yes", "no"]

    def winner(self) -> int | None:
        """Index of winning outcome if cleanly resolved, else None."""
        if not self.closed or len(self.prices) != 2:
            return None
        if self.prices[0] >= 0.99 and self.prices[1] <= 0.01:
            return 0
        if self.prices[1] >= 0.99 and self.prices[0] <= 0.01:
            return 1
        return None


def fee(shares: float, price: float, rate: float, exp: float) -> float:
    """Polymarket taker fee in USDC: C * p * rate * (p*(1-p))^exponent.

    rate/exponent come from each market's feeSchedule (sports ~0.05, crypto ~0.01..0.25).
    Formula per Polymarket docs as recalled; not re-verified against the live docs page.
    """
    if rate <= 0:
        return 0.0
    return shares * price * rate * (price * (1 - price)) ** exp


def parse_event(ev: dict) -> list[Market]:
    tags = [t.get("label", "") for t in ev.get("tags") or []]
    top, sub = categorize(tags)
    out = []
    for m in ev.get("markets") or []:
        try:
            outcomes = json.loads(m.get("outcomes") or "[]")
            tokens = json.loads(m.get("clobTokenIds") or "[]")
            prices = [float(x) for x in json.loads(m.get("outcomePrices") or "[]")]
        except (ValueError, TypeError):
            continue
        if len(outcomes) != 2 or len(tokens) != 2 or len(prices) != 2:
            continue
        end = _ts(m.get("endDate") or ev.get("endDate"))
        start = _ts(m.get("gameStartTime") or m.get("eventStartTime") or ev.get("startTime"))
        if top in ("Sports", "Esports") and start and end:
            end = min(end, start)  # trade before the game, not in-play
        if end is None:
            continue
        fs = m.get("feeSchedule") or {}
        enabled = bool(m.get("feesEnabled"))
        out.append(Market(
            id=str(m["id"]), question=m.get("question", ""), event_title=ev.get("title", ""),
            outcomes=outcomes, tokens=tokens, prices=prices, top=top, sub=sub,
            created=_ts(m.get("createdAt")) or 0.0, end=end, closed_time=_ts(m.get("closedTime")),
            volume=float(m.get("volumeNum") or m.get("volume") or 0),
            fee_rate=float(fs.get("rate", 0)) if enabled else 0.0,
            fee_exp=float(fs.get("exponent", 1)) if enabled else 1.0,
            best_bid=float(m["bestBid"]) if m.get("bestBid") not in (None, "") else None,
            best_ask=float(m["bestAsk"]) if m.get("bestAsk") not in (None, "") else None,
            closed=bool(m.get("closed")), raw_tags=tags,
            accepting=bool(m.get("acceptingOrders", True)) and bool(m.get("active", True)),
            day_change=float(m["oneDayPriceChange"]) if m.get("oneDayPriceChange") not in (None, "") else None,
        ))
    return out
