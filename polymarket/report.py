"""Aggregate trade rows into performance tables (ROI by strategy / category / horizon)."""
from __future__ import annotations

import numpy as np
import pandas as pd


def summarize(df: pd.DataFrame, by: list[str], min_n: int = 1) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame()
    g = df.groupby(by)
    out = pd.DataFrame({
        "n": g.size(),
        "win_rate": g["won"].mean(),
        "avg_price": g["exec_price"].mean(),
        "staked": g["stake"].sum(),
        "pnl": g["pnl"].sum(),
    })
    out["roi"] = out["pnl"] / out["staked"]
    # per-bet return r = pnl/stake; standard error of the mean -> t-stat
    r = df.assign(r=df["pnl"] / df["stake"]).groupby(by)["r"]
    out["roi_se"] = r.std(ddof=1) / np.sqrt(out["n"])
    out["t_stat"] = out["roi"] / out["roi_se"].replace(0, np.nan)
    # all-won / all-lost groups have ~zero spread -> t is meaningless, not huge
    out.loc[(out["win_rate"] <= 0) | (out["win_rate"] >= 1), "t_stat"] = np.nan
    out = out[out["n"] >= min_n].sort_values("roi", ascending=False)
    return out


def fmt(t: pd.DataFrame, top: int | None = None) -> str:
    if t.empty:
        return "_(no data)_\n"
    t = t.head(top) if top else t
    t = t.reset_index()
    cols = list(t.columns)
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for _, row in t.iterrows():
        cells = []
        for c in cols:
            v = row[c]
            if c in ("win_rate", "roi", "roi_se", "avg_price"):
                cells.append("" if pd.isna(v) else (f"{v:+.1%}" if c == "roi" else f"{v:.1%}" if c != "avg_price" else f"{v:.3f}"))
            elif c in ("pnl", "staked"):
                cells.append(f"{v:+.2f}" if c == "pnl" else f"{v:.0f}")
            elif c == "t_stat":
                cells.append("" if pd.isna(v) else f"{v:+.2f}")
            else:
                cells.append(str(v))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"
