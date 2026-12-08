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


# =====================================================================================================
# Behavioural analytics ("trading psychology"): what your habits do to your results.
# Every function is pure (DataFrame in, small frame / dict out) and returns empty when there is not
# enough data, so the page never draws a chart from one or two trades.
# =====================================================================================================
MIN_N = 3  # smallest group that is allowed to produce a statement


def _stats(g: pd.DataFrame) -> dict:
    n = g["net_pnl"]
    return {"Trades": len(n), "Avg P&L": float(n.mean()), "Net P&L": float(n.sum()),
            "Win rate %": float((n > 0).mean() * 100)}


def mistake_split(df: pd.DataFrame) -> pd.DataFrame:
    """Clean trades vs trades carrying a mistake tag."""
    if df.empty or "mistakes" not in df:
        return pd.DataFrame()
    flagged = df["mistakes"].notna()
    rows = {}
    if (~flagged).any():
        rows["Clean (no mistake)"] = _stats(df[~flagged])
    if flagged.any():
        rows["With a mistake"] = _stats(df[flagged])
    return pd.DataFrame(rows).T if len(rows) == 2 else pd.DataFrame()


def sequence_effect(df: pd.DataFrame) -> pd.DataFrame:
    """How you trade right after a win, a loss, or a run of losses (tilt / revenge trading check)."""
    if len(df) < 2:
        return pd.DataFrame()
    d = df.sort_values(["close_date", "id"])
    n = d["net_pnl"].to_numpy()
    cats, run = [], 0
    for i, v in enumerate(n):
        if i == 0:
            cats.append(None)
        else:
            cats.append("After 2+ losses" if run >= 2 else "After a loss" if n[i - 1] < 0 else "After a win")
        run = run + 1 if v < 0 else 0
    d = d.assign(_c=cats).dropna(subset=["_c"])
    order = ["After a win", "After a loss", "After 2+ losses"]
    rows = {c: _stats(d[d["_c"] == c]) for c in order if (d["_c"] == c).any()}
    return pd.DataFrame(rows).T if len(rows) >= 2 else pd.DataFrame()


def daily_activity(df: pd.DataFrame) -> pd.DataFrame:
    """Per trading day: number of trades and the day's net P&L (by trade date)."""
    if df.empty:
        return pd.DataFrame()
    g = df.groupby(df["trade_date"].dt.normalize())["net_pnl"]
    return pd.DataFrame({"Trades": g.size(), "Day P&L": g.sum()})


def overtrading(df: pd.DataFrame) -> pd.DataFrame:
    """Average day P&L by how many trades you took that day."""
    d = daily_activity(df)
    if d.empty:
        return d
    lab = pd.cut(d["Trades"], [0, 1, 2, 4, 10_000], labels=["1 trade", "2 trades", "3-4 trades", "5+ trades"])
    out = d.groupby(lab, observed=True)["Day P&L"].agg(Days="size", **{"Avg day P&L": "mean"})
    return out if len(out) >= 2 else pd.DataFrame()


def stop_loss_effect(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty or "stop_loss" not in df:
        return pd.DataFrame()
    has = df["stop_loss"].notna()
    rows = {}
    for name, mask in (("Stop-loss set", has), ("No stop-loss", ~has)):
        if mask.any():
            rows[name] = _stats(df[mask])
    return pd.DataFrame(rows).T if len(rows) == 2 else pd.DataFrame()


def rating_effect(df: pd.DataFrame) -> pd.DataFrame:
    """Average P&L by your own execution rating (1 = poor, 5 = followed the plan)."""
    if df.empty or "rating" not in df or df["rating"].nunique() < 2:
        return pd.DataFrame()
    g = df.groupby("rating")["net_pnl"].agg(Trades="size", **{"Avg P&L": "mean"})
    g.index = [f"{int(i)} / 5" for i in g.index]
    return g


def holding_split(df: pd.DataFrame) -> pd.DataFrame:
    """Do you sit on losers longer than winners (disposition effect)? Needs trades held over several days."""
    if df.empty or df["holding_days"].nunique() < 2:
        return pd.DataFrame()
    w, l = df[df["net_pnl"] > 0], df[df["net_pnl"] < 0]
    if len(w) < MIN_N or len(l) < MIN_N:
        return pd.DataFrame()
    return pd.DataFrame({"Avg holding (days)": {"Winners": w["holding_days"].mean(), "Losers": l["holding_days"].mean()}})


def pnl_distribution(df: pd.DataFrame) -> pd.DataFrame:
    return df[["net_pnl"]].assign(Result=lambda d: d["net_pnl"].map(lambda v: "Gain" if v > 0 else "Loss")) \
        if len(df) >= 8 else pd.DataFrame()


def calendar_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Day P&L laid out as week x weekday for a heatmap."""
    d = daily_activity(df)
    if len(d) < 5:
        return pd.DataFrame()
    d = d.reset_index().rename(columns={"trade_date": "Date"})
    d["Week"] = d["Date"] - pd.to_timedelta(d["Date"].dt.day_of_week, unit="D")
    d["Weekday"] = d["Date"].dt.day_name()
    return d


def behaviour_scorecard(df: pd.DataFrame, k: dict) -> dict:
    d = daily_activity(df)
    rated = df["rating"].notna().any() and df["rating"].nunique() > 1
    return {"stop_loss_pct": k["stop_loss_used_pct"],
            "mistake_free_pct": float(df["mistakes"].isna().mean() * 100) if "mistakes" in df else None,
            "avg_rating": float(df["rating"].mean()) if rated else None,
            "max_trades_day": int(d["Trades"].max()) if not d.empty else None,
            "loss_streak": k["max_loss_streak"]}


def coach_notes(df: pd.DataFrame, k: dict) -> list[dict]:
    """Plain-language findings, most important first. Each has level (risk / watch / strength), title, body, action.
    Every rule needs at least MIN_N trades per side, so a couple of lucky or unlucky trades never produce a verdict."""
    out = []

    def add(level, title, body, action=""):
        out.append({"level": level, "title": title, "body": body, "action": action})

    inr = lambda v: f"{'-' if v < 0 else ''}₹{abs(v):,.0f}"  # noqa: E731
    ms = mistake_split(df)
    if not ms.empty and ms["Trades"].min() >= MIN_N:
        clean, bad = ms.loc["Clean (no mistake)"], ms.loc["With a mistake"]
        gap = clean["Avg P&L"] - bad["Avg P&L"]
        if gap > 0:
            add("risk", "Rule-breaking is your most expensive habit",
                f"Trades tagged with a mistake average {inr(bad['Avg P&L'])} against {inr(clean['Avg P&L'])} for clean trades "
                f"- {inr(gap)} lost per trade across {int(bad['Trades'])} trades ({inr(bad['Net P&L'])} in total).",
                "Before each entry, say your setup and stop out loud. Skip the trade if you cannot.")
        else:
            add("strength", "Your tagged mistakes are not what is hurting you",
                f"Trades with a mistake tag average {inr(bad['Avg P&L'])} vs {inr(clean['Avg P&L'])} when clean.",
                "Keep tagging honestly; look at other drivers below.")
    emo = by_tag(df, "emotion")
    emo = emo[emo["Trades"] >= MIN_N] if not emo.empty else emo
    if not emo.empty:
        worst, best = emo["Net P&L"].idxmin(), emo["Avg P&L"].idxmax()
        if emo.loc[worst, "Net P&L"] < 0:
            add("risk", f"Trading while '{worst}' is costing you",
                f"{int(emo.loc[worst, 'Trades'])} trades tagged '{worst}' net {inr(emo.loc[worst, 'Net P&L'])} "
                f"(win rate {emo.loc[worst, 'Win rate %']:.0f}%).",
                f"Make '{worst}' a stop signal: no new trade until it passes (walk away 15 minutes).")
        if best != worst and emo.loc[best, "Avg P&L"] > 0:
            add("strength", f"You trade best when '{best}'",
                f"Average {inr(emo.loc[best, 'Avg P&L'])} per trade over {int(emo.loc[best, 'Trades'])} trades.",
                "Notice what that state feels like before you trade, and trade more when you are in it.")
    sq = sequence_effect(df)
    if not sq.empty and {"After a win", "After a loss"} <= set(sq.index) and sq.loc[["After a win", "After a loss"], "Trades"].min() >= MIN_N + 2:
        a_w, a_l = sq.loc["After a win", "Avg P&L"], sq.loc["After a loss", "Avg P&L"]
        if a_l < a_w and a_l < 0:
            add("risk", "You trade worse right after a loss",
                f"The trade after a loss averages {inr(a_l)}; after a win {inr(a_w)}. Classic tilt / revenge trading.",
                "After any loss: pause, re-check the next setup against your checklist, and halve size for one trade.")
        elif a_l > a_w:
            add("strength", "You stay level after losses",
                f"Trades after a loss average {inr(a_l)}, better than after a win ({inr(a_w)}).", "")
    ot = overtrading(df)
    if not ot.empty and ot["Days"].min() >= 2 and "5+ trades" in ot.index:
        light = ot.drop(index="5+ trades")["Avg day P&L"].max()
        if ot.loc["5+ trades", "Avg day P&L"] < light:
            add("watch", "Busy days pay less",
                f"Days with 5+ trades average {inr(ot.loc['5+ trades', 'Avg day P&L'])}; your best day-type averages {inr(light)}.",
                "Set a daily trade cap just above your best day-type, and stop when you hit it.")
    sl = stop_loss_effect(df)
    if not sl.empty and sl["Trades"].min() >= MIN_N:
        a, b = sl.loc["Stop-loss set", "Avg P&L"], sl.loc["No stop-loss", "Avg P&L"]
        if b < a:
            add("risk", "Trades without a stop-loss do worse",
                f"{int(sl.loc['No stop-loss', 'Trades'])} unprotected trades average {inr(b)} vs {inr(a)} with a stop.",
                "No stop, no trade: enter the stop-loss in the journal before you place the order.")
    if k.get("avg_loss") and k.get("avg_win") is not None:
        if k["avg_loss"] > k["avg_win"] and k["win_rate"] < 60:
            add("risk", "Your losses are bigger than your wins",
                f"Average win {inr(k['avg_win'])} vs average loss {inr(-k['avg_loss'])}, with a {k['win_rate']:.0f}% win rate. "
                "This usually means cutting winners early or holding losers.",
                "Fix the exit, not the entry: set the target at least 1.5x the stop before you enter.")
        elif k["win_rate"] < 40 and k["avg_win"] >= 2 * k["avg_loss"]:
            add("strength", "Low win rate, big winners",
                f"You win {k['win_rate']:.0f}% of the time but your average win is {k['avg_win'] / k['avg_loss']:.1f}x your average loss.",
                "Expect losing streaks. Size so that 6 losses in a row will not shake you.")
    hs = holding_split(df)
    if not hs.empty:
        w, l = hs.loc["Winners", "Avg holding (days)"], hs.loc["Losers", "Avg holding (days)"]
        if l > w + 0.5:
            add("risk", "You hold losers longer than winners",
                f"Losers are held {l:.1f} days on average, winners {w:.1f}. Hoping a loser will come back is the disposition effect.",
                "Write the exit price for being wrong before you enter, and act on it.")
    rt = rating_effect(df)
    if not rt.empty and rt["Trades"].sum() >= 8:
        r = df[["rating", "net_pnl"]].dropna()
        corr = r["rating"].corr(r["net_pnl"]) if r["rating"].nunique() > 1 and r["net_pnl"].nunique() > 1 else None
        if corr is not None and corr >= 0.3:
            add("strength", "Following your plan pays",
                f"Trades you rated higher for execution earn more (correlation {corr:.2f}).", "")
        elif corr is not None and corr <= 0:
            add("watch", "Your execution rating does not predict results",
                f"Correlation between your plan-adherence rating and P&L is {corr:.2f}. Either the ratings are generous "
                "or the plan itself has no edge.", "Rate right after the exit, before you see the P&L.")
    if k.get("max_loss_streak", 0) >= 4:
        add("watch", f"Longest losing streak: {k['max_loss_streak']} trades",
            "Long streaks are where discipline breaks.", "Set a daily max loss; two stops in a row means done for the day.")
    wd = by_weekday(df)
    wd = wd[wd["Trades"] >= MIN_N + 1] if not wd.empty else wd
    if not wd.empty and wd["Net P&L"].min() < 0:
        w_ = wd["Net P&L"].idxmin()
        add("watch", f"{w_} is your weakest day",
            f"{int(wd.loc[w_, 'Trades'])} trades net {inr(wd.loc[w_, 'Net P&L'])}.", "Trade smaller or skip it for a month and compare.")
    order = {"risk": 0, "watch": 1, "strength": 2}
    return sorted(out, key=lambda x: order[x["level"]])
