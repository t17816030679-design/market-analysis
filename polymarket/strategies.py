"""Simple, transparent prediction rules.

Each strategy sees a snapshot: p = price of outcome 0 now, p_prev = price of outcome 0
24h earlier (may be None), and the Market. It returns the outcome index to BUY, or None.
"""
from __future__ import annotations

import hashlib

from .model import Market


def _fav(p):
    return (0, p) if p >= 0.5 else (1, 1 - p)


def favorite(lo, hi):
    def f(m: Market, p, p_prev):
        side, q = _fav(p)
        return side if lo <= q <= hi else None
    return f


def underdog(lo, hi):
    def f(m: Market, p, p_prev):
        side, q = _fav(p)
        dog = 1 - side
        return dog if lo <= 1 - q <= hi else None
    return f


def buy_no(m: Market, p, p_prev):
    return 1 if m.is_yes_no and 0.05 <= 1 - p <= 0.95 else None


def buy_yes(m: Market, p, p_prev):
    return 0 if m.is_yes_no and 0.05 <= p <= 0.95 else None


def momentum(m: Market, p, p_prev):
    if p_prev is None or abs(p - p_prev) < 0.05 or not 0.05 <= p <= 0.95:
        return None
    return 0 if p > p_prev else 1


def reversal(m: Market, p, p_prev):
    s = momentum(m, p, p_prev)
    return None if s is None else 1 - s


def coin_flip(m: Market, p, p_prev):
    if not 0.05 <= p <= 0.95:
        return None
    return int(hashlib.md5(m.id.encode()).hexdigest(), 16) % 2


STRATEGIES = {
    "fav_55_70": favorite(0.55, 0.70),
    "fav_70_85": favorite(0.70, 0.85),
    "fav_85_95": favorite(0.85, 0.95),
    "fav_95_99": favorite(0.95, 0.99),
    "dog_30_45": underdog(0.30, 0.45),
    "dog_15_30": underdog(0.15, 0.30),
    "longshot_02_15": underdog(0.02, 0.15),
    "buy_no": buy_no,
    "buy_yes": buy_yes,
    "momentum_24h": momentum,
    "reversal_24h": reversal,
    "coin_flip": coin_flip,
}
