r"""Journal tests. Run:  .venv\Scripts\python -m pytest tests -q   (uses a temp database, never data/journal.db)"""
import sqlite3
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from journal import analytics, store  # noqa: E402

TODAY = date.today()


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB", tmp_path / "data" / "journal.db")


def entry(**kw):
    return dict({"trade_date": TODAY, "symbol": "LT", "exchange": "NSE", "product": "MIS"}, **kw)


def leg(action, qty, price, charges=0, d=TODAY):
    return {"leg_date": d, "action": action, "quantity": qty, "price": price, "charges": charges}


def test_round_trip_numbers():
    i = store.add_entry(entry(stop_loss=3950), [leg("BUY", 10, 4000), leg("SELL", 10, 4100, 50)])
    r = store.list_trades()[0]
    assert (r["status"], r["avg_entry"], r["avg_exit"]) == ("CLOSED", 4000, 4100)
    assert r["gross_pnl"] == 1000 and r["net_pnl"] == 950 and r["risk"] == 500 and r["r_multiple"] == 2.0


def test_scale_in_and_partial_exit():
    store.add_entry(entry(), [leg("BUY", 10, 100), leg("BUY", 10, 110), leg("SELL", 5, 120)])
    r = store.list_trades()[0]
    assert r["status"] == "OPEN" and r["avg_entry"] == 105 and r["closed_qty"] == 5
    assert r["gross_pnl"] == pytest.approx(75)  # (120-105)*5


def test_short_trade_pnl():
    store.add_entry(entry(), [leg("SELL", 10, 200), leg("BUY", 10, 190)])
    r = store.list_trades()[0]
    assert r["side"] == "SELL" and r["gross_pnl"] == 100


@pytest.mark.parametrize("bad, msg", [
    (dict(symbol="x;DROP"), "Symbol"),
    (dict(trade_date=date(2999, 1, 1)), "future"),
    (dict(stop_loss=5000), "Stop-loss"),
    (dict(target=3000), "Target"),
    (dict(rating=9), "Rating"),
])
def test_entry_validation(bad, msg):
    with pytest.raises(ValueError, match=msg):
        store.add_entry(entry(**bad), [leg("BUY", 1, 4000)])


@pytest.mark.parametrize("legs, msg", [
    ([], "at least one"),
    ([leg("BUY", 0, 10)], "positive"),
    ([leg("BUY", 1, -5)], "greater than 0"),
    ([leg("BUY", 1, 10), leg("SELL", 2, 11)], "more than entry"),
    ([leg("BUY", 1, 10, charges=-1)], "negative"),
    ([{"leg_date": TODAY, "action": "HOLD", "quantity": 1, "price": 1}], "action"),
])
def test_leg_validation(legs, msg):
    with pytest.raises(ValueError, match=msg):
        store.add_entry(entry(), legs)


def test_tags_roundtrip_and_cascade_delete():
    i = store.add_entry(entry(), [leg("BUY", 1, 10), leg("SELL", 1, 12)],
                        {"setup": ["Breakout"], "mistake": ["FOMO entry", "No stop-loss"]})
    e = store.get_entry(i)
    assert e["tags"]["setup"] == ["Breakout"] and len(e["tags"]["mistake"]) == 2
    assert "FOMO entry" in store.tag_options("mistake")  # own vocabulary grows
    store.update_entry(i, e, e["legs"], {"setup": ["Pullback"]})
    assert store.get_entry(i)["tags"]["setup"] == ["Pullback"] and store.get_entry(i)["tags"]["mistake"] == []
    store.delete_entry(i)
    with store.connect() as con:
        assert con.execute("SELECT COUNT(*) FROM journal_legs").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM journal_entry_tags").fetchone()[0] == 0


def test_invalid_tag_rejected():
    with pytest.raises(ValueError, match="Invalid tag"):
        store.add_entry(entry(), [leg("BUY", 1, 10)], {"setup": ["<script>"]})


def test_sql_injection_is_inert():
    store.add_entry(entry(rationale="'); DROP TABLE journal_entries;--"), [leg("BUY", 1, 10)])
    assert len(store.list_trades()) == 1
    assert store.list_trades(symbol="x' OR '1'='1") == []


def test_migration_v1_to_v2_keeps_data():
    store.DB.parent.mkdir(parents=True)
    con = sqlite3.connect(store.DB)
    for sql in store.MIGRATIONS[0]:
        con.execute(sql)
    con.execute("PRAGMA user_version = 1")
    con.execute("INSERT INTO journal_entries (id,trade_date,symbol,exchange,product,side,quantity,entry_price,"
                "exit_price,stop_loss,target,charges,status,setup,rationale,emotion,mistakes,rating,lessons,"
                "source,source_key,created_at,updated_at) VALUES (7,?,'LT','NSE','MIS','BUY',4,4000,5000,3900,"
                "NULL,40,'CLOSED','Breakout','why','Calm','None',4,'l','kite','k1','t','t')", (TODAY.isoformat(),))
    con.commit(); con.close()
    r = store.list_trades()[0]
    assert r["id"] == 7 and r["net_pnl"] == 3960  # (5000-4000)*4 - 40 charges
    assert r["setups"] == "Breakout" and r["emotions"] == "Calm" and r["mistakes"] is None
    assert list((store.DB.parent / "backups").glob("*premigration*"))  # safety copy was taken


class FakeKite:
    def __init__(self, fills):
        self.fills = fills

    def trades(self):
        return self.fills


def fill(tid, side, qty, price, sym="LT", prod="MIS", ts="10:00"):
    return dict(trade_id=tid, exchange="NSE", tradingsymbol=sym, product=prod, transaction_type=side,
                quantity=qty, average_price=price, fill_timestamp=f"2026-12-07 {ts}")


def test_kite_import_is_idempotent_and_appends_new_fills():
    fills = [fill("1", "BUY", 4, 4000), fill("2", "SELL", 4, 5000, ts="11:00"),
             fill("3", "BUY", 5, 293.87, sym="NIFTYBEES", prod="CNC"),
             fill("4", "SELL", 9, 100, sym="OLDHOLD", prod="CNC")]
    k = FakeKite(fills)
    assert store.import_from_kite(k) == {"trades": 1, "legs": 2, "skipped": 1, "etf": 1}
    assert store.import_from_kite(k) == {"trades": 0, "legs": 0, "skipped": 1, "etf": 1}
    k.fills.append(fill("5", "BUY", 1, 4200, ts="12:00"))
    assert store.import_from_kite(k)["legs"] == 1
    lt = [r for r in store.list_trades() if r["symbol"] == "LT"][0]
    assert lt["open_qty"] == 5 and lt["close_qty"] == 4 and lt["status"] == "OPEN"


def test_analytics():
    for pnl_exit in (110, 90, 120, 95):
        store.add_entry(entry(stop_loss=95), [leg("BUY", 10, 100), leg("SELL", 10, pnl_exit)],
                        {"setup": ["Breakout"]})
    df = analytics.load()
    k = analytics.kpis(df)
    assert k["trades"] == 4 and k["net_pnl"] == 100 + -100 + 200 + -50
    assert k["win_rate"] == 50 and k["max_loss_streak"] == 1
    assert k["profit_factor"] == pytest.approx(300 / 150)
    assert analytics.by_tag(df, "setup").loc["Breakout", "Trades"] == 4
    assert analytics.equity_curve(df)["Drawdown"].min() == -100


@pytest.mark.parametrize("sym, expected", [("NIFTYBEES", True), ("goldbees", True), ("MON100", True),
                                           ("LIQUIDETF", True), ("LT", False), ("RELIANCE", False)])
def test_is_etf(sym, expected):
    assert store.is_etf(sym) is expected


def test_etf_rejected_when_adding():
    with pytest.raises(ValueError, match="ETF"):
        store.add_entry(entry(symbol="NIFTYBEES", product="CNC"), [leg("BUY", 5, 293.87)])


def _png():
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(buf, "PNG")
    return buf.getvalue()


PNG = _png()


def _trade():
    return store.add_entry(entry(), [leg("BUY", 1, 10)])


def test_attachment_roundtrip_and_cleanup():
    i = _trade()
    a = store.add_attachment(i, "../../evil name.png", PNG)
    meta = store.list_attachments(i)[0]
    assert meta["mime"] == "image/png" and "/" not in meta["original_name"] and ".." not in meta["original_name"][:2]
    assert store.read_attachment(a) == PNG
    files = list((store._attach_dir() / str(i)).iterdir())
    assert len(files) == 1 and files[0].name != "evil name.png"  # random on-disk name
    store.delete_entry(i)
    assert not (store._attach_dir() / str(i)).exists() and store.read_attachment(a) is None


@pytest.mark.parametrize("data, msg", [(b"MZ\x90\x00 not an image", "Only PNG"), (b"<svg onload=alert(1)>", "Only PNG"),
                                       (b"", "empty"), (PNG + b"0" * (5 * 1024 * 1024), "larger"),
                                       (PNG[:8] + bytes(40), "not a valid image")])
def test_attachment_rejected(data, msg):
    with pytest.raises(ValueError, match=msg):
        store.add_attachment(_trade(), "chart.png", data)


def test_attachment_limit_and_delete():
    i = _trade()
    ids = [store.add_attachment(i, f"c{n}.png", PNG) for n in range(store.ATTACH_MAX_PER_TRADE)]
    with pytest.raises(ValueError, match="At most"):
        store.add_attachment(i, "one-more.png", PNG)
    store.delete_attachment(ids[0])
    assert len(store.list_attachments(i)) == store.ATTACH_MAX_PER_TRADE - 1


# ---------------- contract notes ----------------
from journal import contract_note as cn  # noqa: E402

NOTE_TEXT = """
Contract Note No:     CNT-TEST-1
Trade Date:           {DATE}
   INE018A01030      LT        1000     4104.0000   0.0400   4104.0400   4104040.00   1000   4120.0000   0.0200   4119.9800   4119980.00   0    15940.00
   INF204KB14I2      NIFTYBEES    5     293.8700    0.0000    293.8700      1469.35      0      0.0000    0.0000     0.0000         0.00   5    \u22121469.35
Pay in/Pay out obligation (\u20b9)        14530.65     0.00     14530.65
Taxable value of Supply (Brokerage) (\u20b9)2    (60.00)    (60.00)
Exchange transaction charges (\u20b9)4    (252.52)   (252.52)
Clearing charges (\u20b9)
CGST (@9% of Brok, SEBI, Trans & Clearing Charges) (\u20b9)3
IGST (@18% of Brok, SEBI, Trans & Clearing Charges) (\u20b9)3   (57.73)   (57.73)
Securities transaction tax (\u20b9)   (1028.00)   (1028.00)
SEBI turnover fees (\u20b9)   (8.23)   (8.23)
Stamp duty (\u20b9)   (123.00)   (123.00)
Net amount receivable/(payable by client) (\u20b9)   13001.17   0.00   13001.17
""".replace("{DATE}", TODAY.strftime("%d/%m/%Y"))


def test_contract_note_parse_and_checksum():
    n = cn.parse_text(NOTE_TEXT)
    assert n.number == "CNT-TEST-1" and n.trade_date == TODAY
    assert [s.symbol for s in n.securities] == ["LT", "NIFTYBEES"]
    assert n.charges["stt"] == 1028 and n.charges["gst"] == 57.73 and n.total_charges == 1529.48
    with pytest.raises(ValueError, match="don't match"):
        cn.parse_text(NOTE_TEXT.replace("(1028.00)", "(1000.00)"))
    with pytest.raises(ValueError, match="doesn't look like"):
        cn.parse_text("hello")


def test_contract_note_allocation_skips_etf_and_matches_brokerage():
    a = cn.allocate(cn.parse_text(NOTE_TEXT))
    assert list(a) == ["LT"] and a["LT"]["brokerage"] == 60.0
    assert 1529.0 < sum(a["LT"].values()) <= 1529.48  # ETF's tiny share is dropped


def test_contract_note_apply_is_idempotent_and_clears_manual_leg_charges():
    i = store.add_entry(entry(), [leg("BUY", 1000, 4104, charges=999), leg("SELL", 1000, 4120)])
    note = cn.parse_text(NOTE_TEXT)
    for _ in range(2):  # re-applying must not double count
        res = cn.apply(note)
    assert res["etf"] == ["NIFTYBEES"] and res["matched"][0]["entry_ids"] == [i]
    r = store.list_trades()[0]
    assert r["gross_pnl"] == 16000 and r["charges"] == pytest.approx(1529.2, abs=0.05)  # manual 999 was replaced
    assert r["net_pnl"] == pytest.approx(14470.8, abs=0.05)
    assert store.charges_breakdown()["stt"] == pytest.approx(1027.82, abs=0.01)
    store.delete_entry(i)
    with store.connect() as con:
        assert con.execute("SELECT COUNT(*) FROM journal_charges").fetchone()[0] == 0


def test_contract_note_without_journal_trade_is_reported_not_lost():
    p = cn.plan(cn.parse_text(NOTE_TEXT))
    assert p["matched"] == [] and p["unmatched"][0]["symbol"] == "LT"


def test_kite_import_repairs_legacy_unkeyed_legs():
    k = FakeKite([fill("1", "BUY", 4, 4000), fill("2", "SELL", 4, 4100, ts="11:00")])
    store.import_from_kite(k)
    with store.connect() as con:  # simulate legs saved without Kite ids (older import) plus the keyed ones
        con.execute("INSERT INTO journal_legs (entry_id,leg_date,action,quantity,price,charges,created_at) "
                    "SELECT entry_id,leg_date,action,quantity,price,0,created_at FROM journal_legs")
        con.execute("UPDATE journal_legs SET source_key=NULL WHERE id > (SELECT MAX(id)/2 FROM journal_legs)")
    assert store.list_trades()[0]["open_qty"] == 8  # doubled
    store.import_from_kite(k)
    r = store.list_trades()[0]
    assert r["open_qty"] == 4 and r["close_qty"] == 4
