"""Trading rules chosen from the backtest analysis (data/backtest/analysis.md).

Each rule: fn(market, p_outcome0, hours_to_event) -> outcome index to buy, or None.
CORE  = held up first 30 days AND last 15 days, not driven by after-the-fact volume  -> most bets.
WATCH = promising but unstable or possibly bias-inflated                          -> small share, to verify live.
"""
from __future__ import annotations

from .model import Market


def _fav(p):
    return (0, p) if p >= 0.5 else (1, 1 - p)


def politics_fav(m: Market, p: float, hrs: float):
    """Politics/Mentions: buy the favorite at 55-95c, 3-48h before. Long shots here are overbet."""
    if m.top != "Politics" or not 3 <= hrs <= 48:
        return None
    side, q = _fav(p)
    return side if 0.55 <= q <= 0.95 else None


def sports_dog_us(m: Market, p: float, hrs: float):
    """US leagues (NBA/NHL/CFB/NFL): buy 5-15c underdogs. Possibly inflated by volume bias."""
    if m.top != "Sports" or m.sub not in {"NBA", "NHL", "CFB", "NFL"}:
        return None
    side, q = _fav(p)
    return 1 - side if 0.05 <= 1 - q <= 0.15 else None


def crypto_no_far(m: Market, p: float, hrs: float):
    """Crypto Yes/No price markets: buy No >= 24h out. Lost in first 30 days, won in last 15."""
    if m.top != "Crypto" or not m.is_yes_no or hrs < 20:
        return None
    return 1 if 0.05 <= 1 - p <= 0.95 else None


def economy_no(m: Market, p: float, hrs: float):
    """Economy Yes/No markets: buy No, 3-48h out. Small, stable, not significant."""
    if m.top != "Economy" or not m.is_yes_no or not 3 <= hrs <= 48:
        return None
    return 1 if 0.05 <= 1 - p <= 0.95 else None


CORE = {"R_politics_fav": politics_fav}
WATCH = {"R_sports_dog_us": sports_dog_us, "R_crypto_no_far": crypto_no_far, "R_economy_no": economy_no}
