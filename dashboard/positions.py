"""Today's positions page (read-only), from Kite positions(). Shown by dashboard/app.py after Holdings."""
import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.brand import tab_title  # noqa: E402
from core.kite_client import get_kite  # noqa: E402
from dashboard import ui  # noqa: E402

ui.setup(tab_title("Positions"))
ui.header("Positions", "Today's open and closed positions · read-only")

FNO = {"NFO", "BFO", "MCX", "CDS"}


@st.cache_data(ttl=15)
def load_positions() -> pd.DataFrame:
    p = pd.DataFrame(get_kite().positions().get("net", []))
    if p.empty:
        return p
    for c in ["quantity", "average_price", "last_price", "pnl", "m2m", "realised", "unrealised",
              "buy_quantity", "sell_quantity", "buy_price", "sell_price", "multiplier"]:
        if c not in p:
            p[c] = 0
        p[c] = pd.to_numeric(p[c], errors="coerce").fillna(0)
    # Kite's own realised/unrealised fields are unreliable (intraday closes often come back as realised = 0 with the
    # whole P&L under unrealised), so split Kite's total `pnl` ourselves: the matched (bought and sold) quantity is
    # booked, the rest is still open.
    mult = p["multiplier"].replace(0, 1)
    matched = p[["buy_quantity", "sell_quantity"]].min(axis=1)
    booked = matched * (p["sell_price"] - p["buy_price"]) * mult
    p["realised"] = booked.where(p["quantity"] != 0, p["pnl"])   # fully closed: all of it is booked
    p["unrealised"] = p["pnl"] - p["realised"]
    p["Segment"] = p["exchange"].map(lambda e: "F&O" if e in FNO else "Equity")
    p["Status"] = p["quantity"].map(lambda q: "Open" if q else "Closed")
    p["Side"] = p["quantity"].map(lambda q: "Long" if q > 0 else "Short" if q < 0 else "–")
    p["Traded qty"] = p[["buy_quantity", "sell_quantity"]].max(axis=1)
    p["Exposure"] = (p["quantity"].abs() * p["last_price"] * p["multiplier"].replace(0, 1))
    return p.rename(columns={"tradingsymbol": "Symbol", "exchange": "Exch", "product": "Product",
                             "quantity": "Qty", "average_price": "Avg", "last_price": "LTP", "pnl": "P&L",
                             "realised": "Realised", "unrealised": "Unrealised", "buy_quantity": "Bought",
                             "sell_quantity": "Sold", "buy_price": "Avg buy", "sell_price": "Avg sell"})


@st.cache_data(ttl=15)
def load_fills() -> list[dict]:
    return get_kite().trades()


@st.cache_data(ttl=3600)
def contract_info(exch: str, sym: str) -> dict | None:
    """Underlying name, type and strike of an F&O contract (Kite instrument list, cached daily in the store)."""
    from journal import store
    i = store._fno_meta(get_kite(), exch, {sym}).get(sym)
    return {k: i.get(k) for k in ("name", "instrument_type", "strike")} if i else None


def position_chart(row):
    from journal import candles
    fno = row["Segment"] == "F&O"
    contract, under = "", row["Symbol"]
    if fno:
        try:
            info = contract_info(row["Exch"], row["Symbol"])
        except Exception:
            info = None
        if not info or not info.get("name"):
            st.info("Could not identify this contract's underlying for a chart.")
            return
        under = str(info["name"]).upper().replace(" ", "")
        kind = info.get("instrument_type") or ""
        contract = f"{kind} {info['strike']:g}" if kind in ("CE", "PE") and info.get("strike") else kind
    try:
        ysym = candles.yahoo_symbol(under, "BSE" if row["Exch"] in ("BSE", "BFO") else "NSE")
    except ValueError:
        st.info("No chart for this symbol.")
        return
    try:
        f = candles.fills_from_kite(load_fills(), row["Symbol"], contract)
    except Exception:
        f = candles.fills_from_kite([], row["Symbol"])
    day = date.today()
    try:
        c = ui.candles_cached(ysym, day, day + timedelta(days=1), "5m")
    except ui.NoCandles:
        st.info(f"Yahoo Finance returned no 5-minute candles for {ysym} today. It may be busy, try Refresh in a minute.")
        return
    except Exception as ex:
        st.warning(f"Could not fetch candles from Yahoo Finance ({type(ex).__name__}).")
        return
    c = candles.crop(c, f, intraday=True)
    what = f"{under} (underlying of {row['Symbol']})" if fno else row["Symbol"]
    ui.show(ui.candle_chart(c, f, True, on_price=not fno, title=f"{what} · 5-minute candles today · Yahoo Finance"))
    s_ = candles.execution_stats(c, f)
    if s_ and ("buy_pos" in s_ or "sell_pos" in s_):
        parts = [f"bought at {s_['buy_pos']:.0f}%" if "buy_pos" in s_ else "", f"sold at {s_['sell_pos']:.0f}%" if "sell_pos" in s_ else ""]
        st.caption(f"Where you traded in the range shown (low {s_['low']:,.2f} = 0%, high {s_['high']:,.2f} = 100%): "
                   + ", ".join(p for p in parts if p) + ".")
    if fno:
        st.caption("Yahoo has no option/futures contracts: this is the underlying. Dashed lines mark your fill times; "
                   "hover them for the contract and premium.")
    st.caption("Candles may lag the live market by a few minutes.")


try:
    df = load_positions()
except SystemExit:  # no token for today
    ui.empty_state("🔐 <b>Not logged in to Zerodha today.</b><br>Log in again, then refresh.")
    st.stop()
except Exception as e:
    st.error(f"Could not fetch positions ({type(e).__name__}). If your session expired, log in again.")
    st.stop()


def refresh_footer():
    st.divider()
    foot = st.columns([6, 1])
    foot[0].caption("Positions and fills from Kite, cached 15 s; candles from Yahoo Finance, cached 1 h. P&L is Kite's figure before taxes and charges. "
                    "To journal these trades, use **Import today's trades from Kite** in the Trade journal.")
    if foot[1].button("Refresh", width="stretch"):
        load_positions.clear()
        load_fills.clear()
        ui.candles_cached.clear()
        st.rerun()


if df.empty:
    ui.empty_state("No positions today.")
    refresh_footer()
    st.stop()

opn, cls = df[df["Status"] == "Open"], df[df["Status"] == "Closed"]
total = df["P&L"].sum()

# ---- 1. hero + KPI row ---------------------------------------------------------------------------
hero_col, kpi_col = st.columns([5, 7], gap="medium")
with hero_col:
    wins = int((cls["P&L"] > 0).sum())
    ui.hero("Today's P&L (before charges)", ui.inr(total, signed=True), ui.pnl_chip(total),
            f"{len(df)} position(s) · {len(opn)} open · {len(cls)} closed"
            + (f"<br>{wins} of {len(cls)} closed positions in profit" if len(cls) else ""))
with kpi_col:
    a = st.columns(2)
    a[0].metric("Realised", ui.inr(df["Realised"].sum(), signed=True), help="Booked on closed quantity.")
    a[1].metric("Unrealised (open)", ui.inr(df["Unrealised"].sum(), signed=True), help="Mark-to-market on open quantity.")
    b = st.columns(2)
    b[0].metric("Open exposure", ui.inr(opn["Exposure"].sum()), help="Open quantity x last price.")
    seg = df.groupby("Segment")["P&L"].sum()
    b[1].metric("Equity / F&O", f"{ui.inr(seg.get('Equity', 0), signed=True)} / {ui.inr(seg.get('F&O', 0), signed=True)}")

if (opn["Product"] == "MIS").any():
    st.warning(f"**{int((opn['Product'] == 'MIS').sum())} open intraday (MIS) position(s).** Zerodha squares these "
               "off near the close if you don't exit them.")

# ---- 2. P&L by position --------------------------------------------------------------------------
ui.section("P&L by position", "₹, before charges")
d = df.sort_values("P&L", ascending=False)[["Symbol", "P&L"]]
ui.show(ui.bar_signed(d, "Symbol", "P&L", height=max(160, 44 + 32 * len(d)), value_title="P&L"))

# ---- 3. price chart ------------------------------------------------------------------------------
ui.section("Price chart", "your fills on today's candles")
order = df.assign(_a=df["P&L"].abs()).sort_values(["_a"], ascending=False)
labels = {i: f"{r['Symbol']}  ·  {r['Status'].lower()}  ·  {ui.inr(r['P&L'], signed=True)}" for i, r in order.iterrows()}
pick = st.selectbox("Position", list(labels), format_func=labels.get, key="pos_chart",
                    label_visibility="collapsed") if len(labels) > 1 else next(iter(labels))
position_chart(df.loc[pick])

# ---- 4. tables -----------------------------------------------------------------------------------
cols_open = ["Symbol", "Segment", "Exch", "Product", "Side", "Qty", "Avg", "LTP", "Exposure", "Unrealised", "Realised", "P&L"]
cols_closed = ["Symbol", "Segment", "Exch", "Product", "Traded qty", "Avg buy", "Avg sell", "P&L"]
ui.section("Open positions", f"{len(opn)}")
if opn.empty:
    st.success("No open positions - everything is squared off.")
else:
    t = opn.sort_values("P&L")[cols_open].reset_index(drop=True)
    st.dataframe(ui.style_pnl(t, ["Unrealised", "Realised", "P&L"], money=["Exposure"],
                              decimals={"Avg": 2, "LTP": 2, "Qty": 0}), hide_index=True, width="stretch")
ui.section("Closed today", f"{len(cls)}")
if cls.empty:
    st.caption("Nothing closed yet today.")
else:
    t = cls.sort_values("P&L", ascending=False)[cols_closed].reset_index(drop=True)
    st.dataframe(ui.style_pnl(t, ["P&L"], decimals={"Avg buy": 2, "Avg sell": 2, "Traded qty": 0}),
                 hide_index=True, width="stretch")

refresh_footer()
