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

f = st.columns([1, 1, 4])
start = f[0].date_input("From", value=date.today().replace(month=1, day=1), max_value=date.today())
end = f[1].date_input("To", value=date.today(), max_value=date.today())

df = an.load(start, end)
if df.empty:
    ui.empty_state("No closed trades in this range yet.<br>Log trades in the journal, then come back.")
    st.stop()

k = an.kpis(df)


def num(v, p="{:.2f}"):
    return "–" if v is None or v != v else p.format(v)


gross = df["gross_pnl"].sum()
costs = gross - k["net_pnl"]
pct_of_gross = f" ({k['net_pnl'] / gross * 100:.0f}% of gross kept)" if gross > 0 else ""

# ---- 1. hero + KPI grid --------------------------------------------------------------------------
hero_col, kpi_col = st.columns([4, 8], gap="medium")
with hero_col:
    ui.hero("Net P&L after taxes & charges", ui.inr(k["net_pnl"], signed=True), "",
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
ch = store.charges_breakdown(start, end)
if any(ch.values()):
    names = {"brokerage": "Brokerage", "exchange": "Exchange fees", "clearing": "Clearing", "gst": "GST",
             "stt": "STT", "sebi": "SEBI fees", "stamp": "Stamp duty"}
    cdf = pd.DataFrame([{"Charge": names[k_], "Amount": v} for k_, v in ch.items() if v]).sort_values(
        "Amount", ascending=False)
    ui.show(ui.bar_plain(cdf, "Charge", "Amount", height=40 + 34 * len(cdf), value_title="₹", fmt=",.0f"))
else:
    st.caption("No contract-note charges imported yet - upload them in the journal's *Contract notes* tab.")

# ---- 4. what drives results ----------------------------------------------------------------------
ui.section("What drives your results", "net P&L by …")
tabs = st.tabs(["Setup", "Emotion", "Mistakes", "Symbol", "Weekday", "Product"])
tables = [("setup", an.by_tag(df, "setup")), ("emotion", an.by_tag(df, "emotion")),
          ("mistake", an.by_tag(df, "mistake")), ("symbol", an.by_column(df, "symbol")),
          ("weekday", an.by_weekday(df)), ("product", an.by_column(df, "product"))]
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
