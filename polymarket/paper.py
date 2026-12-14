"""Daily paper trading: many small bets on live Polymarket markets, settled on real outcomes.

    python -m polymarket.paper run          # settle finished bets, place today's bets, write report
    python -m polymarket.paper settle|predict|report

No real money moves. Bets are priced at the live best ask (what a market order would pay)
plus the market's real taker fee, so results should be close to what real trading would get.
"""
from __future__ import annotations

import argparse
import json
import hashlib
import random
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from . import api
from .backtest import HORIZONS
from .charts import make_charts
from .model import fee, parse_event
from .report import fmt, summarize
from .rules import CORE, WATCH
from .strategies import STRATEGIES

ROOT = Path(__file__).resolve().parent.parent / "data"
POS = ROOT / "paper" / "positions.csv"
ACCOUNT = ROOT / "paper" / "account.json"
# losing in the 45-day backtest and again live (12-10..12-14): no more exploration money
EXPLORE_EXCLUDE = {"momentum_24h", "buy_yes", "longshot_02_15", "dog_15_30", "reversal_24h", "coin_flip"}
COLS = ["bet_id", "opened_at", "market_id", "question", "top", "sub", "horizon_h", "strategy",
        "side_idx", "side", "mid_price", "exec_price", "shares", "stake", "fee", "end_ts",
        "status", "won", "pnl", "settled_at"]


def load() -> pd.DataFrame:
    if POS.exists():
        df = pd.read_csv(POS, dtype={"market_id": str, "bet_id": str})
        for c in ("won", "pnl", "settled_at", "status"):  # empty until settled -> keep as object
            df[c] = df[c].astype(object)
        return df
    return pd.DataFrame(columns=COLS)


def save(df: pd.DataFrame):
    POS.parent.mkdir(parents=True, exist_ok=True)
    df[COLS].to_csv(POS, index=False)


def account(start_cash: float | None = None) -> dict:
    """Bankroll state; created on first run with start_cash."""
    if ACCOUNT.exists():
        return json.loads(ACCOUNT.read_text())
    acc = {"start_cash": start_cash or 1_000.0,
           "created": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    ACCOUNT.parent.mkdir(parents=True, exist_ok=True)
    ACCOUNT.write_text(json.dumps(acc, indent=2))
    return acc


def balances(df: pd.DataFrame, acc: dict) -> dict:
    stake = pd.to_numeric(df["stake"], errors="coerce").fillna(0)
    fees = pd.to_numeric(df["fee"], errors="coerce").fillna(0)
    pnl = pd.to_numeric(df["pnl"], errors="coerce").fillna(0)
    settled = df["status"].isin(["won", "lost", "void"])
    is_open = df["status"] == "open"
    cash = acc["start_cash"] - (stake + fees).sum() + (pnl + stake + fees)[settled].sum()
    at_risk = stake[is_open].sum()
    equity = cash + at_risk  # open bets marked at cost
    return dict(cash=cash, at_risk=at_risk, equity=equity, realized=pnl[settled].sum(),
                fees_paid=fees.sum())


def fill(token: str, budget: float, max_slip: float = 0.02):
    """Market-buy up to `budget` USDC by walking the live ask book, at most max_slip above best ask.
    Returns (shares, cost, avg_price) or None."""
    try:
        asks = api.book_asks(token)
    except Exception:
        return None
    if not asks:
        return None
    limit = asks[0][0] + max_slip
    budget = max(budget, 5 * asks[0][0] * 1.01)  # Polymarket minimum order = 5 shares
    shares = cost = 0.0
    for px, size in asks:
        if px > limit or cost >= budget:
            break
        take = min(size, (budget - cost) / px)
        shares += take
        cost += take * px
    if shares < 5:  # Polymarket minimum order size
        return None
    return shares, cost, cost / shares


def now() -> float:
    return time.time()


def settle(df: pd.DataFrame) -> pd.DataFrame:
    open_ = df[(df["status"] == "open") & (df["end_ts"].astype(float) < now())]
    cache, n = {}, 0
    for i, row in open_.iterrows():
        mid = row["market_id"]
        if mid not in cache:
            try:
                cache[mid] = api.market(mid)
            except Exception:
                cache[mid] = None
        m = cache[mid]
        if not m or not m.get("closed"):
            continue

        try:
            final = float(json.loads(m["outcomePrices"])[int(row["side_idx"])])
        except (ValueError, KeyError, IndexError, TypeError):
            continue
        if 0.02 < final < 0.98 and final != 0.5:
            continue  # closed but not cleanly resolved yet (0.5 = official 50/50 split)
        payout = float(row["shares"]) * final
        df.at[i, "pnl"] = round(payout - float(row["stake"]) - float(row["fee"]), 5)
        df.at[i, "won"] = int(final >= 0.5)
        df.at[i, "status"] = "won" if final >= 0.99 else "lost" if final <= 0.01 else "void"
        df.at[i, "settled_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        n += 1
    print(f"settled {n} bets")
    return df


def predict(df: pd.DataFrame, max_bets: int, min_vol: float, core_share: float, watch_share: float,
            max_hours: int, bet_pct: float, acc: dict, max_explore: int = 20):
    t0 = now()
    fmt_ = "%Y-%m-%dT%H:%M:%SZ"
    lo = datetime.fromtimestamp(t0, timezone.utc)
    evs = api.events(False, lo.strftime(fmt_), (lo + timedelta(hours=max_hours + 24)).strftime(fmt_))
    done = set(zip(df["market_id"].astype(str), df["strategy"]))
    rng = random.Random(int(t0 // 86400))
    cands = []
    for ev in evs:
        ms = [m for m in parse_event(ev) if m.accepting and not m.closed and m.volume >= min_vol]
        ms.sort(key=lambda m: -m.volume)
        for m in ms[:2]:
            hrs = (m.end - t0) / 3600
            if not 0.5 <= hrs <= max_hours or m.best_ask is None or m.best_bid is None:
                continue
            if m.best_ask - m.best_bid > 0.05 or m.best_bid <= 0:
                continue
            p = (m.best_ask + m.best_bid) / 2
            p_prev = p - m.day_change if m.day_change is not None else None
            h = min(HORIZONS, key=lambda x: abs(x - hrs))
            rules = [(n, f, "core") for n, f in CORE.items()] + [(n, f, "watch") for n, f in WATCH.items()]
            for name, rule, tier in rules:
                if (m.id, name) in done:
                    continue
                side = rule(m, p, hrs)
                if side is None:
                    continue
                px = m.best_ask if side == 0 else round(1 - m.best_bid, 4)
                if 0.01 <= px <= 0.99:
                    cands.append(dict(m=m, strategy=name, side=side, mid=p if side == 0 else 1 - p,
                                      px=px, h=h, tier=tier, hrs=hrs))
            for name, strat in STRATEGIES.items():
                if (m.id, name) in done:
                    continue
                side = strat(m, p, p_prev)
                if side is None:
                    continue
                px = m.best_ask if side == 0 else round(1 - m.best_bid, 4)
                if not 0.01 <= px <= 0.99:
                    continue
                cands.append(dict(m=m, strategy=name, side=side, mid=p if side == 0 else 1 - p,
                                  px=px, h=h, tier="explore", hrs=hrs))
    # budget: core rules first, then watch-list rules, then spread-out exploration
    picked = []
    quota = {"core": int(max_bets * core_share), "watch": int(max_bets * watch_share)}
    for tier in ("core", "watch"):
        tc = [c for c in cands if c["tier"] == tier]
        tc.sort(key=lambda c: (abs(c["hrs"] - 12), -c["m"].volume))  # prefer ~12h out, liquid
        per_rule: dict = {}
        names = sorted({c["strategy"] for c in tc})
        cap = quota[tier] // max(len(names), 1) if tier == "watch" else quota[tier]
        for c in tc:
            if sum(1 for x in picked if x["tier"] == tier) >= quota[tier]:
                break
            if per_rule.get(c["strategy"], 0) >= cap:
                continue
            per_rule[c["strategy"]] = per_rule.get(c["strategy"], 0) + 1
            picked.append(c)
    # exploration: capped, and never in strategies the backtest + live results already show losing
    rest = [c for c in cands if c["tier"] == "explore" and c["strategy"] not in EXPLORE_EXCLUDE
            and not (c["m"].top == "Sports" and c["mid"] < 0.5)]
    explore_cap = len(picked) + max_explore
    # stratify exploration over (strategy, top) so every cell keeps getting data
    buckets: dict = {}
    for c in rest:
        buckets.setdefault((c["strategy"], c["m"].top), []).append(c)
    for b_ in buckets.values():
        rng.shuffle(b_)
    keys = list(buckets)
    rng.shuffle(keys)
    while len(picked) < min(max_bets, explore_cap) and any(buckets.values()):
        for k in keys:
            if buckets[k] and len(picked) < min(max_bets, explore_cap):
                picked.append(buckets[k].pop())
    from collections import Counter
    print("picked by tier:", dict(Counter(c["tier"] for c in picked)))

    ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
    bal = balances(df, acc)
    budget = bal["equity"] * bet_pct          # e.g. 0.1% of equity per bet
    cash = bal["cash"]
    rows = []
    for c in picked:
        m = c["m"]
        if cash < max(budget, 5.0) * 1.1:
            print("out of cash, stopping")
            break
        f = fill(m.tokens[c["side"]], budget)
        if f is None:
            continue
        shares, stake, px = f
        stake, px = round(stake, 2), round(px, 4)
        cash -= stake
        bid = hashlib.md5(f"{m.id}|{c['strategy']}|{ts}".encode()).hexdigest()[:12]
        rows.append(dict(bet_id=bid, opened_at=ts, market_id=m.id, question=m.question[:120],
                         top=m.top, sub=m.sub, horizon_h=c["h"], strategy=c["strategy"],
                         side_idx=c["side"], side=m.outcomes[c["side"]], mid_price=round(c["mid"], 4),
                         exec_price=px, shares=round(shares, 4), stake=stake,
                         fee=round(fee(shares, px, m.fee_rate, m.fee_exp), 5), end_ts=int(m.end),
                         status="open", won="", pnl="", settled_at=""))
    print(f"candidates {len(cands)}, placed {len(rows)} paper bets "
          f"(${sum(r['stake'] for r in rows):,.2f}, target ${budget:,.0f}/bet)")
    return pd.concat([df, pd.DataFrame(rows)], ignore_index=True) if rows else df


def report(df: pd.DataFrame, acc: dict):
    out = ROOT / "paper" / "report.md"
    b = balances(df, acc)
    s = df[df["status"].isin(["won", "lost", "void"])].copy()
    o = df[df["status"] == "open"]
    md = [f"# Polymarket paper trading — ${acc['start_cash']:,.0f} account\n",
          f"| start | equity | return | cash | in open bets | realized PnL | fees paid |\n|---|---|---|---|---|---|---|\n"
          f"| ${acc['start_cash']:,.0f} | ${b['equity']:,.2f} | {b['equity'] / acc['start_cash'] - 1:+.2%} | "
          f"${b['cash']:,.2f} | ${b['at_risk']:,.2f} | ${b['realized']:+,.2f} | ${b['fees_paid']:,.2f} |\n",
          f"Updated {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC · open bets: {len(o)} (${o['stake'].astype(float).sum():.2f}) · "
          f"settled: {len(s)}\n"]
    if not s.empty:
        for c in ["pnl", "stake", "exec_price", "won"]:
            s[c] = s[c].astype(float)
        s["day"] = s["opened_at"].str[:10]
        tot = s["pnl"].sum()
        md += [f"**Total PnL ${tot:+.2f} on ${s['stake'].sum():.2f} staked → ROI {tot / s['stake'].sum():+.1%}**\n",
               "\n## By strategy\n", fmt(summarize(s, ["strategy"])),
               "\n## By category\n", fmt(summarize(s, ["top"])),
               "\n## By sub-category (n ≥ 10)\n", fmt(summarize(s, ["top", "sub"], 10)),
               "\n## Strategy × category (n ≥ 10)\n", fmt(summarize(s, ["strategy", "top"], 10)),
               "\n## By horizon\n", fmt(summarize(s, ["horizon_h"])),
               "\n## Daily (by day bet was placed)\n", fmt(summarize(s, ["day"]).sort_index())]
    out.write_text("\n".join(md))
    print(f"wrote {out}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "settle", "predict", "report"])
    ap.add_argument("--max-bets", type=int, default=100)
    ap.add_argument("--min-vol", type=float, default=2000)
    ap.add_argument("--core", type=float, default=0.5, help="share of daily bets for CORE rules")
    ap.add_argument("--watch", type=float, default=0.35, help="share for WATCH rules")
    ap.add_argument("--max-explore", type=int, default=20, help="max exploration bets per day")
    ap.add_argument("--max-hours", type=int, default=72)
    ap.add_argument("--bankroll", type=float, default=1_000, help="starting cash (first run only)")
    ap.add_argument("--bet-pct", type=float, default=0.002, help="stake per bet as share of equity")
    a = ap.parse_args()
    acc = account(a.bankroll)
    df = load()
    if a.cmd in ("run", "settle"):
        df = settle(df)
    if a.cmd in ("run", "predict"):
        df = predict(df, a.max_bets, a.min_vol, a.core, a.watch, a.max_hours, a.bet_pct, acc, a.max_explore)
    if a.cmd != "report":
        save(df)
    report(df, acc)
    try:
        for f in make_charts(df, acc, ROOT):
            print(f"chart {f}")
    except Exception as e:  # charts are nice-to-have; never block trading
        print(f"chart failed: {e}")


if __name__ == "__main__":
    main()
