"""Journal analytics: how you are really trading. Reads journal/analytics.py (read-only)."""
import sys
from datetime import date
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from journal import analytics as an  # noqa: E402
from journal import store  # noqa: E402
from dashboard import ui  # noqa: E402

ui.setup("Journal Analytics", "📈")


ui.header("Analytics", "What your closed trades say about how you trade")

f = st.columns([1, 1, 2, 2])
start = f[0].date_input("From", value=date.today().replace(month=1, day=1), max_value=date.today())
end = f[1].date_input("To", value=date.today(), max_value=date.today())
seg = f[2].segmented_control("Segment", ["All", "Equity", "F&O"], default="All", key="an_seg")
sty = f[3].segmented_control("Style", ["All", "Intraday", "Swing"], default="All", key="an_sty")
seg_key = {"Equity": "EQ", "F&O": "FNO"}.get(seg or "All", "ALL")
sty_key = {"Intraday": "INTRADAY", "Swing": "SWING"}.get(sty or "All", "ALL")

full = an.load(start, end)
if full.empty:
    ui.empty_state("No closed trades in this range yet.<br>Log trades in the journal, then come back.")
    st.stop()
df = an.subset(full, seg_key, sty_key)
view = " · ".join(x for x in [seg if seg and seg != "All" else "", sty if sty and sty != "All" else ""] if x) or "All trades"
if df.empty:
    ui.empty_state(f"No closed <b>{view}</b> trades in this range.")
    st.stop()

# ---- 0. segment comparison (always the whole range, so the buckets can be compared)
cmp_ = an.compare(full)
if len(cmp_) >= 2:  # at least one bucket besides "All"
    ui.section("Equity vs F&O, intraday vs swing", "side by side, whole date range")
    show = cmp_.reset_index().rename(columns={"index": "Segment"})
    # n/a when gross P&L <= 0; a text column, because the grid shows a missing number as "None"
    show["Charges % of gross"] = show["Charges % of gross"].map(lambda v: "–" if v != v else f"{v:.1f}")
    st.dataframe(ui.style_pnl(show, ["Net P&L", "Expectancy", "Max drawdown"], decimals={
        "Trades": 0, "Win rate %": 0, "Profit factor": 2, "Avg win": 0, "Avg loss": 0, "Charges": 0}),
        hide_index=True, width="stretch")
    # graphical scorecard: one chart per metric, same bucket colours everywhere
    ui.section("Which segment is working for you?", "net result, quality of edge and growth, whole date range")
    vd = an.verdict(cmp_)
    if not vd:
        st.info("Not enough data to compare yet: the verdict needs at least two segments with 5+ closed trades each "
                "(equity / F&O, intraday / swing).", icon="ℹ️")
    else:
        st.info(f"**Best edge: {vd['best']}**, about {ui.inr(vd['best_exp'], signed=True)} per trade "
                f"({ui.inr(vd['best_net'], signed=True)} net). **Weakest: {vd['worst']}** at "
                f"{ui.inr(vd['worst_exp'], signed=True)} per trade. Only buckets with {vd['min_trades']}+ "
                "trades are ranked; small samples mislead.", icon="🏁")
    sc = cmp_.drop(index="All", errors="ignore").reset_index().rename(columns={"index": "Bucket"})
    r1 = st.columns(2, gap="medium")
    with r1[0]:
        ui.show(ui.bar_signed(sc[["Bucket", "Net P&L"]].rename(columns={"Bucket": "Segment"}), "Segment", "Net P&L",
                              height=190, value_title="Net P&L").properties(
            title=ui.alt.TitleParams("Net P&L after charges", color=ui.MUTED, fontSize=12, anchor="start",
                                     fontWeight=500)))
    with r1[1]:
        ui.show(ui.bucket_bars(sc, "Expectancy", ref=0, title="Expectancy: average ₹ per trade"))
    r2 = st.columns(3, gap="medium")
    with r2[0]:
        ui.show(ui.bucket_bars(sc, "Win rate %", fmt=".0f", ref=50, title="Win rate % (dashed = 50%)"))
    with r2[1]:
        ui.show(ui.bucket_bars(sc, "Profit factor", fmt=".2f", ref=1, title="Profit factor (dashed = 1, break-even)"))
    with r2[2]:
        ui.show(ui.bucket_bars(sc, "Max drawdown", title="Max drawdown (₹, closer to 0 is better)"))
    curves = an.bucket_curves(full)
    if curves["Bucket"].nunique() > 1:
        st.caption("Cumulative net P&L by bucket")
        ui.show(ui.bucket_equity_chart(curves))
    st.caption("The sections below follow the Segment / Style filter above.")

k = an.kpis(df)


def num(v, p="{:.2f}"):
    return "–" if v is None or v != v else p.format(v)


gross = df["gross_pnl"].sum()
costs = gross - k["net_pnl"]
pct_of_gross = f" ({k['net_pnl'] / gross * 100:.0f}% of gross kept)" if gross > 0 else ""

# ---- 1. hero + KPI grid --------------------------------------------------------------------------
hero_col, kpi_col = st.columns([4, 8], gap="medium")
with hero_col:
    ui.hero(f"Net P&L after taxes & charges · {view}", ui.inr(k["net_pnl"], signed=True), "",
            f"{k['trades']} closed trades · {k['win_rate']:.0f}% won<br>"
            f"Gross {ui.inr(gross, signed=True)} − charges {ui.inr(costs)}")
with kpi_col:
    a = st.columns(4)
    a[0].metric("Win rate", num(k["win_rate"], "{:.0f}%"))
    a[1].metric("Profit factor", num(k["profit_factor"]), help="Gross profit / gross loss. Above 1 = profitable.")
    a[2].metric("Expectancy / trade", ui.inr(k["expectancy"], signed=True), help="Average ₹ you make per trade.")
    a[3].metric("Avg R", num(k["avg_r"]), help="Needs a stop-loss on the trade. 1R = the amount you risked.")
    b = st.columns(4)
    b[0].metric("Avg win", ui.inr(k["avg_win"]))
    b[1].metric("Avg loss", ui.inr(-k["avg_loss"]) if k["avg_loss"] else "₹0")
    b[2].metric("Max drawdown", ui.inr(k["max_drawdown"], signed=True))
    b[3].metric("Payoff ratio", num(k["payoff_ratio"]), help="Average win / average loss.")
st.caption(f"Streaks {k['max_win_streak']} wins / {k['max_loss_streak']} losses · "
           f"stop-loss set on {k['stop_loss_used_pct']:.0f}% of trades · average holding {k['avg_holding_days']:.1f} day(s).")

# ---- 2. equity curve -----------------------------------------------------------------------------
ui.section("Equity curve", "cumulative net P&L")
ec = an.equity_curve(df)
ui.show(ui.equity_chart(ec))
with st.expander("Drawdown (distance below your best equity so far)"):
    ui.show(ui.drawdown_chart(ec))

# ---- 3. taxes & charges --------------------------------------------------------------------------
ui.section("Taxes & charges", "from your contract notes")
c = st.columns(4)
c[0].metric("Gross P&L", ui.inr(gross, signed=True))
c[1].metric("Taxes & charges" + (f" · {costs / gross * 100:.1f}% of gross" if gross > 0 and costs else ""),
            ui.inr(-costs, signed=True) if costs else "₹0")
c[2].metric("Net P&L", ui.inr(k["net_pnl"], signed=True))
c[3].metric("Charges per trade", ui.inr(costs / k["trades"]))
ch = store.charges_breakdown(start, end, df["id"].tolist())
if any(ch.values()):
    names = {"brokerage": "Brokerage", "exchange": "Exchange fees", "clearing": "Clearing", "gst": "GST",
             "stt": "STT", "sebi": "SEBI fees", "stamp": "Stamp duty"}
    cdf = pd.DataFrame([{"Charge": names[k_], "Amount": v} for k_, v in ch.items() if v]).sort_values(
        "Amount", ascending=False)
    ui.show(ui.bar_plain(cdf, "Charge", "Amount", height=40 + 34 * len(cdf), value_title="₹", fmt=",.0f"))
else:
    st.caption("No contract-note charges imported yet - upload them in the journal's *Contract notes* tab.")

# ---- 4. trading psychology: what your habits do to your results -----------------------------------
ui.section("Trading psychology", "what your habits are doing to your results")
if len(df) < 8:
    st.info(f"Behaviour patterns need more data: {len(df)} closed trade(s) so far, about 20+ give a reliable read. "
            "Tag emotions, setups and mistakes on every trade so these charts have something to work with.", icon="🧠")
notes = an.coach_notes(df, k)
if notes:
    cols = st.columns(2, gap="medium")
    for i, n_ in enumerate(notes[:8]):
        with cols[i % 2]:
            ui.coach_card(n_["level"], n_["title"], n_["body"], n_["action"])
    st.caption("Each finding needs 3+ trades on both sides of the comparison. Patterns, not predictions. Not advice.")

sc_ = an.behaviour_scorecard(df, k)
b_ = st.columns(5)
b_[0].metric("Stop-loss used", f"{sc_['stop_loss_pct']:.0f}%", help="Share of trades with a stop-loss logged.")
b_[1].metric("Mistake-free trades", "–" if sc_["mistake_free_pct"] is None else f"{sc_['mistake_free_pct']:.0f}%",
             help="Share of trades with no mistake tag. Only meaningful if you tag mistakes honestly.")
b_[2].metric("Avg execution rating", "–" if sc_["avg_rating"] is None else f"{sc_['avg_rating']:.1f} / 5")
b_[3].metric("Most trades in a day", "–" if sc_["max_trades_day"] is None else sc_["max_trades_day"])
b_[4].metric("Longest losing streak", sc_["loss_streak"])

emo = an.by_tag(df, "emotion")
mis = an.by_tag(df, "mistake")
r1 = st.columns(2, gap="medium")
with r1[0]:
    if len(emo) >= 2:
        ui.show(ui.emotion_bubbles(emo, "Emotion map: win rate vs average ₹ per trade (bubble = trade count)"))
    else:
        ui.empty_state("Tag at least two different emotions to see your emotion map.")
with r1[1]:
    if not mis.empty:
        m_ = mis.reset_index().rename(columns={mis.index.name or "index": "Mistake"})
        ui.show(ui.signed_bars(m_, "Mistake", "Net P&L", "What each mistake has cost (net P&L of trades carrying it)",
                               height=max(200, 60 + 36 * len(m_))))
    else:
        ui.empty_state("No mistakes tagged yet. Tag them honestly: this is where the money leaks.")

r2 = st.columns(3, gap="medium")
sq = an.sequence_effect(df)
ot = an.overtrading(df)
sl = an.stop_loss_effect(df)
with r2[0]:
    if not sq.empty:
        ui.show(ui.signed_bars(sq.rename_axis("When").reset_index(), "When", "Avg P&L",
                               "Average P&L: after a win vs after a loss (tilt)", height=200))
    else:
        ui.empty_state("Needs a few more trades in sequence.")
with r2[1]:
    if not ot.empty:
        ui.show(ui.signed_bars(ot.rename_axis("Per day").reset_index(), "Per day", "Avg day P&L",
                               "Average day P&L by trades taken that day", height=200))
    else:
        ui.empty_state("Needs days with different trade counts.")
with r2[2]:
    if not sl.empty:
        ui.show(ui.signed_bars(sl.rename_axis("Risk control").reset_index(), "Risk control", "Avg P&L",
                               "Average P&L: with vs without a stop-loss", height=200))
    else:
        ui.empty_state("Needs trades both with and without a stop-loss.")

r3 = st.columns(3, gap="medium")
rt, hs = an.rating_effect(df), an.holding_split(df)
with r3[0]:
    if not rt.empty:
        ui.show(ui.signed_bars(rt.rename_axis("Rating").reset_index(), "Rating", "Avg P&L",
                               "Average P&L by your execution rating", height=220))
    else:
        ui.empty_state("Vary your execution rating (1-5) to see if discipline pays.")
with r3[1]:
    if not hs.empty:
        ui.show(ui._titled(ui.bar_plain(hs.rename_axis("Trades").reset_index(), "Trades", "Avg holding (days)",
                                        height=220, value_title="days", fmt=".1f"),
                           "Average holding days: winners vs losers (losers longer = disposition effect)"))
    else:
        ui.empty_state("Needs winners and losers held for different lengths of time.")
with r3[2]:
    dist = an.pnl_distribution(df)
    if not dist.empty:
        ui.show(ui.pnl_histogram(dist, "How your trade results are distributed"))
    else:
        ui.empty_state("Needs 8+ closed trades.")

cal = an.calendar_frame(df)
if not cal.empty:
    ui.show(ui.pnl_calendar(cal, "Daily P&L calendar (each box is a trading day)"))

# ---- 5. slice and dice ---------------------------------------------------------------------------
ui.section("Slice and dice", "net P&L by …")
names = ["Setup", "Emotion", "Mistakes", "Symbol", "Weekday", "Product"]
tables = [("setup", an.by_tag(df, "setup")), ("emotion", an.by_tag(df, "emotion")),
          ("mistake", an.by_tag(df, "mistake")), ("symbol", an.by_column(df, "symbol")),
          ("weekday", an.by_weekday(df)), ("product", an.by_column(df, "product"))]
if (df["segment"] == "FNO").any():  # F&O-only cuts
    names += ["Days to expiry", "Strategy"]
    tables += [("dte", an.by_dte(df)), ("strategy", an.by_strategy(df))]
tabs = st.tabs(names)
for tab, (name, t) in zip(tabs, tables):
    with tab:
        if t.empty:
            ui.empty_state(f"No {name} data yet - tag your trades to see this.")
        else:
            d = t.reset_index().rename(columns={t.index.name or "index": name.title()})
            ui.show(ui.bar_signed(d[[name.title(), "Net P&L"]], name.title(), "Net P&L",
                                  height=max(160, 44 + 32 * len(d)), value_title="Net P&L"))
            st.dataframe(ui.style_pnl(d, ["Net P&L", "Avg P&L"]).format({"Win rate %": "{:.0f}%"}),
                         hide_index=True, width="stretch")
cost = an.mistake_cost(df)
if cost is not None:
    st.caption(f"Trades tagged with a mistake: net {ui.inr(cost, signed=True)} in total. "
               "Compare with your untagged trades.")
st.caption("Based on closed trades only. A tag on several trades counts under each tag. Not advice.")
