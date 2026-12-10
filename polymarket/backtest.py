"""Backtest the strategies on already-resolved Polymarket markets.

For each past day, take markets whose reference time (game start / endDate) fell on that day,
pretend we bet `stake` dollars at `h` hours before that time, at the historical price + slippage,
pay the real taker fee, and settle on the real outcome.

    python -m polymarket.backtest --days 30
"""
from __future__ import annotations

import argparse
import hashlib
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from . import api
from .model import Market, fee, parse_event
from .report import fmt, summarize
from .strategies import STRATEGIES

HORIZONS = [1, 6, 24, 72]  # hours before reference time
OUT = Path(__file__).resolve().parent.parent / "data" / "backtest"


def _h(s: str) -> int:
    return int(hashlib.md5(s.encode()).hexdigest()[:8], 16)


def sample_day(day: date, per_sub: int, min_vol: float) -> list[Market]:
    lo = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    hi = lo + timedelta(days=1) - timedelta(seconds=1)
    # endDate filter is on the event; pad so sports markets keyed on game start are included
    evs = api.events(True, lo.strftime("%Y-%m-%dT%H:%M:%SZ"), hi.strftime("%Y-%m-%dT%H:%M:%SZ"), cache=True)
    by_sub: dict[tuple, list[Market]] = defaultdict(list)
    for ev in evs:
        # NB: volume here is FINAL volume (known only after the fact). Surprise outcomes attract
        # late volume, so ranking/filtering hard on it is look-ahead bias that makes long shots
        # look profitable. Keep only a low floor and pick markets within an event at random.
        ms = [m for m in parse_event(ev) if m.winner() is not None and m.volume >= min_vol]
        ms.sort(key=lambda m: _h(m.id))
        for m in ms[:2]:  # at most 2 markets per event -> less correlated bets
            by_sub[(m.top, m.sub)].append(m)
    picked = []
    for k, ms in by_sub.items():
        ms.sort(key=lambda m: _h(m.id))  # deterministic pseudo-random sample
        picked += ms[:per_sub]
    return picked


def price_at(hist, ts, max_stale=3 * 3600):
    best = None
    for t, p in hist:
        if t <= ts:
            best = (t, p)
        else:
            break
    if best is None or ts - best[0] > max_stale:
        return None
    return best[1]


def simulate(m: Market, stake: float, slip: float) -> list[dict]:
    end = int(m.end)
    start = int(max(m.created, end - 8 * 86400))
    try:
        hist = api.price_history(m.tokens[0], start, end, 60)
    except Exception:
        return []
    if not hist:
        return []
    win = m.winner()
    rows = []
    for h in HORIZONS:
        entry = end - h * 3600
        if m.created > entry - 3600 or (m.closed_time and m.closed_time <= entry):
            continue
        p = price_at(hist, entry)
        if p is None:
            continue
        p_prev = price_at(hist, entry - 86400, max_stale=6 * 3600)
        for name, strat in STRATEGIES.items():
            side = strat(m, p, p_prev)
            if side is None:
                continue
            q = p if side == 0 else 1 - p
            px = min(round(q + slip, 4), 0.995)
            shares = stake / px
            f = fee(shares, px, m.fee_rate, m.fee_exp)
            won = int(side == win)
            rows.append(dict(
                date=datetime.fromtimestamp(end, timezone.utc).date().isoformat(),
                market_id=m.id, question=m.question[:90], top=m.top, sub=m.sub, horizon_h=h,
                strategy=name, side=m.outcomes[side], mid_price=round(q, 4), exec_price=px,
                stake=stake, fee=round(f, 5), won=won, pnl=round(won * shares - stake - f, 5),
                volume=round(m.volume),
            ))
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--end", default=None, help="last day (YYYY-MM-DD), default yesterday-1")
    ap.add_argument("--per-sub", type=int, default=12, help="markets per sub-category per day")
    ap.add_argument("--min-vol", type=float, default=300)
    ap.add_argument("--stake", type=float, default=1.0)
    ap.add_argument("--slip", type=float, default=0.01, help="price paid above mid (spread)")
    ap.add_argument("--workers", type=int, default=12)
    a = ap.parse_args()

    last = date.fromisoformat(a.end) if a.end else date.today() - timedelta(days=2)
    days = [last - timedelta(days=i) for i in range(a.days)][::-1]
    markets: list[Market] = []
    with ThreadPoolExecutor(4) as ex:
        for d, ms in zip(days, ex.map(lambda d: sample_day(d, a.per_sub, a.min_vol), days)):
            print(f"{d}: {len(ms)} markets sampled", flush=True)
            markets += ms
    print(f"simulating {len(markets)} markets ...", flush=True)
    rows = []
    with ThreadPoolExecutor(a.workers) as ex:
        for i, r in enumerate(ex.map(lambda m: simulate(m, a.stake, a.slip), markets)):
            rows += r
            if i % 500 == 0:
                print(f"  {i}/{len(markets)}", flush=True)
    df = pd.DataFrame(rows)
    OUT.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUT / "trades.csv.gz", index=False)
    write_report(df, a, days)
    print(f"wrote {OUT/'report.md'}  ({len(df)} simulated bets)")


def write_report(df: pd.DataFrame, a, days):
    days_sorted = sorted(df["date"].unique())
    cut = days_sorted[int(len(days_sorted) * 2 / 3)]
    train, test = df[df["date"] < cut], df[df["date"] >= cut]
    key = ["strategy", "top", "sub", "horizon_h"]
    tr = summarize(train, key, min_n=40)
    te = summarize(test, key, min_n=1)
    wf = tr[tr["t_stat"] > 2].head(25).join(te[["n", "roi", "win_rate"]], rsuffix="_test", how="left")
    wf = wf[["n", "roi", "t_stat", "n_test", "roi_test", "win_rate_test"]]

    md = [f"# Polymarket backtest\n",
          f"Days: {days[0]} → {days[-1]} · bets: {len(df)} · markets: {df['market_id'].nunique()} · "
          f"stake ${a.stake}/bet · slippage {a.slip:+.2f} · real taker fees · min volume ${a.min_vol:.0f}\n",
          "ROI = total PnL / total staked. t_stat ≈ ROI / standard error; |t| < 2 is probably noise. "
          "Bets on the same day are correlated, so true uncertainty is larger than t_stat suggests.\n",
          "\n## 1. By top category (all strategies pooled)\n", fmt(summarize(df, ["top"])),
          "\n## 2. By strategy (all categories)\n", fmt(summarize(df, ["strategy"])),
          "\n## 3. By horizon (hours before event)\n", fmt(summarize(df, ["horizon_h"])),
          "\n## 4. Strategy × top category (n ≥ 50)\n", fmt(summarize(df, ["strategy", "top"], 50)),
          "\n## 5. Best strategy × sub-category × horizon (n ≥ 50, top 40)\n",
          fmt(summarize(df, key, 50), 40),
          "\n## 6. Worst (n ≥ 50, bottom 15)\n", fmt(summarize(df, key, 50).iloc[::-1], 15),
          f"\n## 7. Out-of-sample check\nPicked on the first 2/3 of days (< {cut}) with t>2, "
          f"then measured on the last 1/3. If roi_test stays positive, the edge is more likely real.\n",
          fmt(wf),
          ]
    (OUT / "report.md").write_text("\n".join(md))


if __name__ == "__main__":
    main()
