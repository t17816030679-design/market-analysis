"""Daily profit charts for the paper account -> data/paper/charts/*.png

Two phone-sized images: account value over time, and ROI by category.
SVG is generated here from the data, then rendered to PNG by headless Chromium (render.js).
"""
from __future__ import annotations

import html
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

W = 400
CSS = """<style>
body{margin:0;background:#fff;font-family:-apple-system,'Segoe UI','Noto Sans CJK SC','PingFang SC',sans-serif}
.t{font-size:15px;font-weight:600;fill:#191919}.s{font-size:11px;fill:#666}
.a{font-size:10px;fill:#666}.l{font-size:11px;fill:#191919}
</style>"""
BLUE, RED, GRID, BASE = "#257de0", "#ec4647", "#e6e6e6", "#999999"


def _svg(h, body):
    return f'{CSS}<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{h}" viewBox="0 0 {W} {h}">{body}</svg>'


def _nice(lo, hi, n=4):
    span = max(hi - lo, 1e-9)
    raw = span / n
    mag = 10 ** len(str(int(raw))) / 10 if raw >= 1 else 1
    for m in (1, 2, 2.5, 5, 10):
        step = m * mag
        if span / step <= n:
            break
    import math
    a = math.floor(lo / step) * step
    ticks = []
    v = a
    while v <= hi + step * 0.001:
        ticks.append(round(v, 6))
        v += step
    if ticks[-1] < hi:
        ticks.append(ticks[-1] + step)
    return ticks


def equity_series(df: pd.DataFrame, start_cash: float, created: str) -> pd.Series:
    """Account value at the end of each day, counting settled bets (open bets at cost)."""
    d0 = datetime.fromisoformat(created).date()
    today = datetime.now(timezone.utc).date()
    s = df[df["status"].isin(["won", "lost", "void"])].copy()
    s["pnl"] = pd.to_numeric(s["pnl"], errors="coerce").fillna(0)
    s["d"] = pd.to_datetime(s["settled_at"], utc=True).dt.date
    daily = s.groupby("d")["pnl"].sum()
    days = [d0 + timedelta(days=i) for i in range((today - d0).days + 1)]
    vals, acc = [], start_cash
    for d in days:
        acc += daily.get(d, 0.0)
        vals.append(acc)
    return pd.Series(vals, index=days)


def equity_svg(eq: pd.Series, start_cash: float, n_settled: int) -> str:
    H, L, R, T, B = 300, 52, 16, 62, 252
    last = eq.iloc[-1]
    ret = last / start_cash - 1
    title = f'<text class="t" x="16" y="24">账户价值（已结算）</text>'
    sub = (f'<text class="s" x="16" y="42">${last:,.2f}  ·  {ret:+.2%}  ·  起始 ${start_cash:,.0f}'
           f'  ·  已结算 {n_settled} 注</text>')
    lo, hi = min(eq.min(), start_cash), max(eq.max(), start_cash)
    pad = max((hi - lo) * 0.1, start_cash * 0.005)
    ticks = _nice(lo - pad, hi + pad)
    y0, y1 = ticks[0], ticks[-1]
    n = len(eq)
    X = lambda i: L + (W - L - R) * (i / max(n - 1, 1))
    Y = lambda v: B - (B - T) * ((v - y0) / (y1 - y0))
    g = []
    for t in ticks:
        g.append(f'<line x1="{L}" x2="{W-R}" y1="{Y(t):.1f}" y2="{Y(t):.1f}" stroke="{GRID}" stroke-width="1"/>'
                 f'<text class="a" x="{L-6}" y="{Y(t)+3:.1f}" text-anchor="end">${t:,.0f}</text>')
    g.append(f'<line x1="{L}" x2="{W-R}" y1="{Y(start_cash):.1f}" y2="{Y(start_cash):.1f}" stroke="{BASE}" '
             f'stroke-width="1" stroke-dasharray="3 3"/>')
    # x labels: first, middle, last
    for i in sorted({0, (n - 1) // 2, n - 1}):
        g.append(f'<text class="a" x="{X(i):.1f}" y="{B+16}" text-anchor="middle">{eq.index[i]:%m-%d}</text>')
    pts = " ".join(f"{X(i):.1f},{Y(v):.1f}" for i, v in enumerate(eq.values))
    color = BLUE if last >= start_cash else RED
    if n > 1:
        g.append(f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="2" '
                 f'stroke-linejoin="round" stroke-linecap="round"/>')
    g.append(f'<circle cx="{X(n-1):.1f}" cy="{Y(last):.1f}" r="4" fill="{color}" stroke="#fff" stroke-width="2"/>')
    note = "虚线 = 起始资金。未结算的注按成本计。" if n_settled else "还没有已结算的注——注在市场结束后结算。"
    g.append(f'<text class="a" x="16" y="{H-12}">{note}</text>')
    return _svg(H, title + sub + "".join(g))


def bars_svg(tbl: pd.DataFrame, title: str, subtitle: str) -> str:
    """Horizontal diverging bars of ROI per row. tbl index = label, cols n, roi."""
    rows = tbl.sort_values("roi", ascending=False)
    row_h, T, L, R = 26, 58, 92, 96
    H = T + row_h * max(len(rows), 1) + 34
    m = max(rows["roi"].abs().max() if len(rows) else 0.1, 0.05)
    zero = L + (W - L - R) / 2
    half = (W - L - R) / 2
    g = [f'<text class="t" x="16" y="24">{html.escape(title)}</text>',
         f'<text class="s" x="16" y="42">{html.escape(subtitle)}</text>',
         f'<line x1="{zero}" x2="{zero}" y1="{T-6}" y2="{T + row_h*len(rows)}" stroke="{BASE}" stroke-width="1"/>']
    for k, (lab, r) in enumerate(rows.iterrows()):
        y = T + k * row_h
        w = abs(r["roi"]) / m * half
        x = zero if r["roi"] >= 0 else zero - w
        c = BLUE if r["roi"] >= 0 else RED
        op = "1" if r["n"] >= 30 else "0.45"
        g.append(f'<text class="l" x="{L-8}" y="{y+13}" text-anchor="end">{html.escape(str(lab))}</text>')
        g.append(f'<rect x="{x:.1f}" y="{y+3}" width="{max(w,1):.1f}" height="14" rx="3" fill="{c}" opacity="{op}"/>')
        g.append(f'<text class="a" x="{W-R+8}" y="{y+13}">{r["roi"]:+.1%} · n={int(r["n"])}</text>')
    g.append(f'<text class="a" x="16" y="{H-12}">浅色 = 少于 30 注，基本是噪音。收益率 = 盈亏 ÷ 下注额。</text>')
    return _svg(H, "".join(g))


def _render(svg: str, out: Path):
    tmp = out.with_suffix(".html")
    tmp.write_text(f'<!doctype html><meta charset="utf-8">{svg}')
    js = Path(__file__).with_name("render.js")
    subprocess.run(["node", str(js), str(tmp), str(out)], check=True)
    tmp.unlink()


def make_charts(df: pd.DataFrame, acc: dict, root: Path) -> list[Path]:
    out = root / "paper" / "charts"
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).date().isoformat()
    s = df[df["status"].isin(["won", "lost", "void"])].copy()
    for c in ("pnl", "stake"):
        s[c] = pd.to_numeric(s[c], errors="coerce").fillna(0)
    eq = equity_series(df, acc["start_cash"], acc["created"])
    files = []
    f1 = out / f"{stamp}-equity.png"
    _render(equity_svg(eq, acc["start_cash"], len(s)), f1)
    files.append(f1)
    if not s.empty:
        g = s.groupby("top").agg(n=("pnl", "size"), pnl=("pnl", "sum"), stake=("stake", "sum"))
        g["roi"] = g["pnl"] / g["stake"]
        f2 = out / f"{stamp}-by-category.png"
        _render(bars_svg(g, "各板块收益率（已结算）", f"截至 {stamp} · 所有策略合并"), f2)
        files.append(f2)
        g = s.groupby("strategy").agg(n=("pnl", "size"), pnl=("pnl", "sum"), stake=("stake", "sum"))
        g["roi"] = g["pnl"] / g["stake"]
        f3 = out / f"{stamp}-by-strategy.png"
        _render(bars_svg(g, "各策略收益率（已结算）", f"截至 {stamp} · 所有板块合并"), f3)
        files.append(f3)
    for f in files:  # stable names for the README / latest view
        (out / ("latest-" + f.name.split("-", 3)[-1])).write_bytes(f.read_bytes())
    return files
