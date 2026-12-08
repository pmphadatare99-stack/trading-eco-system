"""Trade journal: log trades (with every fill), tag them, review them. See journal/store.py for the design."""
import sys
from datetime import date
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
    "Action": st.column_config.SelectboxColumn("Action", options=store.ACTIONS, required=True),
    "Qty": st.column_config.NumberColumn("Qty", min_value=1, step=1, format="%d"),
    "Price": st.column_config.NumberColumn("Price", min_value=0.0, step=0.05, format="%.2f"),
    "Charges": st.column_config.NumberColumn("Charges ₹", min_value=0.0, step=1.0, format="%.2f"),
}


def legs_frame(entry):
    if entry:
        return pd.DataFrame([{"Date": date.fromisoformat(l["leg_date"]), "Action": l["action"], "Qty": l["quantity"],
                              "Price": l["price"], "Charges": l["charges"]} for l in entry["legs"]])
    return pd.DataFrame({"Date": [date.today()] * 2, "Action": ["BUY", "SELL"], "Qty": [None, None],
                         "Price": [None, None], "Charges": [0.0, 0.0]})


def frame_to_legs(df, default_date):
    legs = []
    for _, r in df.iterrows():
        if pd.isna(r["Qty"]) and pd.isna(r["Price"]):
            continue  # blank row
        d = r["Date"] if pd.notna(r["Date"]) else default_date
        legs.append({"leg_date": d, "action": r["Action"], "quantity": r["Qty"], "price": r["Price"],
                     "charges": 0 if pd.isna(r["Charges"]) else r["Charges"]})
    return legs


def entry_form(key: str, entry=None):
    """One form for add + edit. Returns (submitted, entry_dict, legs, tags)."""
    e = entry or {}
    with st.form(key):
        a = st.columns(4)
        trade_date = a[0].date_input("Trade date", max_value=date.today(),
                                     value=date.fromisoformat(e["trade_date"]) if e else date.today())
        symbol = a[1].text_input("Symbol", value=e.get("symbol", ""), max_chars=30, placeholder="e.g. LT")
        exchange = a[2].selectbox("Exchange", store.EXCHANGES, index=idx(store.EXCHANGES, e.get("exchange", "NSE")))
        product = a[3].selectbox("Product", store.PRODUCTS, index=idx(store.PRODUCTS, e.get("product", "MIS")),
                                 help="MIS = intraday, CNC = delivery, NRML = F&O carry-forward")
        st.markdown("**Fills** - add one row per buy/sell. First row is your entry; later opposite-side rows are "
                    "exits (partial exits and scale-ins are fine). Use ➕ at the bottom for more rows.")
        legs_df = st.data_editor(legs_frame(entry), column_config=LEG_CONFIG, num_rows="dynamic",
                                 hide_index=True, width="stretch",
                                 key=f"legs_{key}_{st.session_state.get('form_gen', 0)}")
        c = st.columns(2)
        stop_loss = c[0].number_input("Stop-loss", min_value=0.0, step=0.05, format="%.2f",
                                      value=float(e.get("stop_loss") or 0.0), help="0 = none set")
        target = c[1].number_input("Target", min_value=0.0, step=0.05, format="%.2f",
                                   value=float(e.get("target") or 0.0), help="0 = none set")
        t = st.columns(4)
        tags = {}
        for col, kind, label in zip(t, store.TAG_KINDS, ["Setup", "Emotion", "Mistakes", "Custom tags"]):
            opts = store.tag_options(kind)
            tags[kind] = col.multiselect(label, opts, default=(entry or {}).get("tags", {}).get(kind, []),
                                         accept_new_options=True, max_selections=store.MAX_TAGS_PER_KIND,
                                         help="Pick or type a new one - new tags are remembered.")
        files = st.file_uploader("Chart screenshots (PNG / JPEG / GIF / WEBP, up to 5 MB each)",
                                 type=["png", "jpg", "jpeg", "gif", "webp"], accept_multiple_files=True,
                                 key=f"files_{key}_{st.session_state.get('form_gen', 0)}",
                                 help="Entry/exit charts, setup screenshots. Stored locally in data/attachments/.")
        rationale = st.text_area("Why did you take this trade?", value=e.get("rationale", ""), max_chars=2000)
        lessons = st.text_area("Lessons / what to do differently", value=e.get("lessons", ""), max_chars=2000)
        rating = st.slider("Execution rating (1 = poor, 5 = followed the plan)", 1, 5, int(e.get("rating") or 3))
        submitted = st.form_submit_button("Save changes" if entry else "Add trade", type="primary")
    data = dict(trade_date=trade_date, symbol=symbol, exchange=exchange, product=product, stop_loss=stop_loss,
                target=target, rationale=rationale, lessons=lessons, rating=rating,
                extra=(entry or {}).get("extra", "{}"))
    return submitted, data, frame_to_legs(legs_df, trade_date), tags, files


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
        row.update({"Symbol": r["symbol"], "Side": r["side"], "Qty": r["open_qty"], "Entry": r["avg_entry"],
                    "Exit": r["avg_exit"], "Net P&L": r["net_pnl"], "R": r["r_multiple"], "Status": r["status"],
                    "Setup": r["setups"], "Emotion": r["emotions"], "Mistakes": r["mistakes"]})
        out.append(row)
    df = pd.DataFrame(out)
    st.dataframe(ui.style_pnl(df, ["Net P&L"], decimals={"Entry": 2, "Exit": 2, "R": 2}),
                 hide_index=True, width="stretch")
    return df


tab_today, tab_add, tab_all, tab_cn = st.tabs(["Today", "Add trade", "All trades / edit", "Contract notes (taxes)"])

# ---------------- Today ----------------
with tab_today:
    rows = store.list_trades(date.today(), date.today())
    s = store.summary(rows)
    m = st.columns(5)
    m[0].metric("Trades today", s["trades"])
    m[1].metric("Net P&L (closed)", money(s["net"]))
    m[2].metric("Win rate", "–" if s["win_rate"] is None else f"{s['win_rate']:.0f}%")
    m[3].metric("Best / worst", f"{money(s['best'])} / {money(s['worst'])}")
    m[4].metric("Still open", s["open"])

    if st.button("⬇ Import today's trades from Kite",
                 help="Reads your executed trades (read-only) and creates one trade per symbol with every fill. "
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
    rows = store.list_trades(start, end, sym)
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

        st.divider()
        ui.section("Edit or delete")
        labels = {r["id"]: f"#{r['id']}  {r['trade_date']}  {r['symbol']}  {r['side']}" for r in rows}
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
    st.caption("Import your Kite trades first (Today tab) so there is a trade to attach charges to. ETFs are skipped. "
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
    if notes and any(cn.plan(n)["matched"] for _, n in notes):
        if st.button("Apply charges to journal", type="primary"):
            for _, n in notes:
                cn.apply(n)
            st.success("Charges saved. See Journal Analytics for net P&L and the tax breakdown.")
            st.rerun()
