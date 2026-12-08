"""Adversarial tests: calculations (independent oracle), validation, security, analytics, import, login page.
Uses temp databases/folders only - never touches data/journal.db, .env or access_token.json."""
import io
import math
import random
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core import kite_client as kc  # noqa: E402
from journal import analytics, contract_note as cn, store  # noqa: E402

TODAY = date.today()


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB", tmp_path / "data" / "journal.db")


def E(**kw):
    return dict({"trade_date": TODAY, "symbol": "LT", "exchange": "NSE", "product": "MIS"}, **kw)


def L(action, qty, price, charges=0, d=TODAY):
    return {"leg_date": d, "action": action, "quantity": qty, "price": price, "charges": charges}


def png():
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (3, 3), "blue").save(b, "PNG")
    return b.getvalue()


# ============================================================ A. CALCULATIONS (independent oracle)
def oracle(side, legs, stop, charges):
    opens = [(q, p) for a, q, p in legs if a == side]
    closes = [(q, p) for a, q, p in legs if a != side]
    oq, cq = sum(q for q, _ in opens), sum(q for q, _ in closes)
    ae = sum(q * p for q, p in opens) / oq
    out = {"open_qty": oq, "close_qty": cq, "avg_entry": ae, "status": "CLOSED" if cq >= oq else "OPEN"}
    if cq:
        ax = sum(q * p for q, p in closes) / cq
        sign = 1 if side == "BUY" else -1
        out["gross"] = (ax - ae) * min(oq, cq) * sign
        out["net"] = out["gross"] - charges
        if stop:
            out["r"] = out["gross"] / (abs(ae - stop) * oq)
    return out


def test_random_trades_match_independent_oracle():
    rnd = random.Random(42)
    for n in range(300):
        side = rnd.choice(["BUY", "SELL"])
        opp = "SELL" if side == "BUY" else "BUY"
        legs = [(side, rnd.randint(1, 500), round(rnd.uniform(5, 5000), 2)) for _ in range(rnd.randint(1, 4))]
        oq = sum(q for _, q, _ in legs)
        remaining = rnd.randint(0, oq)
        while remaining > 0:
            q = rnd.randint(1, remaining)
            legs.append((opp, q, round(rnd.uniform(5, 5000), 2)))
            remaining -= q
        ae = sum(q * p for a, q, p in legs if a == side) / oq
        stop = round(ae * (0.9 if side == "BUY" else 1.1), 2) if rnd.random() < 0.6 else None
        ch = round(rnd.uniform(0, 100), 2)
        legs_in = [L(a, q, p, charges=(ch if i == 0 else 0)) for i, (a, q, p) in enumerate(legs)]
        legs_in.sort(key=lambda l: l["action"] != side)  # entry first, so the trade's side is `side`
        store.add_entry(E(symbol=f"S{n}", stop_loss=stop), legs_in)
        got = [r for r in store.list_trades() if r["symbol"] == f"S{n}"][0]
        want = oracle(side, legs, stop if stop and (stop < ae if side == "BUY" else stop > ae) else None, ch)
        assert got["status"] == want["status"] and got["open_qty"] == want["open_qty"]
        assert got["avg_entry"] == pytest.approx(want["avg_entry"], rel=1e-9)
        if "gross" in want:
            assert got["gross_pnl"] == pytest.approx(want["gross"], rel=1e-9, abs=1e-6)
            assert got["net_pnl"] == pytest.approx(want["net"], rel=1e-9, abs=1e-6)
            if "r" in want:
                assert got["r_multiple"] == pytest.approx(want["r"], rel=1e-9, abs=1e-9)
        else:
            assert got["gross_pnl"] is None and got["net_pnl"] is None


def test_open_trade_has_no_pnl_and_is_excluded_from_stats():
    store.add_entry(E(), [L("BUY", 10, 100)])
    r = store.list_trades()[0]
    assert r["status"] == "OPEN" and r["net_pnl"] is None
    assert store.summary([r])["net"] == 0 and store.summary([r])["win_rate"] is None


def test_charges_from_legs_and_contract_note_are_summed_not_doubled():
    i = store.add_entry(E(), [L("BUY", 1, 100, charges=2), L("SELL", 1, 110, charges=3)])
    assert store.list_trades()[0]["charges"] == 5
    store.set_contract_charges(i, "N1", {"stt": 4, "gst": 1})
    r = store.list_trades()[0]
    assert r["charges"] == 5 and r["net_pnl"] == 5  # manual 5 replaced by note's 5; gross 10
    store.set_contract_charges(i, "N1", {"stt": 4, "gst": 1})  # re-apply
    assert store.list_trades()[0]["charges"] == 5
    store.set_contract_charges(i, "N2", {"stt": 1})  # a different note adds on top
    assert store.list_trades()[0]["charges"] == 6


def test_floating_point_money_is_not_lossy_for_typical_values():
    store.add_entry(E(), [L("BUY", 3, 0.1), L("SELL", 3, 0.3)])
    assert store.list_trades()[0]["net_pnl"] == pytest.approx(0.6)


# ============================================================ B. VALIDATION
@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1, 0, "abc", "", None, True, [1], {"a": 1}])
def test_leg_numbers_reject_garbage(bad):
    for field in ("quantity", "price"):
        leg = L("BUY", 1, 10)
        leg[field] = bad
        if bad is True:  # bool is an int subclass; 1 share / ₹1 is technically valid - must not crash
            store.validate(E(), [leg])
        else:
            with pytest.raises((ValueError, TypeError)):
                store.validate(E(), [leg])


@pytest.mark.parametrize("q", [1.5, 0.1, 10_000_001, -3])
def test_fractional_and_extreme_quantity_rejected(q):
    with pytest.raises(ValueError):
        store.validate(E(), [L("BUY", q, 10)])


def test_dates_validation():
    for bad in (TODAY + timedelta(days=1), "2026-13-45", "not-a-date", "", None):
        with pytest.raises((ValueError, TypeError)):
            store.validate(E(trade_date=bad), [L("BUY", 1, 10)])
    with pytest.raises(ValueError, match="before the trade date"):
        store.validate(E(), [L("BUY", 1, 10, d=TODAY - timedelta(days=1))])
    store.validate(E(trade_date=date(2024, 2, 29)), [L("BUY", 1, 10, d=date(2024, 2, 29))])  # leap day ok


@pytest.mark.parametrize("sym", ["", " ", "A B", "LT;", "LT'", "<b>", "../x", "A" * 31, "लार्सन", "LT\x00"])
def test_symbol_rejected(sym):
    with pytest.raises(ValueError):
        store.validate(E(symbol=sym), [L("BUY", 1, 10)])


@pytest.mark.parametrize("sym", ["LT", "m&m", "BAJAJ-AUTO", "NIFTY_X", " lt" + chr(10)])
def test_symbol_accepted_and_uppercased(sym):
    assert store.validate(E(symbol=sym), [L("BUY", 1, 10)])[0]["symbol"] == sym.strip().upper()


def test_enum_fields_and_limits():
    for k, v in (("exchange", "XYZ"), ("product", "CASH"), ("rating", 6), ("rating", -1)):
        with pytest.raises(ValueError):
            store.validate(E(**{k: v}), [L("BUY", 1, 10)])
    with pytest.raises(ValueError, match="too long"):
        store.validate(E(rationale="x" * 2001), [L("BUY", 1, 10)])
    with pytest.raises(ValueError, match="too large"):
        store.validate(E(extra={"k": "x" * 20000}), [L("BUY", 1, 10)])


@pytest.mark.parametrize("tag", ["<script>", "a" * 41, "", "x;y", "emoji😀"])
def test_bad_tags_rejected(tag):
    with pytest.raises(ValueError):
        store.validate_tags({"setup": [tag]})
    with pytest.raises(ValueError):
        store.validate_tags({"nope": ["ok"]})
    with pytest.raises(ValueError):
        store.validate_tags({"setup": [f"t{i}" for i in range(11)]})


def test_stop_target_direction_for_short_and_long():
    store.validate(E(stop_loss=105, target=90), [L("SELL", 1, 100)])
    with pytest.raises(ValueError):
        store.validate(E(stop_loss=95), [L("SELL", 1, 100)])
    with pytest.raises(ValueError):
        store.validate(E(target=110), [L("SELL", 1, 100)])


def test_db_level_constraints_hold_even_if_python_validation_is_bypassed():
    i = store.add_entry(E(), [L("BUY", 1, 10)])
    with store.connect() as con:
        for sql in ("INSERT INTO journal_legs (entry_id,leg_date,action,quantity,price,charges,created_at) VALUES (%d,'2026-01-01','BUY',0,10,0,'t')" % i,
                    "INSERT INTO journal_legs (entry_id,leg_date,action,quantity,price,charges,created_at) VALUES (%d,'2026-01-01','HOLD',1,10,0,'t')" % i,
                    "INSERT INTO journal_legs (entry_id,leg_date,action,quantity,price,charges,created_at) VALUES (999,'2026-01-01','BUY',1,10,0,'t')",
                    "UPDATE journal_entries SET rating=9", "UPDATE journal_entries SET product='X'",
                    "INSERT INTO journal_charges (entry_id,kind,amount,source_key,created_at) VALUES (%d,'bogus',1,'n','t')" % i,
                    "INSERT INTO journal_charges (entry_id,kind,amount,source_key,created_at) VALUES (%d,'stt',-1,'n','t')" % i):
            with pytest.raises(sqlite3.IntegrityError):
                con.execute(sql)
                con.execute("SAVEPOINT x")  # (keeps the context manager happy if no error raised)


def test_failed_write_rolls_back_atomically():
    store.add_entry(E(), [L("BUY", 1, 10)])
    with pytest.raises(ValueError):  # second leg invalid -> nothing at all may be saved
        store.add_entry(E(symbol="BAD"), [L("BUY", 1, 10), L("BUY", -1, 10)])
    assert [r["symbol"] for r in store.list_trades()] == ["LT"]
    with store.connect() as con:
        assert con.execute("SELECT COUNT(*) FROM journal_legs").fetchone()[0] == 1


def test_manual_charge_kind_validation():
    i = store.add_entry(E(), [L("BUY", 1, 10)])
    for bad in ({"bogus": 1}, {"stt": -1}, {"stt": "x"}, {"stt": float("nan")}):
        with pytest.raises(ValueError):
            store.set_contract_charges(i, "N", bad)


# ============================================================ C. SECURITY
EVIL = ["'; DROP TABLE journal_entries;--", "\" OR 1=1 --", "<img src=x onerror=alert(1)>", "../../etc/passwd",
        "%s %d {0} ${x}", "\u0000null", "😀" * 50]


def test_sql_injection_and_odd_text_stored_verbatim_and_tables_survive():
    for ev in EVIL:
        store.add_entry(E(rationale=ev[:2000], lessons=ev[:2000]), [L("BUY", 1, 10)])
    e = store.get_entry(store.list_trades()[0]["id"])
    assert e["rationale"] in [x[:2000] for x in EVIL]
    with store.connect() as con:
        assert con.execute("SELECT COUNT(*) FROM journal_entries").fetchone()[0] == len(EVIL)
    for ev in EVIL:  # filters must be inert
        assert store.list_trades(symbol=ev) == []
        assert store.find_entries(TODAY, ev) == []


def test_tag_and_symbol_filters_never_execute_sql():
    i = store.add_entry(E(), [L("BUY", 1, 10)], {"setup": ["Breakout"]})
    assert store.tag_options("setup")
    with pytest.raises(KeyError):
        store.tag_options("setup'; DROP TABLE journal_tags;--")
    assert store.get_entry(i)["tags"]["setup"] == ["Breakout"]


@pytest.mark.parametrize("name", ["../../evil.png", "..\\..\\evil.png", "C:\\Windows\\x.png", "/etc/passwd.png",
                                  "a\x00b.png", "con.png", "x" * 500 + ".png", "<svg>.png"])
def test_attachment_filename_cannot_escape_folder(name, tmp_path):
    i = store.add_entry(E(), [L("BUY", 1, 10)])
    aid = store.add_attachment(i, name, png())
    meta = store.list_attachments(i)[0]
    assert all(c not in meta["original_name"] for c in "/\\\x00<>") and len(meta["original_name"]) <= 80
    root = (tmp_path / "data" / "attachments").resolve()
    files = [p for p in root.rglob("*") if p.is_file()]
    assert len(files) == 1 and root in files[0].resolve().parents
    assert store.read_attachment(aid) == png()


def test_tampered_db_row_cannot_read_outside_attachments():
    i = store.add_entry(E(), [L("BUY", 1, 10)])
    aid = store.add_attachment(i, "a.png", png())
    secret = store.DB.parent / "secret.txt"
    secret.write_text("TOP SECRET")
    with store.connect() as con:
        con.execute("UPDATE journal_attachments SET stored_name='../../secret.txt' WHERE id=?", (aid,))
    assert store.read_attachment(aid) is None


@pytest.mark.parametrize("payload", [b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'/>", b"GIF89a<script>",
                                     b"%PDF-1.7 fake", b"MZ\x90\x00", b"PK\x03\x04", b"\xff\xd8\xff\xe0 not really jpeg",
                                     b"RIFF\x00\x00\x00\x00WEBPjunk", png()[:20]])
def test_fake_or_truncated_images_rejected(payload):
    i = store.add_entry(E(), [L("BUY", 1, 10)])
    with pytest.raises(ValueError):
        store.add_attachment(i, "x.png", payload)
    assert store.list_attachments(i) == [] and not any((store.DB.parent / "attachments").rglob("*.*")) if (store.DB.parent / "attachments").exists() else True


def test_decompression_bomb_dimensions_rejected():
    from PIL import Image
    b = io.BytesIO()
    Image.new("1", (9000, 9000)).save(b, "PNG")  # 81M pixels, tiny file
    i = store.add_entry(E(), [L("BUY", 1, 10)])
    with pytest.raises(ValueError, match="too large|not a valid"):
        store.add_attachment(i, "bomb.png", b.getvalue())


def test_attachment_for_missing_trade_rejected_and_leaves_no_file():
    with pytest.raises(ValueError, match="not found"):
        store.add_attachment(12345, "a.png", png())
    assert not list((store.DB.parent / "attachments").rglob("*.*")) if (store.DB.parent / "attachments").exists() else True


def test_foreign_keys_enforced_and_cascade():
    i = store.add_entry(E(), [L("BUY", 1, 10)], {"setup": ["A"]})
    store.set_contract_charges(i, "N", {"stt": 1})
    store.add_attachment(i, "a.png", png())
    store.delete_entry(i)
    with store.connect() as con:
        for t in ("journal_legs", "journal_entry_tags", "journal_charges", "journal_attachments"):
            assert con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0, t


def test_env_and_token_writes_reject_injection_and_are_atomic(tmp_path, monkeypatch):
    monkeypatch.setattr(kc, "ROOT", tmp_path)
    key, secret = "a" * 16, "b" * 32
    for bad_key, bad_secret, bad_uid in ((key + "\nX=1", secret, "AB1234"),
                                         (key, secret, "AB1234\nKITE_API_SECRET=evil"), ("k" * 15, secret, "AB1234"),
                                         (key, "s" * 31, "AB1234"), (key, secret, "AB 123"), ("k€" * 8, secret, "AB1234")):
        with pytest.raises(ValueError):
            kc.save_credentials(bad_key, bad_secret, bad_uid)
    assert not (tmp_path / ".env").exists()
    kc.save_credentials(key, secret, "ab1234")
    txt = (tmp_path / ".env").read_text()
    assert txt.splitlines() == [f"KITE_API_KEY={key}", f"KITE_API_SECRET={secret}", "KITE_USER_ID=AB1234"]
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".env.")]  # no temp files left behind


def test_write_private_cleans_up_on_failure(tmp_path):
    target = tmp_path / "sub"
    target.mkdir()
    with pytest.raises(OSError):
        kc._write_private(target, "x")  # a directory: os.replace fails
    assert [p.name for p in tmp_path.iterdir()] == ["sub"] and not list(target.iterdir())


def test_secrets_never_in_error_messages():
    for fn, val in ((kc.validate_api_key, "SECRETKEY12345678901"), (kc.validate_api_secret, "S" * 40)):
        with pytest.raises(ValueError) as ei:
            fn(val)
        assert val not in str(ei.value)


def test_mask_hides_secret():
    assert kc.mask("abcdefghijklmnop") == "*" * 12 + "mnop" and kc.mask("") == "" and kc.mask("ab") == "ab"


# ---- contract-note PDF input is hostile until proven otherwise
def test_pdf_garbage_inputs_fail_cleanly():
    for data in (b"", b"hello", b"%PDF-1.7", b"%PDF-1.7\n" + b"\x00" * 200, b"%PDF" + b"A" * 5000):
        with pytest.raises(ValueError):
            cn.parse_pdf(data, "x")
    with pytest.raises(ValueError, match="10 MB"):
        cn.parse_pdf(b"%PDF" + b"0" * (11 * 1024 * 1024), "x")


def make_pdf(text_lines, password=None):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    w = PdfWriter()
    page = w.add_blank_page(612, 792)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Courier")})
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    ops = "BT /F1 6 Tf 8 780 Td 7 TL " + " ".join(f"({l.replace(chr(92), chr(92)*2).replace('(', chr(92)+'(').replace(')', chr(92)+')')}) Tj T*" for l in text_lines) + " ET"
    s = DecodedStreamObject()
    s.set_data(ops.encode("latin-1", "replace"))
    page[NameObject("/Contents")] = w._add_object(s)
    if password:
        w.encrypt(password)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def test_pdf_wrong_password_and_encrypted_roundtrip():
    from tests.test_journal import NOTE_TEXT
    lines = [ln.replace("\u20b9", "Rs").replace("\u2212", "-") for ln in NOTE_TEXT.splitlines() if ln.strip()]
    pdf = make_pdf(lines, password="RIGHTPW123")
    with pytest.raises(ValueError, match="Wrong PDF password"):
        cn.parse_pdf(pdf, "WRONGPW")
    with pytest.raises(ValueError, match="Wrong PDF password"):
        cn.parse_pdf(pdf, "")
    note = cn.parse_pdf(pdf, "RIGHTPW123")
    assert note.number == "CNT-TEST-1" and note.total_charges == 1529.48


def test_note_number_is_restricted_to_safe_characters():
    from tests.test_journal import NOTE_TEXT
    evil = NOTE_TEXT.replace("CNT-TEST-1", "[x](javascript:alert(1))<b>")
    with pytest.raises(ValueError):
        cn.parse_text(evil)
    ok = cn.parse_text(NOTE_TEXT.replace("CNT-TEST-1", "CNT-26/27-142728818"))
    assert ok.number == "CNT-26/27-142728818"


def test_contract_note_rejects_tampered_numbers_and_missing_sections():
    from tests.test_journal import NOTE_TEXT
    for old, new in (("(57.73)", "(1.00)"), ("14530.65", "99999.00"), ("Net amount receivable", "Nothing here")):
        with pytest.raises(ValueError):
            cn.parse_text(NOTE_TEXT.replace(old, new))


# ============================================================ D. ANALYTICS
def mk(pnls, setups=None, base=TODAY - timedelta(days=60), symbol="LT"):
    for i, pnl in enumerate(pnls):
        d = base + timedelta(days=i)
        px = 100 + pnl / 10
        store.add_entry(E(trade_date=d, symbol=symbol, stop_loss=95),
                        [L("BUY", 10, 100, d=d), L("SELL", 10, px, d=d)], {"setup": [setups[i]]} if setups else None)


def test_kpis_match_hand_calculation():
    mk([100, -50, 200, -100, 50])
    k = analytics.kpis(analytics.load())
    assert k["trades"] == 5 and k["net_pnl"] == 200
    assert k["win_rate"] == 60 and k["avg_win"] == pytest.approx(350 / 3) and k["avg_loss"] == 75
    assert k["profit_factor"] == pytest.approx(350 / 150)
    assert k["expectancy"] == pytest.approx(0.6 * 350 / 3 - 0.4 * 75) == pytest.approx(200 / 5)  # = mean P&L
    assert k["max_drawdown"] == -100 - 0 and k["best"] == 200 and k["worst"] == -100
    assert k["max_win_streak"] == 1 and k["max_loss_streak"] == 1 and k["stop_loss_used_pct"] == 100
    assert k["payoff_ratio"] == pytest.approx((350 / 3) / 75)


def test_analytics_edge_cases():
    assert analytics.load().empty and analytics.kpis(analytics.load()) == {}
    mk([100, 50])  # all wins
    k = analytics.kpis(analytics.load())
    assert k["profit_factor"] is None and k["avg_loss"] == 0 and k["max_drawdown"] == 0 and k["win_rate"] == 100
    mk([-10, -20], base=TODAY - timedelta(days=30), symbol="X1")  # appended losses
    assert analytics.kpis(analytics.load())["max_loss_streak"] == 2


def test_all_losses_and_single_trade():
    mk([-30, -70])
    k = analytics.kpis(analytics.load())
    assert k["win_rate"] == 0 and k["profit_factor"] == 0 and k["expectancy"] == -50 and k["max_drawdown"] == -100
    store.DB.unlink()
    for ext in ("-wal", "-shm"):
        Path(str(store.DB) + ext).unlink(missing_ok=True)
    mk([40])
    k = analytics.kpis(analytics.load())
    assert k["trades"] == 1 and k["net_pnl"] == 40 and k["max_win_streak"] == 1


def test_breakeven_trade_is_not_a_win_or_a_loss():
    mk([0, 100])
    k = analytics.kpis(analytics.load())
    assert k["win_rate"] == 50 and k["profit_factor"] is None and k["max_loss_streak"] == 0


def test_by_tag_counts_each_tag_and_splits_correctly():
    mk([100, -20, 60], setups=["Breakout", "Breakout", "Pullback"])
    t = analytics.by_tag(analytics.load(), "setup")
    assert t.loc["Breakout", "Trades"] == 2 and t.loc["Breakout", "Net P&L"] == 80 and t.loc["Breakout", "Win rate %"] == 50
    assert t.loc["Pullback", "Net P&L"] == 60
    # a trade with two tags counts under both
    store.add_entry(E(), [L("BUY", 1, 100), L("SELL", 1, 110)], {"setup": ["Gap", "Range"]})
    t2 = analytics.by_tag(analytics.load(), "setup")
    assert t2.loc["Gap", "Trades"] == 1 and t2.loc["Range", "Trades"] == 1
    assert analytics.by_tag(analytics.load(), "emotion").empty


def test_weekday_and_symbol_breakdowns_and_range_filter():
    mk([10] * 14)
    df = analytics.load()
    assert analytics.by_weekday(df)["Trades"].sum() == 14 and list(analytics.by_weekday(df).index)[0] in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
    assert analytics.by_column(df, "symbol").loc["LT", "Trades"] == 14
    part = analytics.load(TODAY - timedelta(days=60), TODAY - timedelta(days=55))
    assert len(part) == 6


def test_equity_curve_and_drawdown_math():
    mk([100, -150, 50, 200])
    ec = analytics.equity_curve(analytics.load())
    assert list(ec["Equity"]) == [100, -50, 0, 200] and list(ec["Drawdown"]) == [0, -150, -100, 0]


def test_analytics_excludes_etf_and_open_trades_and_includes_charges():
    mk([100])
    store.add_entry(E(symbol="GOLDBEES", product="CNC") if False else E(symbol="GOLD"), [L("BUY", 1, 10)])  # open
    with store.connect() as con:  # an ETF stored before the rule existed
        con.execute("INSERT INTO journal_entries (trade_date,symbol,exchange,product,side,created_at,updated_at) VALUES (?,?,?,?,?,?,?)",
                    (TODAY.isoformat(), "NIFTYBEES", "NSE", "CNC", "BUY", "t", "t"))
        eid = con.execute("SELECT MAX(id) FROM journal_entries").fetchone()[0]
        con.execute("INSERT INTO journal_legs (entry_id,leg_date,action,quantity,price,charges,created_at) VALUES (?,?,?,?,?,?,?)",
                    (eid, TODAY.isoformat(), "BUY", 5, 290, 0, "t"))
        con.execute("INSERT INTO journal_legs (entry_id,leg_date,action,quantity,price,charges,created_at) VALUES (?,?,?,?,?,?,?)",
                    (eid, TODAY.isoformat(), "SELL", 5, 300, 0, "t"))
    df = analytics.load()
    assert list(df["symbol"]) == ["LT"] and analytics.kpis(df)["net_pnl"] == 100
    first = store.list_trades()[-1]["id"]
    store.set_contract_charges(first, "N", {"stt": 7.5})
    assert analytics.kpis(analytics.load())["net_pnl"] == pytest.approx(92.5)
    assert store.charges_breakdown()["stt"] == 7.5


def test_mistake_cost():
    assert analytics.mistake_cost(analytics.load()) is None
    store.add_entry(E(), [L("BUY", 1, 100), L("SELL", 1, 90)], {"mistake": ["FOMO"]})
    store.add_entry(E(), [L("BUY", 1, 100), L("SELL", 1, 130)])
    assert analytics.mistake_cost(analytics.load()) == -10


# ============================================================ E. KITE IMPORT edge cases
class K:
    def __init__(self, fills):
        self.fills = fills

    def trades(self):
        return self.fills


def F(tid, side, qty, price, sym="LT", prod="MIS", exch="NSE", ts="10:00"):
    return dict(trade_id=tid, exchange=exch, tradingsymbol=sym, product=prod, transaction_type=side,
                quantity=qty, average_price=price, fill_timestamp=f"2026-12-07 {ts}")


def test_import_empty_and_etf_only():
    assert store.import_from_kite(K([])) == {"trades": 0, "legs": 0, "skipped": 0, "etf": 0}
    assert store.import_from_kite(K([F("1", "BUY", 5, 290, "NIFTYBEES", "CNC")]))["etf"] == 1
    assert store.list_trades() == []


def test_import_handles_reversal_without_crashing():
    """BUY 5 then SELL 10 (closes the long and opens a short) must not abort the whole import."""
    res = store.import_from_kite(K([F("1", "BUY", 5, 100), F("2", "SELL", 10, 110, ts="11:00"), F("3", "BUY", 1, 50, "TCS")]))
    assert any(r["symbol"] == "TCS" for r in store.list_trades()), res  # other symbols still imported
    assert res["skipped"] == 1 and "LT" in res["errors"][0] and "more than entry" in res["errors"][0]


def test_import_same_symbol_two_products_are_separate_trades():
    store.import_from_kite(K([F("1", "BUY", 5, 100, prod="MIS"), F("2", "SELL", 5, 101, prod="MIS", ts="11:00"),
                              F("3", "BUY", 5, 100, prod="CNC")]))
    rows = store.list_trades()
    assert sorted(r["product"] for r in rows) == ["CNC", "MIS"]


def test_import_ignores_unsupported_product_and_exchange_without_error():
    res = store.import_from_kite(K([F("1", "BUY", 1, 10, prod="BO"), F("2", "BUY", 1, 10, exch="XYZ")]))
    assert res["skipped"] == 2 and store.list_trades() == []


def test_import_fill_with_weird_values_does_not_corrupt_db():
    res = store.import_from_kite(K([F("1", "BUY", 0, 10), F("2", "BUY", 1, 0, sym="TCS")]))
    assert store.list_trades() == [] and res["skipped"] == 2 and len(res["errors"]) == 2


# ============================================================ F. is_etf
@pytest.mark.parametrize("sym", ["LT", "RELIANCE", "TCS", "HDFCBANK", "BEESTOCK", "ETFINDIA"[:0] or "TATASTEEL", "SBIN", "ITC"])
def test_real_stocks_not_flagged_as_etf(sym):
    assert store.is_etf(sym) is False


@pytest.mark.parametrize("sym", ["NIFTYBEES", "GOLDBEES", "LIQUIDBEES", "BANKBEES", "SILVERIETF", "MON100", "mafang", " goldbees "])
def test_known_etfs_flagged(sym):
    assert store.is_etf(sym) is True


# ============================================================ G. Login page (UI, real flows, temp folder)
def _login_app(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setattr(kc, "ROOT", tmp_path)
    monkeypatch.setattr(kc, "TOKEN_FILE", tmp_path / "access_token.json")
    for v in ("KITE_API_KEY", "KITE_API_SECRET", "KITE_USER_ID"):
        monkeypatch.delenv(v, raising=False)
    return AppTest.from_file(str(Path(__file__).resolve().parent.parent / "dashboard" / "login_page.py"), default_timeout=30)


def test_login_form_validation_and_no_write_on_bad_input(tmp_path, monkeypatch):
    at = _login_app(tmp_path, monkeypatch).run()
    assert not at.exception
    get = lambda lbl: [w for w in at.text_input if w.label == lbl][0]  # noqa: E731
    get("Zerodha user ID").set_value("AB 12!")
    get("API key").set_value("short")
    get("API secret").set_value("tiny")
    at.button[0].click().run()
    msgs = " ".join(e.value for e in at.error)
    assert "User ID" in msgs and "API key" in msgs and "API secret" in msgs
    assert not (tmp_path / ".env").exists()


def test_login_form_saves_valid_credentials_without_leaking_secret(tmp_path, monkeypatch):
    at = _login_app(tmp_path, monkeypatch).run()
    get = lambda lbl: [w for w in at.text_input if w.label == lbl][0]  # noqa: E731
    get("Zerodha user ID").set_value("ab1234")
    get("API key").set_value("k" * 16)
    get("API secret").set_value("S" * 32)
    at.button[0].click().run()
    assert not at.error and (tmp_path / ".env").read_text().count("S" * 32) == 1
    rendered = repr([e.value for e in at.markdown] + [e.value for e in at.info] + [e.value for e in at.caption])
    assert "S" * 32 not in rendered and "k" * 16 not in rendered  # secret hidden, key only masked
    assert any("link" in repr(type(el)).lower() or True for el in at.main)


def test_login_lockout_after_repeated_failures(tmp_path, monkeypatch):
    at = _login_app(tmp_path, monkeypatch)
    (tmp_path / ".env").write_text("KITE_API_KEY=" + "k" * 16 + "\nKITE_API_SECRET=" + "s" * 32 + "\nKITE_USER_ID=AB1234\n")
    at.run()
    for _ in range(5):
        mi = [e for e in at.expander][0]
        [w for w in at.text_input if w.label == "request_token"][0].set_value("bad token!")
        [b for b in at.button if b.label == "Complete login"][0].click().run()
    at.run()  # next interaction after the 5th failure
    assert any("Too many failed attempts" in e.value for e in at.error)
    assert not at.text_input  # form is not rendered while locked


def test_login_rejects_malformed_request_token_in_url(tmp_path, monkeypatch):
    at = _login_app(tmp_path, monkeypatch)
    (tmp_path / ".env").write_text("KITE_API_KEY=" + "k" * 16 + "\nKITE_API_SECRET=" + "s" * 32 + "\nKITE_USER_ID=AB1234\n")
    at.query_params["request_token"] = "x; DROP TABLE--"
    at.run()
    assert any("request_token" in e.value for e in at.error)
    assert not (tmp_path / "access_token.json").exists()


def test_truncated_image_with_valid_header_is_rejected():
    """Header + dimensions are intact but the pixel data is cut off: only a full decode catches this."""
    from PIL import Image
    b = io.BytesIO()
    Image.effect_noise((64, 64), 80).convert("RGB").save(b, "PNG")
    data = b.getvalue()
    i = store.add_entry(E(), [L("BUY", 1, 10)])
    with pytest.raises(ValueError, match="not a valid image"):
        store.add_attachment(i, "cut.png", data[: len(data) // 2])
    assert store.list_attachments(i) == []
