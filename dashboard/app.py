"""Simple holdings dashboard (read-only). Run:  streamlit run dashboard/app.py"""
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.kite_client import get_kite  # noqa: E402

st.set_page_config(page_title="My Holdings", layout="wide")
st.title("My Holdings")


@st.cache_data(ttl=60)
def load_holdings() -> pd.DataFrame:
    h = pd.DataFrame(get_kite().holdings())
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
except SystemExit as e:  # no token for today
    st.error(f"{e}")
    st.stop()
except Exception as e:
    st.error(f"Could not fetch holdings: {e}")
    st.stop()

inv, val = df["Invested"].sum(), df["Value"].sum()
pnl, day = val - inv, df["Day P&L"].sum()
pledged_val = (df["Pledged"] * df["LTP"]).sum()

c = st.columns(5)
c[0].metric("Invested", f"₹{inv:,.0f}")
c[1].metric("Current value", f"₹{val:,.0f}")
c[2].metric("Total P&L", f"₹{pnl:,.0f}", f"{pnl / inv * 100:.1f}%")
c[3].metric("Today", f"₹{day:,.0f}", f"{day / val * 100:.2f}%")
c[4].metric("Pledged", f"₹{pledged_val:,.0f}", f"{pledged_val / val * 100:.0f}% of value", delta_color="off")

top = df.sort_values("Value", ascending=False).iloc[0]
if top["Weight %"] > 25:
    st.warning(f"Concentration: {top['Symbol']} is {top['Weight %']}% of your portfolio.")

left, right = st.columns(2)
with left:
    st.subheader("Weight by stock (top 10, %)")
    st.bar_chart(df.nlargest(10, "Value").set_index("Symbol")["Weight %"])
with right:
    st.subheader("P&L by stock (₹)")
    st.bar_chart(df.sort_values("P&L", ascending=False).set_index("Symbol")["P&L"])

st.subheader("All holdings")
cols = ["Symbol", "Free", "Pledged", "Avg Price", "LTP", "Invested", "Value",
        "P&L", "P&L %", "Day P&L", "Weight %"]
st.dataframe(
    df.sort_values("Value", ascending=False)[cols],
    hide_index=True, width="stretch",
    column_config={k: st.column_config.NumberColumn(format="%.0f")
                   for k in ["Invested", "Value", "P&L", "Day P&L"]},
)
st.subheader("Losing positions")
losers = df[df["P&L"] < 0].sort_values("P&L").copy()
if losers.empty:
    st.success("No losing holdings right now.")
else:
    loss = -losers["P&L"].sum()
    pl_val = (losers["Pledged"] * losers["LTP"]).sum()
    m = st.columns(4)
    m[0].metric("Losing stocks", len(losers))
    m[1].metric("Total unrealised loss", f"₹{loss:,.0f}", f"{loss / val * 100:.1f}% of portfolio", delta_color="off")
    m[2].metric("Needs to recover to break even", f"{(losers['Invested'].sum() / losers['Value'].sum() - 1) * 100:.0f}%")
    m[3].metric("Est. tax saved if booked", f"₹{loss * 0.125:,.0f} – ₹{loss * 0.20:,.0f}",
                help="Offsetting gains: 12.5% if long-term, 20% if short-term (old/new rates may change). "
                     "Kite doesn't give buy dates, so a range is shown. Excludes charges and surcharge.")
    losers["Recover %"] = ((losers["Invested"] / losers["Value"] - 1) * 100).round(0)
    losers["Pledged?"] = losers["Pledged"].apply(lambda q: "Yes" if q > 0 else "No")
    losers["Note"] = losers.apply(
        lambda r: "Tiny position (< ₹2,000)" if r["Value"] < 2000
        else ("Pledged - unpledge before selling" if r["Pledged"] > 0 else ""), axis=1)
    st.dataframe(
        losers[["Symbol", "Qty", "Avg Price", "LTP", "Invested", "Value", "P&L", "P&L %",
                "Recover %", "Pledged?", "Note"]],
        hide_index=True, width="stretch",
        column_config={k: st.column_config.NumberColumn(format="%.0f")
                       for k in ["Invested", "Value", "P&L", "Recover %"]},
    )
    st.caption("'Recover %' = gain needed to get back to your average price. "
               "Informational only, not advice. Check each company's current situation before selling.")

st.caption("Data from Kite, cached 60s. Unrealised P&L vs your average price; excludes tax and charges.")
if st.button("Refresh now"):
    load_holdings.clear()
    st.rerun()
