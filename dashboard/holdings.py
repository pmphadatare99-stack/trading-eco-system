"""Holdings page (read-only). Shown by dashboard/app.py, which owns the navigation."""
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.brand import tab_title  # noqa: E402
from core.kite_client import get_kite  # noqa: E402
from dashboard import ui  # noqa: E402

ui.setup(tab_title("Holdings"))
ui.header("Holdings", "Your Zerodha portfolio · read-only")


@st.cache_data(ttl=60)
def load_holdings() -> pd.DataFrame:
    h = pd.DataFrame(get_kite().holdings())
    if h.empty:
        return h
    h["Free"] = h["quantity"] + h["t1_quantity"]
    h["Pledged"] = h["collateral_quantity"]
    h["Qty"] = h["Free"] + h["Pledged"]
    h["Invested"] = h["Qty"] * h["average_price"]
    h["Value"] = h["Qty"] * h["last_price"]
    h["P&L"] = h["Value"] - h["Invested"]
    h["P&L %"] = (h["P&L"] / h["Invested"] * 100).round(1)
    h["Weight %"] = (h["Value"] / h["Value"].sum() * 100).round(1)
    h["Day P&L"] = h["day_change"] * h["Qty"]
    return h[h["Qty"] > 0].rename(columns={
        "tradingsymbol": "Symbol", "average_price": "Avg Price", "last_price": "LTP"})


try:
    df = load_holdings()
except SystemExit:  # no token for today
    ui.empty_state("🔐 <b>Not logged in to Zerodha today.</b><br>Zerodha sessions expire every day. "
                   "Start the login page (VS Code task <i>0. Login page (browser)</i>), sign in, then refresh.")
    st.stop()
except Exception as e:
    st.error(f"Could not fetch holdings ({type(e).__name__}). If your session expired, log in again.")
    st.stop()

if df.empty or df["Value"].sum() <= 0:
    ui.empty_state("No holdings found in your Zerodha account.")
    st.stop()

inv, val = df["Invested"].sum(), df["Value"].sum()
pnl, day = val - inv, df["Day P&L"].sum()
pledged_val = (df["Pledged"] * df["LTP"]).sum()

# ---- 1. hero + KPI row ---------------------------------------------------------------------------
hero_col, kpi_col = st.columns([5, 7], gap="medium")
with hero_col:
    ui.hero("Current value", ui.inr(val), ui.pnl_chip(day, day / val * 100),
            f"Today's change · {len(df)} holdings")
with kpi_col:
    a = st.columns(2)
    a[0].metric("Invested", ui.inr(inv))
    a[1].metric("Total P&L", ui.inr(pnl, signed=True), f"{pnl / inv * 100:+.1f}%")
    b = st.columns(2)
    b[0].metric("Today", ui.inr(day, signed=True), f"{day / val * 100:+.2f}%")
    b[1].metric(f"Pledged · {pledged_val / val * 100:.0f}% of value", ui.inr(pledged_val))

top = df.sort_values("Value", ascending=False).iloc[0]
if top["Weight %"] > 25:
    st.warning(f"**Concentration:** {top['Symbol']} is {top['Weight %']}% of your portfolio.")

# ---- 2. charts -----------------------------------------------------------------------------------
left, right = st.columns(2, gap="large")
with left:
    ui.section("Weight by stock", "top 10 · % of portfolio")
    ui.show(ui.bar_plain(df.nlargest(10, "Value")[["Symbol", "Weight %"]], "Symbol", "Weight %", 340,
                         value_title="Weight %"))
with right:
    ui.section("P&L by stock", "top 8 gains and top 8 losses · ₹")
    ranked = df.sort_values("P&L", ascending=False)[["Symbol", "P&L"]]
    extremes = pd.concat([ranked.head(8), ranked.tail(8)]).drop_duplicates("Symbol")
    ui.show(ui.bar_signed(extremes, "Symbol", "P&L", 340, horizontal=True, value_title="P&L"))

# ---- 3. all holdings -----------------------------------------------------------------------------
ui.section("All holdings", f"{len(df)} stocks · sorted by value")
cols = ["Symbol", "Free", "Pledged", "Avg Price", "LTP", "Invested", "Value", "P&L", "P&L %", "Day P&L", "Weight %"]
table = df.sort_values("Value", ascending=False)[cols].reset_index(drop=True)
styled = ui.style_pnl(table, ["P&L", "Day P&L"], money=["Invested", "Value"], decimals={"Avg Price": 2, "LTP": 2})
styled = styled.map(lambda v: f"color: {ui.GAIN if v > 0 else ui.LOSS if v < 0 else ui.MUTED}; font-weight: 600",
                    subset=["P&L %"]).format({"P&L %": lambda v: f"{v:+.1f}%".replace("-", "−")}, subset=["P&L %"])
st.dataframe(styled, hide_index=True, width="stretch", height=420, column_config={
    "Weight %": st.column_config.ProgressColumn("Weight", format="%.1f%%", min_value=0, max_value=30),
})

# ---- 4. losing positions -------------------------------------------------------------------------
ui.section("Losing positions", "what's under water, and what it would take to recover")
losers = df[df["P&L"] < 0].sort_values("P&L").copy()
if losers.empty:
    st.success("No losing holdings right now.")
else:
    loss = -losers["P&L"].sum()
    m = st.columns(4)
    m[0].metric("Losing stocks", len(losers))
    m[1].metric(f"Unrealised loss · {loss / val * 100:.1f}% of portfolio", ui.inr(-loss, signed=True))
    m[2].metric("Recovery needed to break even",
                f"{(losers['Invested'].sum() / losers['Value'].sum() - 1) * 100:.0f}%")
    m[3].metric("Est. tax saved if booked", f"{ui.inr(loss * 0.125)} – {ui.inr(loss * 0.20)}",
                help="Offsetting gains: 12.5% if long-term, 20% if short-term (old/new rates may change). "
                     "Kite doesn't give buy dates, so a range is shown. Excludes charges and surcharge.")
    losers["Recover %"] = ((losers["Invested"] / losers["Value"] - 1) * 100).round(0)
    losers["Pledged?"] = losers["Pledged"].apply(lambda q: "Yes" if q > 0 else "No")
    losers["Note"] = losers.apply(
        lambda r: "Tiny position (< ₹2,000)" if r["Value"] < 2000
        else ("Pledged - unpledge before selling" if r["Pledged"] > 0 else ""), axis=1)
    lt = losers[["Symbol", "Qty", "Avg Price", "LTP", "Invested", "Value", "P&L", "P&L %", "Recover %",
                 "Pledged?", "Note"]].reset_index(drop=True)
    lstyle = ui.style_pnl(lt, ["P&L"], money=["Invested", "Value"], decimals={"Avg Price": 2, "LTP": 2})
    lstyle = lstyle.map(lambda v: f"color: {ui.LOSS}; font-weight: 600", subset=["P&L %"]).format(
        {"P&L %": lambda v: f"{v:+.1f}%".replace("-", "−"), "Recover %": lambda v: f"+{v:.0f}%"})
    st.dataframe(lstyle, hide_index=True, width="stretch",
                 column_config={"Note": st.column_config.TextColumn("Note", width="large")})
    st.caption("'Recover %' = gain needed to get back to your average price. "
               "Informational only, not advice. Check each company's current situation before selling.")

st.divider()
foot = st.columns([6, 1])
foot[0].caption("Data from Kite, cached 60 s. Unrealised P&L vs your average price; excludes tax and charges.")
if foot[1].button("Refresh", width="stretch"):
    load_holdings.clear()
    st.rerun()
