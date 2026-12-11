"""Trade journal: log trades (with every fill), tag them, review them. See journal/store.py for the design."""
import sys
from datetime import date, time
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from journal import contract_note as cn  # noqa: E402
from journal import store  # noqa: E402
from dashboard import ui  # noqa: E402

ui.setup("Trade Journal", "📓")


ui.header("Trade Journal", "Log every trade, tag it, learn from it")


def money(v):
    return "–" if v is None or v != v else ui.inr(v, signed=True)


def idx(options, value, default=0):
    return options.index(value) if value in options else default


LEG_CONFIG = {
    "Date": st.column_config.DateColumn("Date", max_value=date.today(), required=True),
    "Time": st.column_config.TimeColumn("Time", format="HH:mm", help="Optional: when the fill happened (filled in by "
                                        "the Kite import). Used to mark the trade on the price chart."),
    "Action": st.column_config.SelectboxColumn("Action", options=store.ACTIONS, required=True),
    "Qty": st.column_config.NumberColumn("Qty", min_value=1, step=1, format="%d"),
    "Price": st.column_config.NumberColumn("Price", min_value=0.0, step=0.05, format="%.2f"),
    "Charges": st.column_config.NumberColumn("Charges ₹", min_value=0.0, step=1.0, format="%.2f"),
}
FNO_CONFIG = {
    **LEG_CONFIG,
    "Type": st.column_config.SelectboxColumn("Type", options=["CE", "PE", "FUT"], required=True,
                                             help="CE = call, PE = put, FUT = futures"),
    "Expiry": st.column_config.DateColumn("Expiry", required=True),
    "Strike": st.column_config.NumberColumn("Strike", min_value=0.0, step=50.0, format="%g", help="Blank for futures"),
    "Lot": st.column_config.NumberColumn("Lot size", min_value=1, step=1, format="%d", help="Optional, for reference"),
    "Qty": st.column_config.NumberColumn("Qty (units)", min_value=1, step=1, format="%d",
                                         help="Total units = lots x lot size, as Kite shows it"),
}
EQ_COLS = ["Date", "Time", "Action", "Qty", "Price", "Charges"]
FNO_COLS = ["Date", "Time", "Action", "Type", "Expiry", "Strike", "Lot", "Qty", "Price", "Charges"]
SEG_LABEL = {"EQ": "Equity", "FNO": "F&O"}


def is_fno(entry) -> bool:
    return bool(entry) and any(l.get("inst_type", "EQ") != "EQ" for l in entry["legs"])


def legs_frame(entry, fno=False):
    if entry:
        rows = []
        for l in entry["legs"]:
            r = {"Date": date.fromisoformat(l["leg_date"]), "Action": l["action"], "Qty": l["quantity"],
                 "Price": l["price"], "Charges": l["charges"],
                 "Time": time.fromisoformat(l["fill_time"]) if l.get("fill_time") else None}
            if fno:
                r.update({"Type": l.get("inst_type"), "Strike": l.get("strike"), "Lot": l.get("lot_size"),
                          "Expiry": date.fromisoformat(l["expiry"]) if l.get("expiry") else None})
            rows.append(r)
        return pd.DataFrame(rows)[FNO_COLS if fno else EQ_COLS]
    base = {"Date": [date.today()] * 2, "Time": [None, None], "Action": ["BUY", "SELL"], "Qty": [None, None], "Price": [None, None],
            "Charges": [0.0, 0.0]}
    if fno:
        base.update({"Type": ["CE", "CE"], "Expiry": [None, None], "Strike": [None, None], "Lot": [None, None]})
    return pd.DataFrame(base)[FNO_COLS if fno else EQ_COLS]


def _clean(v):
    return None if v is None or (isinstance(v, float) and v != v) or v is pd.NaT else v


def frame_to_legs(df, default_date, fno=False):
    legs = []
    for _, r in df.iterrows():
        if pd.isna(r["Qty"]) and pd.isna(r["Price"]):
            continue  # blank row
        d = r["Date"] if pd.notna(r["Date"]) else default_date
        leg = {"leg_date": d, "action": r["Action"], "quantity": r["Qty"], "price": r["Price"],
               "charges": 0 if pd.isna(r["Charges"]) else r["Charges"],
               "fill_time": _clean(r["Time"]) if "Time" in df.columns else None}
        if fno:
            leg.update({"inst_type": _clean(r["Type"]), "expiry": _clean(r["Expiry"]),
                        "strike": _clean(r["Strike"]), "lot_size": _clean(r["Lot"])})
        legs.append(leg)
    return legs


def entry_form(key: str, entry=None):
    """One form for add + edit. Returns (submitted, entry_dict, legs, tags, files)."""
    e = entry or {}
    if entry:
        fno = is_fno(entry)
    else:
        kind = st.radio("What did you trade?", ["Equity", "F&O (options / futures)"], horizontal=True,
                        key=f"seg_{key}", help="F&O adds contract fields (type, expiry, strike) and lets one trade "
                                               "hold several contracts, e.g. a spread or a strangle.")
        fno = kind.startswith("F&O")
    gen = st.session_state.get("form_gen", 0)
    with st.form(key):
        a = st.columns(4)
        trade_date = a[0].date_input("Trade date", max_value=date.today(),
                                     value=date.fromisoformat(e["trade_date"]) if e else date.today())
        symbol = a[1].text_input("Underlying" if fno else "Symbol", value=e.get("symbol", ""), max_chars=30,
                                 placeholder="e.g. NIFTY, BANKNIFTY, RELIANCE" if fno else "e.g. LT")
        ex_opts = ["NFO", "BFO", "MCX", "CDS"] if fno else store.EXCHANGES
        exchange = a[2].selectbox("Exchange", ex_opts, index=idx(ex_opts, e.get("exchange", ex_opts[0])))
        pr_opts = ["MIS", "NRML"] if fno else store.PRODUCTS
        product = a[3].selectbox("Product", pr_opts, index=idx(pr_opts, e.get("product", "MIS")),
                                 help="MIS = intraday, NRML = carry forward" + ("" if fno else ", CNC = delivery"))
        strategy = max_risk = None
        if fno:
            f = st.columns(3)
            strat_opts = [""] + store.STRATEGIES
            strategy = f[0].selectbox("Strategy", strat_opts, index=idx(strat_opts, e.get("strategy", "")),
                                      format_func=lambda x: x or "- choose -")
            max_risk = f[1].number_input("Max risk ₹ (defined-risk strategies)", min_value=0.0, step=100.0,
                                         value=float(e.get("max_risk") or 0.0),
                                         help="Needed for R-multiples on spreads/condors; for a bought option it is the "
                                              "premium paid. 0 = not set.")
            style_opts = ["Auto", "INTRADAY", "SWING"]
            style_sel = f[2].selectbox("Intraday / swing", style_opts, index=idx(style_opts, e.get("style_override") or "Auto"),
                                       help="Auto = intraday if opened and closed the same day, swing if held overnight.")
        else:
            style_opts = ["Auto", "INTRADAY", "SWING"]
            style_sel = st.selectbox("Intraday / swing", style_opts, index=idx(style_opts, e.get("style_override") or "Auto"),
                                     help="Auto = intraday if opened and closed the same day, swing if held overnight.")
        st.markdown("**Fills** - add one row per buy/sell. " + (
            "Each row is one contract; use several contracts for a spread or strangle. Sell-to-open (short) is fine."
            if fno else "First row is your entry; later opposite-side rows are exits (partial exits and scale-ins are fine).")
            + " Use ➕ at the bottom for more rows.")
        legs_df = st.data_editor(legs_frame(entry, fno), column_config=FNO_CONFIG if fno else LEG_CONFIG,
                                 num_rows="dynamic", hide_index=True, width="stretch",
                                 key=f"legs_{key}_{gen}_{int(fno)}")
        c = st.columns(2)
        stop_loss = c[0].number_input("Stop-loss" + (" (single contract only)" if fno else ""), min_value=0.0,
                                      step=0.05, format="%.2f", value=float(e.get("stop_loss") or 0.0), help="0 = none set")
        target = c[1].number_input("Target" + (" (single contract only)" if fno else ""), min_value=0.0, step=0.05,
                                   format="%.2f", value=float(e.get("target") or 0.0), help="0 = none set")
        t = st.columns(4)
        tags = {}
        for col, kind_, label in zip(t, store.TAG_KINDS, ["Setup", "Emotion", "Mistakes", "Custom tags"]):
            opts = store.tag_options(kind_)
            tags[kind_] = col.multiselect(label, opts, default=(entry or {}).get("tags", {}).get(kind_, []),
                                          accept_new_options=True, max_selections=store.MAX_TAGS_PER_KIND,
                                          help="Pick or type a new one - new tags are remembered.")
        files = st.file_uploader("Chart screenshots (PNG / JPEG / GIF / WEBP, up to 5 MB each)",
                                 type=["png", "jpg", "jpeg", "gif", "webp"], accept_multiple_files=True,
                                 key=f"files_{key}_{gen}",
                                 help="Entry/exit charts, setup screenshots. Stored locally in data/attachments/.")
        rationale = st.text_area("Why did you take this trade?", value=e.get("rationale", ""), max_chars=2000)
        lessons = st.text_area("Lessons / what to do differently", value=e.get("lessons", ""), max_chars=2000)
        rating = st.slider("Execution rating (1 = poor, 5 = followed the plan)", 1, 5, int(e.get("rating") or 3))
        submitted = st.form_submit_button("Save changes" if entry else "Add trade", type="primary")
    data = dict(trade_date=trade_date, symbol=symbol, exchange=exchange, product=product, stop_loss=stop_loss,
                target=target, rationale=rationale, lessons=lessons, rating=rating,
                extra=(entry or {}).get("extra", "{}"), strategy=strategy or "", max_risk=max_risk or None,
                style_override="" if style_sel == "Auto" else style_sel)
    return submitted, data, frame_to_legs(legs_df, trade_date, fno), tags, files


def price_chart(entry):
    """Candles around the trade (Yahoo Finance) with the fills marked. Cached for an hour per symbol and day."""
    from journal import candles
    ui.section("Price chart", "around this trade")
    fno = is_fno(entry)
    try:
        ysym = candles.yahoo_symbol(entry["symbol"], entry["exchange"])
    except ValueError:
        st.info("No chart for this symbol.")
        return
    pl = candles.plan(entry)
    try:
        c = ui.candles_cached(ysym, pl["start"], pl["end"], pl["interval"])
    except ui.NoCandles:
        st.info(f"Yahoo Finance returned no {pl['interval']} candles for {ysym} on these dates. It may be busy "
                "(try again in a minute)" + (", or the trade is older than ~60 days." if pl["intraday"] else "."))
        return
    except Exception as ex:
        st.warning(f"Could not fetch candles from Yahoo Finance ({type(ex).__name__}). Try again later.")
        return
    f = candles.fills(entry)
    c = candles.crop(c, f, pl["intraday"])
    view = "5-minute" if pl["intraday"] else "daily"
    what = f"{entry['symbol']} (underlying)" if fno else entry["symbol"]
    ui.show(ui.candle_chart(c, f, pl["intraday"], on_price=not fno, title=f"{what} · {view} candles · Yahoo Finance"))
    notes = []
    if f["Time"].isna().all():
        notes.append("No fill times on this trade (contract-note or hand entry), so average prices are shown as "
                     "dashed lines. Add times in the Fills table to place exact markers." if not fno else
                     "No fill times on this trade, so fills cannot be placed on the chart. Add times in the Fills table.")
    if fno:
        notes.append("Yahoo has no option/futures contracts: this is the underlying. Dashed lines mark your fill times; "
                     "hover them for the contract and premium.")
    st_ = candles.execution_stats(c, f)
    if st_:
        parts = []
        if "buy_pos" in st_:
            parts.append(f"bought at {st_['buy_pos']:.0f}% of the range")
        if "sell_pos" in st_:
            parts.append(f"sold at {st_['sell_pos']:.0f}%")
        if "captured_pct" in st_:
            parts.append(f"captured {st_['captured_pct']:+.0f}% of the high-low move")
        rng = "window shown" if pl["intraday"] and f["Time"].notna().any() else ("day" if pl["intraday"] else "period shown")
        st.caption(f"Execution in the {rng} (low {st_['low']:,.2f} = 0%, high {st_['high']:,.2f} = 100%): "
                   + ", ".join(parts) + ".")
    for n in notes:
        st.caption(n)


def save_files(entry_id, files):
    """Store uploaded screenshots; report problems per file without losing the saved trade."""
    for f in files or []:
        try:
            store.add_attachment(entry_id, f.name, f.getvalue())
        except ValueError as ex:
            st.warning(f"{f.name}: {ex}")


def trade_table(rows, with_date=False):
    out = []
    for r in rows:
        row = {"ID": r["id"]}
        if with_date:
            row["Date"] = r["trade_date"]
        row.update({"Symbol": r["symbol"], "Segment": SEG_LABEL.get(r["segment"], r["segment"]),
                    "Style": r["style"].title(), "Strategy": r["strategy"] or None, "Side": r["side"],
                    "Qty": r["open_qty"], "Entry": r["avg_entry"], "Exit": r["avg_exit"], "Net P&L": r["net_pnl"],
                    "R": r["r_multiple"], "Status": r["status"], "Setup": r["setups"], "Emotion": r["emotions"],
                    "Mistakes": r["mistakes"]})
        out.append(row)
    df = pd.DataFrame(out)
    st.dataframe(ui.style_pnl(df, ["Net P&L"], decimals={"Entry": 2, "Exit": 2, "R": 2}),
                 hide_index=True, width="stretch")
    return df


def segment_filters(prefix: str):
    """Segment + style pickers shared by the Today and All tabs. Returns (segment, style) for list_trades."""
    c = st.columns([1, 1, 3])
    seg = c[0].selectbox("Segment", ["All", "Equity", "F&O"], key=f"{prefix}_seg")
    sty = c[1].selectbox("Style", ["All", "Intraday", "Swing"], key=f"{prefix}_sty")
    return {"All": "", "Equity": "EQ", "F&O": "FNO"}[seg], {"All": "", "Intraday": "INTRADAY", "Swing": "SWING"}[sty]


tab_today, tab_add, tab_all, tab_cn = st.tabs(["Today", "Add trade", "All trades / edit", "Contract notes (taxes)"])

# ---------------- Today ----------------
with tab_today:
    seg_t, sty_t = segment_filters("today")
    rows = store.list_trades(date.today(), date.today(), segment=seg_t, style=sty_t)
    s = store.summary(rows)
    m = st.columns(5)
    m[0].metric("Trades today", s["trades"])
    m[1].metric("Net P&L (closed)", money(s["net"]))
    m[2].metric("Win rate", "–" if s["win_rate"] is None else f"{s['win_rate']:.0f}%")
    m[3].metric("Best / worst", f"{money(s['best'])} / {money(s['worst'])}")
    m[4].metric("Still open", s["open"])

    if st.button("⬇ Import today's trades from Kite",
                 help="Reads your executed trades (read-only) and creates one trade per contract with every fill. "
                      "Then add stop-loss, tags and notes. Re-running only adds new fills."):
        try:
            from core.kite_client import get_kite
            res = store.import_from_kite(get_kite())
            st.success(f"Imported {res['trades']} new trade(s), {res['legs']} fill(s); "
                       f"{res['etf']} ETF trade(s) excluded, {res['skipped']} other skipped (e.g. selling old holdings).")
            for msg in res.get("errors", []):
                st.warning(f"Skipped {msg} - add it manually if needed.")
            if (res["trades"] or res["legs"]) and not res.get("errors"):
                st.rerun()
        except SystemExit as ex:
            st.error(f"Not logged in to Zerodha today. {ex}")
        except Exception as ex:
            st.error(f"Could not fetch trades from Kite ({type(ex).__name__}).")

    if not rows:
        ui.empty_state("No trades logged for today yet.<br>Import from Kite above, or use the <b>Add trade</b> tab.")
    else:
        trade_table(rows)
        st.caption("Imported trades need your notes: open **All trades / edit** to add stop-loss, tags and lessons. "
                   "Charges are not provided by Kite - enter them on the fills for exact net P&L.")

# ---------------- Add ----------------
with tab_add:
    submitted, data, legs, tags, files = entry_form("add_trade")
    if submitted:
        try:
            new_id = store.add_entry(data, legs, tags)
            save_files(new_id, files)
            st.session_state["form_gen"] = st.session_state.get("form_gen", 0) + 1
            st.success("Trade added. It appears under **Today** / **All trades**.")
        except ValueError as ex:
            st.error(str(ex))

# ---------------- All / edit ----------------
with tab_all:
    f = st.columns(3)
    start = f[0].date_input("From", value=date.today().replace(day=1), max_value=date.today(), key="f_from")
    end = f[1].date_input("To", value=date.today(), max_value=date.today(), key="f_to")
    sym = f[2].text_input("Symbol filter", max_chars=30)
    seg_a, sty_a = segment_filters("all")
    rows = store.list_trades(start, end, sym, segment=seg_a, style=sty_a)
    s = store.summary(rows)
    m = st.columns(4)
    m[0].metric("Trades", s["trades"])
    m[1].metric("Net P&L (closed)", money(s["net"]))
    m[2].metric("Win rate", "–" if s["win_rate"] is None else f"{s['win_rate']:.0f}%")
    m[3].metric("Open", s["open"])

    if not rows:
        ui.empty_state("No trades in this range.")
    else:
        df = trade_table(rows, with_date=True)
        safe = df.copy()  # neutralise spreadsheet formulas (a tag may start with + or -)
        for c in safe.select_dtypes("object"):
            safe[c] = safe[c].map(lambda v: "'" + v if isinstance(v, str) and v[:1] in "=+-@" else v)
        st.download_button("Download CSV", safe.to_csv(index=False).encode(), file_name="journal.csv", mime="text/csv")

        fno_rows = [r for r in rows if r["segment"] == "FNO"]
        if len(fno_rows) > 1:
            with st.expander("Combine F&O trades into one strategy (spread, strangle, condor...)"):
                st.caption("Kite imports every contract as its own trade. Pick the legs of one strategy (same underlying) "
                           "and merge them: P&L, charges, tags and screenshots move into a single trade.")
                pick = st.multiselect("Trades to combine", [r["id"] for r in fno_rows],
                                      format_func=lambda i: next(f"#{r['id']}  {r['trade_date']}  {r['symbol']}  "
                                                                 f"{r['expiry'] or ''}" for r in fno_rows if r["id"] == i))
                strat = st.selectbox("Strategy", [""] + store.STRATEGIES, format_func=lambda x: x or "- choose -", key="merge_strat")
                if st.button("Combine", disabled=len(pick) < 2):
                    try:
                        store.merge_entries(pick, strat)
                        st.toast("Combined.")
                        st.rerun()
                    except ValueError as ex:
                        st.error(str(ex))

        st.divider()
        ui.section("Edit or delete")
        labels = {r["id"]: f"#{r['id']}  {r['trade_date']}  {r['symbol']}  {SEG_LABEL.get(r['segment'], '')} {r['style'].title()}" for r in rows}
        chosen = st.selectbox("Select a trade", list(labels), format_func=labels.get)
        entry = store.get_entry(chosen)
        if entry:
            ok, data, legs, tags, files = entry_form(f"edit_{chosen}", entry)
            if ok:
                try:
                    store.update_entry(chosen, data, legs, tags)
                    save_files(chosen, files)
                    st.session_state["form_gen"] = st.session_state.get("form_gen", 0) + 1
                    st.toast("Saved.")
                    st.rerun()
                except ValueError as ex:
                    st.error(str(ex))
            price_chart(entry)
            shots = store.list_attachments(chosen)
            if shots:
                st.markdown(f"**Screenshots ({len(shots)})**")
                for row in [shots[i:i + 3] for i in range(0, len(shots), 3)]:
                    for col, a in zip(st.columns(3), row):
                        data_bytes = store.read_attachment(a["id"])
                        if data_bytes:
                            try:
                                col.image(data_bytes, caption=a["original_name"], width="stretch")
                            except Exception:
                                col.warning(f"{a['original_name']} can't be displayed.")
                        if col.button("Remove", key=f"rm_{a['id']}"):
                            store.delete_attachment(a["id"])
                            st.rerun()
            confirm = st.checkbox("Yes, delete this trade permanently", key=f"del_{chosen}")
            if st.button("Delete trade", disabled=not confirm):
                store.delete_entry(chosen)
                st.rerun()


# ---------------- Contract notes ----------------
with tab_cn:
    st.write("Upload Zerodha **contract note PDFs** (from your email or Console) to add the exact brokerage, STT, "
             "GST, exchange/SEBI fees and stamp duty to the matching journal trades, so net P&L and analytics are real.")
    st.warning("Equity contract notes only for now. F&O contract notes list charges differently and are not matched "
               "yet - for F&O trades, enter the charges on each fill (Charges column).")
    st.caption("Import your Kite trades first (Today tab) so there is a trade to attach charges to - or, for a day you "
               "missed (Kite only serves today's fills), upload that day's note and use **Create missing trades**. ETFs are skipped. "
               "Charges typed by hand on those trades are replaced by the contract note figures. "
               "Re-uploading the same note is safe.")
    pdfs = st.file_uploader("Contract note PDF(s)", type=["pdf"], accept_multiple_files=True, key="cn_files")
    pan = st.text_input("PDF password (your PAN, capital letters)", type="password", max_chars=10,
                        autocomplete="off", help="Used only to open the PDF in memory. Never saved.")
    notes = []
    if pdfs and pan:
        for f in pdfs:
            try:
                notes.append((f.name, cn.parse_pdf(f.getvalue(), pan.strip().upper())))
            except ValueError as ex:
                st.error(f"{f.name}: {ex}")
    elif pdfs:
        st.info("Enter the PDF password to read the notes.")

    for name, note in notes:
        pl = cn.plan(note)
        with st.container(border=True):
            st.markdown(f"**{note.trade_date:%d %b %Y}** - {note.number} - total charges "
                        f"**₹{note.total_charges:,.2f}**")
            st.dataframe(pd.DataFrame([{k.upper(): v for k, v in note.charges.items()}]), hide_index=True,
                         width="stretch")
            for m in pl["matched"]:
                st.success(f"{m['symbol']}: ₹{m['total']:,.2f} will be added to journal trade #{m['entry_ids'][0]}")
            if pl["unmatched"]:
                st.info("No journal trade for: " + ", ".join(u["symbol"] for u in pl["unmatched"]) +
                        " (not imported, or sales of older holdings).")
            if pl["etf"]:
                st.caption("ETFs excluded: " + ", ".join(pl["etf"]))
            props, skipped_ = cn.proposals(note)
            if props or skipped_:
                st.markdown("**Missed this day?** These trades are in the note but not in your journal:")
                st.dataframe(pd.DataFrame([{
                    "Symbol": p["symbol"], "What": p["kind"], "Product": p["product"],
                    "Buy qty": sum(l["quantity"] for l in p["legs"] if l["action"] == "BUY"),
                    "Avg buy": next(l["price"] for l in p["legs"] if l["action"] == "BUY"),
                    "Sell qty": sum(l["quantity"] for l in p["legs"] if l["action"] == "SELL"),
                    "Avg sell": next((l["price"] for l in p["legs"] if l["action"] == "SELL"), None)} for p in props]),
                    hide_index=True, width="stretch") if props else None
                for sk in skipped_:
                    st.caption(f"Skipped {sk['symbol']}: {sk['why']}.")
                if props:
                    st.caption("A contract note has only the day's totals per share, not the order of fills, so a "
                               "buy-and-sell on the same day is logged as buy first, then sell. Prices are the day's "
                               "average. Charges from this note are attached automatically.")
                    if st.button(f"Create {len(props)} missing trade(s) from this note", key=f"cn_make_{note.number}"):
                        res = cn.create_missing(note)
                        st.success(f"Created {len(res['created'])} trade(s) with charges: " + ", ".join(res["created"]) +
                                   ". Add stop-loss, tags and lessons in **All trades / edit**.")
                        st.rerun()
    if notes and any(cn.plan(n)["matched"] for _, n in notes):
        if st.button("Apply charges to journal", type="primary"):
            for _, n in notes:
                cn.apply(n)
            st.success("Charges saved. See Journal Analytics for net P&L and the tax breakdown.")
            st.rerun()
