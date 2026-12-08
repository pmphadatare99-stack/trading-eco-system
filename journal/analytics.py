"""Journal analytics (pandas). Reads the v_journal_results view; no writes.

Add new analyses here as small pure functions that take the DataFrame from load(), so they can be
used from Streamlit pages, notebooks or tests alike.
"""
from datetime import date

import pandas as pd

from journal import store

TAG_COLUMNS = {"setup": "setups", "emotion": "emotions", "mistake": "mistakes", "custom": "custom_tags"}
SEGMENT_LABELS = {"EQ": "Equity", "FNO": "F&O"}
STYLE_LABELS = {"INTRADAY": "Intraday", "SWING": "Swing"}
BUCKETS = ["Equity · Intraday", "Equity · Swing", "F&O · Intraday", "F&O · Swing"]
DTE_BUCKETS = ["Expiry day", "1-2 days", "3-7 days", "8+ days"]


def load(start: date | None = None, end: date | None = None, closed_only: bool = True) -> pd.DataFrame:
    rows = store.list_trades(start, end)
    df = pd.DataFrame([dict(r) for r in rows])
    if df.empty:
        return df
    df = df[~df["symbol"].map(store.is_etf)]
    if df.empty:
        return df
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df["close_date"] = pd.to_datetime(df["last_leg"])
    df["weekday"] = df["trade_date"].dt.day_name()
    df["segment_label"] = df["segment"].map(SEGMENT_LABELS)
    df["style_label"] = df["style"].map(STYLE_LABELS)
    df["bucket"] = df["segment_label"] + " · " + df["style_label"]
    df["dte_bucket"] = df["dte"].map(_dte_bucket)
    if closed_only:
        df = df[(df["status"] == "CLOSED") & df["net_pnl"].notna()]
    return df.sort_values(["close_date", "id"]).reset_index(drop=True)


def _dte_bucket(d):
    if d is None or d != d:
        return None
    return DTE_BUCKETS[0] if d <= 0 else DTE_BUCKETS[1] if d <= 2 else DTE_BUCKETS[2] if d <= 7 else DTE_BUCKETS[3]


def subset(df: pd.DataFrame, segment: str = "ALL", style: str = "ALL") -> pd.DataFrame:
    """Rows of one segment (EQ / FNO) and/or style (INTRADAY / SWING); 'ALL' keeps everything."""
    if df.empty:
        return df
    if segment in SEGMENT_LABELS:
        df = df[df["segment"] == segment]
    if style in STYLE_LABELS:
        df = df[df["style"] == style]
    return df.reset_index(drop=True)


def compare(df: pd.DataFrame) -> pd.DataFrame:
    """One row per segment x style bucket (plus All) with the headline stats side by side."""
    if df.empty:
        return pd.DataFrame()
    rows = {}
    for name in BUCKETS + ["All"]:
        part = df if name == "All" else df[df["bucket"] == name]
        if part.empty:
            continue
        k = kpis(part)
        rows[name] = {"Trades": k["trades"], "Net P&L": k["net_pnl"], "Win rate %": k["win_rate"],
                      "Profit factor": k["profit_factor"], "Expectancy": k["expectancy"],
                      "Avg win": k["avg_win"], "Avg loss": k["avg_loss"], "Max drawdown": k["max_drawdown"],
                      "Charges": float(part["charges"].sum()),
                      "Charges % of gross": (part["charges"].sum() / part["gross_pnl"].sum() * 100
                                             if part["gross_pnl"].sum() > 0 else None)}
    return pd.DataFrame(rows).T.apply(pd.to_numeric, errors="coerce")


def kpis(df: pd.DataFrame) -> dict:
    if df.empty:
        return {}
    n = df["net_pnl"]
    wins, losses = n[n > 0], n[n < 0]
    equity = n.cumsum()
    gross_win, gross_loss = wins.sum(), -losses.sum()
    win_rate = len(wins) / len(n)
    avg_win = wins.mean() if len(wins) else 0.0
    avg_loss = -losses.mean() if len(losses) else 0.0
    return {
        "trades": len(n),
        "net_pnl": n.sum(),
        "win_rate": win_rate * 100,
        "avg_win": avg_win,
        "avg_loss": avg_loss,
        "payoff_ratio": (avg_win / avg_loss) if avg_loss else None,
        "profit_factor": (gross_win / gross_loss) if gross_loss else None,
        "expectancy": win_rate * avg_win - (1 - win_rate) * avg_loss,   # average ₹ per trade
        "avg_r": df["r_multiple"].mean() if df["r_multiple"].notna().any() else None,
        "max_drawdown": (equity - equity.cummax().clip(lower=0)).min(),
        "best": n.max(),
        "worst": n.min(),
        "max_win_streak": _streak(n > 0),
        "max_loss_streak": _streak(n < 0),
        "avg_holding_days": df["holding_days"].mean(),
        "stop_loss_used_pct": df["stop_loss"].notna().mean() * 100,
    }


def _streak(flags: pd.Series) -> int:
    best = cur = 0
    for f in flags:
        cur = cur + 1 if f else 0
        best = max(best, cur)
    return best


def bucket_curves(df: pd.DataFrame) -> pd.DataFrame:
    """Cumulative net P&L per bucket by close date: columns Date, Bucket, Equity (long format for charting)."""
    if df.empty:
        return pd.DataFrame(columns=["Date", "Bucket", "Equity"])
    parts = []
    for name in BUCKETS:
        p = df[df["bucket"] == name].sort_values("close_date")
        if p.empty:
            continue
        daily = p.groupby("close_date")["net_pnl"].sum().cumsum()
        parts.append(pd.DataFrame({"Date": daily.index, "Bucket": name, "Equity": daily.values}))
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["Date", "Bucket", "Equity"])


def verdict(cmp_: pd.DataFrame, min_trades: int = 5) -> dict | None:
    """Best / worst bucket by expectancy (₹ per trade), among buckets with enough trades to mean something."""
    b = cmp_.loc[[i for i in cmp_.index if i != "All"]] if not cmp_.empty else cmp_
    b = b[b["Trades"] >= min_trades] if not b.empty else b
    if len(b) < 2:
        return None
    best, worst = b["Expectancy"].idxmax(), b["Expectancy"].idxmin()
    return {"best": best, "worst": worst, "best_exp": float(b.loc[best, "Expectancy"]),
            "worst_exp": float(b.loc[worst, "Expectancy"]), "best_net": float(b.loc[best, "Net P&L"]),
            "min_trades": min_trades}


def equity_curve(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    out = df[["close_date", "net_pnl"]].copy()
    out["Equity"] = out["net_pnl"].cumsum()
    out["Drawdown"] = out["Equity"] - out["Equity"].cummax().clip(lower=0)  # peak counts from a start of 0
    return out.set_index("close_date")[["Equity", "Drawdown"]]


def _group(df: pd.DataFrame, by: str) -> pd.DataFrame:
    g = df.groupby(by)["net_pnl"]
    out = pd.DataFrame({
        "Trades": g.size(),
        "Net P&L": g.sum(),
        "Avg P&L": g.mean(),
        "Win rate %": g.apply(lambda s: (s > 0).mean() * 100),
    })
    return out.sort_values("Net P&L", ascending=False).round(2)


def by_column(df: pd.DataFrame, col: str) -> pd.DataFrame:
    """P&L split by symbol / product / weekday / side etc."""
    return _group(df, col) if not df.empty else pd.DataFrame()


def by_tag(df: pd.DataFrame, kind: str) -> pd.DataFrame:
    """P&L split by tag kind. A trade with several tags counts under each of them."""
    col = TAG_COLUMNS[kind]
    if df.empty or col not in df or df[col].isna().all():
        return pd.DataFrame()
    t = df.dropna(subset=[col]).assign(tag=lambda d: d[col].str.split(", ")).explode("tag")
    return _group(t, "tag")


def by_dte(df: pd.DataFrame) -> pd.DataFrame:
    """F&O only: P&L by days-to-expiry at entry (expiry-day trading behaves very differently)."""
    d = df[df["dte_bucket"].notna()] if not df.empty and "dte_bucket" in df else df
    out = by_column(d, "dte_bucket") if not d.empty else pd.DataFrame()
    return out.reindex([b for b in DTE_BUCKETS if b in out.index]) if not out.empty else out


def by_strategy(df: pd.DataFrame) -> pd.DataFrame:
    d = df[df["strategy"].fillna("") != ""] if not df.empty and "strategy" in df else df
    return by_column(d, "strategy") if not d.empty else pd.DataFrame()


def by_weekday(df: pd.DataFrame) -> pd.DataFrame:
    order = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    out = by_column(df, "weekday")
    return out.reindex([d for d in order if d in out.index]) if not out.empty else out


def mistake_cost(df: pd.DataFrame) -> float | None:
    """Total net P&L of trades that carry at least one mistake tag (what mistakes cost or still earned)."""
    if df.empty or df["mistakes"].isna().all():
        return None
    return float(df.loc[df["mistakes"].notna(), "net_pnl"].sum())
