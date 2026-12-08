"""Journal analytics (pandas). Reads the v_journal_results view; no writes.

Add new analyses here as small pure functions that take the DataFrame from load(), so they can be
used from Streamlit pages, notebooks or tests alike.
"""
from datetime import date

import pandas as pd

from journal import store

TAG_COLUMNS = {"setup": "setups", "emotion": "emotions", "mistake": "mistakes", "custom": "custom_tags"}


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
    if closed_only:
        df = df[(df["status"] == "CLOSED") & df["net_pnl"].notna()]
    return df.sort_values(["close_date", "id"]).reset_index(drop=True)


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


def by_weekday(df: pd.DataFrame) -> pd.DataFrame:
    order = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    out = by_column(df, "weekday")
    return out.reindex([d for d in order if d in out.index]) if not out.empty else out


def mistake_cost(df: pd.DataFrame) -> float | None:
    """Total net P&L of trades that carry at least one mistake tag (what mistakes cost or still earned)."""
    if df.empty or df["mistakes"].isna().all():
        return None
    return float(df.loc[df["mistakes"].notna(), "net_pnl"].sum())
