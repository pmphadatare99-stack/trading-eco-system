r"""F&O / segment / style tests. Run:  .venv\Scripts\python -m pytest tests -q   (temp database only)"""
import random
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from journal import store  # noqa: E402

TODAY = date.today()
D = lambda n: TODAY - timedelta(days=n)  # noqa: E731
EXP = TODAY + timedelta(days=5)


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB", tmp_path / "data" / "journal.db")
    store._META_CACHE.clear()


def E(**kw):
    return dict({"trade_date": TODAY, "symbol": "NIFTY", "exchange": "NFO", "product": "MIS"}, **kw)


def opt(action, qty, price, kind="CE", strike=24500, d=TODAY, expiry=EXP, **kw):
    return dict({"leg_date": d, "action": action, "quantity": qty, "price": price, "inst_type": kind,
                 "strike": strike, "expiry": expiry}, **kw)


def row(i=None):
    rows = store.list_trades()
    return rows[0] if i is None else next(r for r in rows if r["id"] == i)


# ---------------------------------------------------------------- segments and style
def test_long_option_intraday():
    i = store.add_entry(E(strategy="Long call/put"), [opt("BUY", 75, 100), opt("SELL", 75, 130)])
    r = row(i)
    assert (r["segment"], r["style"], r["status"]) == ("FNO", "INTRADAY", "CLOSED")
    assert r["gross_pnl"] == pytest.approx(75 * 30) and r["avg_entry"] == 100 and r["avg_exit"] == 130
    assert r["dte"] == 5 and r["expiry"] == EXP.isoformat()
    legs = store.get_entry(i)["legs"]
    assert legs[0]["instrument"].startswith("NIFTY") and legs[0]["instrument"].endswith("24500CE")


def test_equity_unchanged_and_classified():
    i = store.add_entry({"trade_date": TODAY, "symbol": "LT", "exchange": "NSE", "product": "MIS"},
                        [{"leg_date": TODAY, "action": "BUY", "quantity": 10, "price": 100},
                         {"leg_date": TODAY, "action": "SELL", "quantity": 10, "price": 110}])
    r = row(i)
    assert (r["segment"], r["style"], r["gross_pnl"], r["dte"]) == ("EQ", "INTRADAY", 100, None)


def test_swing_when_held_overnight_and_override():
    i = store.add_entry(E(trade_date=D(3), product="NRML"),
                        [opt("BUY", 50, 80, d=D(3)), opt("SELL", 50, 95, d=D(1))])
    assert row(i)["style"] == "SWING" and row(i)["holding_days"] == 2
    store.update_entry(i, {**store.get_entry(i), "style_override": "INTRADAY"}, store.get_entry(i)["legs"])
    assert row(i)["style"] == "INTRADAY"
    store.update_entry(i, {**store.get_entry(i), "style_override": ""}, store.get_entry(i)["legs"])
    assert row(i)["style"] == "SWING"


def test_open_position_style_depends_on_age():
    today_open = store.add_entry(E(), [opt("BUY", 25, 50)])
    old_open = store.add_entry(E(trade_date=D(2), product="NRML"), [opt("BUY", 25, 50, d=D(2))])
    assert row(today_open)["style"] == "INTRADAY" and row(today_open)["status"] == "OPEN"
    assert row(old_open)["style"] == "SWING" and row(old_open)["status"] == "OPEN"


# ---------------------------------------------------------------- short options, futures, strategies
def test_short_option_pnl_sign():
    i = store.add_entry(E(strategy="Short option"), [opt("SELL", 75, 120, "PE", 24000), opt("BUY", 75, 90, "PE", 24000)])
    assert row(i)["gross_pnl"] == pytest.approx(75 * 30)  # sold high, bought back low = profit
    j = store.add_entry(E(), [opt("SELL", 75, 100, "PE", 24000), opt("BUY", 75, 160, "PE", 24000)])
    assert row(j)["gross_pnl"] == pytest.approx(-75 * 60)


def test_futures_long_and_short():
    f = dict(inst_type="FUT", expiry=EXP, strike=None)
    i = store.add_entry(E(strategy="Futures"), [dict(leg_date=TODAY, action="BUY", quantity=75, price=24500, **f),
                                                 dict(leg_date=TODAY, action="SELL", quantity=75, price=24560, **f)])
    assert row(i)["gross_pnl"] == pytest.approx(75 * 60)
    assert store.get_entry(i)["legs"][0]["instrument"].endswith("FUT")


def test_iron_condor_sums_per_instrument_and_uses_max_risk():
    legs = [opt("SELL", 75, 100, "CE", 24800), opt("BUY", 75, 40, "CE", 25000),
            opt("SELL", 75, 90, "PE", 24200), opt("BUY", 75, 35, "PE", 24000),
            opt("BUY", 75, 50, "CE", 24800), opt("SELL", 75, 15, "CE", 25000),
            opt("BUY", 75, 45, "PE", 24200), opt("SELL", 75, 10, "PE", 24000)]
    i = store.add_entry(E(strategy="Iron condor/butterfly", max_risk=9000), legs)
    r = row(i)
    # CE short: +50, CE long: -25, PE short: +45, PE long: -25  => +45 per unit
    assert r["gross_pnl"] == pytest.approx(75 * 45) and r["status"] == "CLOSED" and r["n_inst"] == 4
    assert r["avg_entry"] is None and r["risk"] == 9000
    assert r["r_multiple"] == pytest.approx(75 * 45 / 9000)


def test_strategy_open_until_every_contract_is_closed():
    legs = [opt("SELL", 75, 100, "CE", 24800), opt("BUY", 75, 40, "CE", 25000), opt("BUY", 75, 50, "CE", 24800)]
    i = store.add_entry(E(), legs)
    r = row(i)
    assert r["status"] == "OPEN" and r["open_insts"] == 1
    assert r["gross_pnl"] == pytest.approx(75 * 50)  # only the closed short leg is realised


def test_same_strike_different_expiry_are_separate_instruments():
    e2 = EXP + timedelta(days=7)
    i = store.add_entry(E(strategy="Spread"), [opt("BUY", 75, 100), opt("SELL", 75, 130, expiry=e2),
                                                opt("SELL", 75, 120), opt("BUY", 75, 110, expiry=e2)])
    assert row(i)["n_inst"] == 2 and row(i)["gross_pnl"] == pytest.approx(75 * (20 + 20))


def test_stop_loss_and_r_on_single_option():
    i = store.add_entry(E(stop_loss=80), [opt("BUY", 75, 100), opt("SELL", 75, 140)])
    assert row(i)["risk"] == pytest.approx(75 * 20) and row(i)["r_multiple"] == pytest.approx(2.0)


# ---------------------------------------------------------------- validation
@pytest.mark.parametrize("legs,msg", [
    ([opt("BUY", 75, 100, strike=None)], "Strike"),
    ([opt("BUY", 75, 100, strike=0)], "Strike"),
    ([opt("BUY", 75, 100, expiry=None)], "expiry"),
    ([opt("BUY", 75, 100, expiry="not a date")], "Expiry"),
    ([opt("BUY", 75, 100, expiry=D(1))], "after the contract"),
    ([opt("BUY", 75, 100, kind="XX")], "Instrument type"),
    ([opt("BUY", 75, 100, lot_size=-5)], "Lot size"),
    ([opt("BUY", 75, 100, lot_size=2.5)], "Lot size"),
    ([opt("BUY", 75, 100, instrument="../../x")], "Instrument name"),
    ([opt("BUY", 75, 100), opt("SELL", 150, 110)], "more than entry"),
])
def test_bad_fno_legs_rejected(legs, msg):
    with pytest.raises(ValueError, match=msg):
        store.add_entry(E(), legs)
    assert store.list_trades() == []


def test_mixing_equity_and_fno_rejected():
    eq = {"leg_date": TODAY, "action": "BUY", "quantity": 10, "price": 100}
    with pytest.raises(ValueError, match="Do not mix"):
        store.add_entry(E(), [opt("BUY", 75, 100), eq])


def test_fno_product_and_exchange_rules():
    with pytest.raises(ValueError, match="CNC"):
        store.add_entry(E(product="CNC"), [opt("BUY", 75, 100)])
    with pytest.raises(ValueError, match="exchange"):
        store.add_entry(E(exchange="NSE"), [opt("BUY", 75, 100)])


def test_stop_loss_not_allowed_on_multi_instrument_and_bad_strategy():
    legs = [opt("BUY", 75, 100, "CE", 24500), opt("SELL", 75, 50, "CE", 24800)]
    with pytest.raises(ValueError, match="single-instrument"):
        store.add_entry(E(stop_loss=60), legs)
    with pytest.raises(ValueError, match="Strategy"):
        store.add_entry(E(strategy="Moon shot"), legs)
    with pytest.raises(ValueError, match="Max risk"):
        store.add_entry(E(max_risk=-1), legs)
    with pytest.raises(ValueError, match="Style"):
        store.add_entry(E(style_override="WEEKLY"), legs)


def test_exit_more_than_entry_checked_per_instrument():
    # selling 75 of CE 24800 when only 75 of CE 24500 were bought is a short, not an over-exit: allowed
    store.add_entry(E(), [opt("BUY", 75, 100, "CE", 24500), opt("SELL", 75, 50, "CE", 24800)])
    with pytest.raises(ValueError, match="more than entry"):
        store.add_entry(E(), [opt("BUY", 75, 100, "CE", 24500), opt("SELL", 150, 110, "CE", 24500)])


def test_etf_rule_only_applies_to_equity():
    with pytest.raises(ValueError, match="ETF"):
        store.add_entry({"trade_date": TODAY, "symbol": "NIFTYBEES", "exchange": "NSE", "product": "CNC"},
                        [{"leg_date": TODAY, "action": "BUY", "quantity": 1, "price": 1}])


def test_sql_injection_in_fno_fields_is_inert():
    with pytest.raises(ValueError):
        store.add_entry(E(), [opt("BUY", 75, 100, instrument="X'); DROP TABLE journal_legs;--")])
    store.add_entry(E(), [opt("BUY", 75, 100)])
    assert len(store.list_trades()) == 1


# ---------------------------------------------------------------- filters, charges, update, delete
def test_list_trades_segment_and_style_filters():
    eq = {"trade_date": TODAY, "symbol": "LT", "exchange": "NSE", "product": "MIS"}
    store.add_entry(eq, [{"leg_date": TODAY, "action": "BUY", "quantity": 1, "price": 10},
                         {"leg_date": TODAY, "action": "SELL", "quantity": 1, "price": 11}])
    store.add_entry(E(trade_date=D(2), product="NRML"), [opt("BUY", 75, 10, d=D(2)), opt("SELL", 75, 12, d=D(1))])
    store.add_entry(E(), [opt("BUY", 75, 10), opt("SELL", 75, 12)])
    assert len(store.list_trades(segment="EQ")) == 1 and len(store.list_trades(segment="FNO")) == 2
    assert len(store.list_trades(style="SWING")) == 1 and len(store.list_trades(style="INTRADAY")) == 2
    assert len(store.list_trades(segment="FNO", style="INTRADAY")) == 1
    assert len(store.list_trades(segment="bogus")) == 3  # unknown filter values are ignored, never injected


def test_charges_roll_into_net_pnl_for_fno():
    i = store.add_entry(E(), [opt("BUY", 75, 100, charges=20), opt("SELL", 75, 110, charges=20)])
    store.set_contract_charges(i, "CN1", {"brokerage": 40, "stt": 12.5, "gst": 7.2})
    r = row(i)
    assert r["charges"] == pytest.approx(59.7) and r["net_pnl"] == pytest.approx(750 - 59.7)


def test_update_roundtrip_keeps_fno_fields():
    i = store.add_entry(E(strategy="Spread", max_risk=5000), [opt("BUY", 75, 100, lot_size=75), opt("SELL", 75, 60, "CE", 24800)])
    cur = store.get_entry(i)
    store.update_entry(i, cur, cur["legs"], cur["tags"])
    again = store.get_entry(i)
    assert again["strategy"] == "Spread" and again["max_risk"] == 5000
    assert [(l["inst_type"], l["strike"], l["lot_size"]) for l in again["legs"]] == [("CE", 24500, 75), ("CE", 24800, None)]
    store.delete_entry(i)
    assert store.list_trades() == []


# ---------------------------------------------------------------- migration from the previous schema
def test_migration_v4_to_v5_keeps_data_and_derives_new_columns(tmp_path, monkeypatch):
    db = tmp_path / "old" / "journal.db"
    monkeypatch.setattr(store, "DB", db)
    monkeypatch.setattr(store, "MIGRATIONS", store.MIGRATIONS[:4])
    old_views = store._VIEWS
    # build a v4 database with real data using only the first four migrations
    monkeypatch.setattr(store, "_VIEWS", [v for v in old_views][:0])
    db.parent.mkdir(parents=True)
    with store.connect() as con:
        con.execute("INSERT INTO journal_entries (trade_date,symbol,exchange,product,side,created_at,updated_at) "
                    "VALUES (?,?,?,?,?,?,?)", (TODAY.isoformat(), "LT", "NSE", "MIS", "BUY", "x", "x"))
        con.execute("INSERT INTO journal_legs (entry_id,leg_date,action,quantity,price,charges,created_at) VALUES (1,?,?,?,?,?,?)",
                    (TODAY.isoformat(), "BUY", 10, 100, 0, "x"))
        con.execute("INSERT INTO journal_legs (entry_id,leg_date,action,quantity,price,charges,created_at) VALUES (1,?,?,?,?,?,?)",
                    (TODAY.isoformat(), "SELL", 10, 112, 3, "x"))
    assert sqlite3.connect(db).execute("PRAGMA user_version").fetchone()[0] == 4
    monkeypatch.undo()  # back to the real migrations and views
    monkeypatch.setattr(store, "DB", db)
    r = store.list_trades()[0]
    assert (r["symbol"], r["segment"], r["style"], r["status"]) == ("LT", "EQ", "INTRADAY", "CLOSED")
    assert r["gross_pnl"] == 120 and r["charges"] == 3 and r["strategy"] == ""
    assert sqlite3.connect(db).execute("PRAGMA user_version").fetchone()[0] == len(store.MIGRATIONS)
    assert any((db.parent / "backups").glob("journal-*-premigration.db"))


# ---------------------------------------------------------------- independent oracle for multi-instrument P&L
def test_random_multi_leg_pnl_matches_independent_oracle():
    rnd = random.Random(7)
    for n in range(80):
        k = rnd.randint(1, 4)
        legs, want = [], 0.0
        for j in range(k):
            strike = 24000 + 100 * j
            kind = rnd.choice(["CE", "PE"])
            first = rnd.choice(["BUY", "SELL"])
            second = "SELL" if first == "BUY" else "BUY"
            q = rnd.randint(1, 4) * 25
            fills_open = [(rnd.randint(1, q), round(rnd.uniform(5, 300), 2))]
            fills_open.append((q - fills_open[0][0], round(rnd.uniform(5, 300), 2)))
            closed = rnd.randint(0, q)
            fills_close = [(closed, round(rnd.uniform(5, 300), 2))] if closed else []
            for qq, pp in fills_open:
                if qq:
                    legs.append(opt(first, qq, pp, kind, strike))
            for qq, pp in fills_close:
                legs.append(opt(second, qq, pp, kind, strike))
            if closed:
                avg_o = sum(a * b for a, b in fills_open) / q
                avg_c = fills_close[0][1]
                want += (avg_c - avg_o) * closed * (1 if first == "BUY" else -1)
        # the first leg must open the first instrument (it is, by construction)
        i = store.add_entry(E(symbol=f"N{n}"), legs)
        got = store.list_trades(symbol=f"N{n}")[0]
        assert (got["gross_pnl"] or 0.0) == pytest.approx(want, rel=1e-9, abs=1e-6)


# ---------------------------------------------------------------- Kite import (F&O) and merging
class FakeKite:
    def __init__(self, trades, instruments):
        self._t, self._i = trades, instruments

    def trades(self):
        return self._t

    def instruments(self, exch):
        return self._i


def kt(tid, sym, action, qty, price, ts, exch="NFO", prod="MIS"):
    return {"trade_id": tid, "tradingsymbol": sym, "exchange": exch, "product": prod, "transaction_type": action,
            "quantity": qty, "average_price": price, "fill_timestamp": ts}


INSTR = [{"tradingsymbol": "NIFTY25DEC24500CE", "name": "NIFTY", "instrument_type": "CE", "expiry": EXP,
          "strike": 24500.0, "lot_size": 75},
         {"tradingsymbol": "NIFTY25DEC24800CE", "name": "NIFTY", "instrument_type": "CE", "expiry": EXP,
          "strike": 24800.0, "lot_size": 75},
         {"tradingsymbol": "NIFTY25DECFUT", "name": "NIFTY", "instrument_type": "FUT", "expiry": EXP, "strike": 0.0, "lot_size": 75}]


def test_kite_import_fno_contract_details_and_idempotent():
    k = FakeKite([kt("1", "NIFTY25DEC24500CE", "BUY", 75, 100, "t1"), kt("2", "NIFTY25DEC24500CE", "SELL", 75, 130, "t2"),
                  kt("3", "NIFTY25DECFUT", "SELL", 75, 24500, "t3"), kt("4", "NIFTY25DECFUT", "BUY", 75, 24450, "t4")], INSTR)
    res = store.import_from_kite(k)
    assert res["trades"] == 2 and res["legs"] == 4 and not res.get("errors")
    rows = {r["avg_entry"]: r for r in store.list_trades()}
    r = rows[100]
    assert (r["symbol"], r["segment"], r["gross_pnl"]) == ("NIFTY", "FNO", 75 * 30)
    legs = store.get_entry(r["id"])["legs"]
    assert (legs[0]["instrument"], legs[0]["inst_type"], legs[0]["strike"], legs[0]["lot_size"]) == ("NIFTY25DEC24500CE", "CE", 24500.0, 75)
    assert store.import_from_kite(k)["legs"] == 0 and len(store.list_trades()) == 2  # idempotent


def test_kite_import_unknown_contract_is_reported_not_fatal():
    k = FakeKite([kt("1", "MYSTERY25DEC1CE", "BUY", 75, 10, "t1"), kt("2", "NIFTY25DEC24500CE", "BUY", 75, 100, "t2")], INSTR)
    res = store.import_from_kite(k)
    assert res["trades"] == 1 and any("MYSTERY" in m for m in res["errors"])


def test_kite_import_closing_fill_joins_carried_position():
    i = store.add_entry(E(trade_date=D(2), product="NRML"), [opt("BUY", 75, 100, d=D(2), instrument="NIFTY25DEC24500CE")])
    k = FakeKite([kt("9", "NIFTY25DEC24500CE", "SELL", 75, 125, "t1", prod="NRML")], INSTR)
    res = store.import_from_kite(k)
    assert res["trades"] == 0 and res["legs"] == 1 and len(store.list_trades()) == 1
    r = row(i)
    assert r["status"] == "CLOSED" and r["style"] == "SWING" and r["gross_pnl"] == 75 * 25


def test_kite_import_new_open_does_not_join_unrelated_open_position():
    store.add_entry(E(trade_date=D(2), product="NRML"), [opt("BUY", 75, 100, d=D(2), instrument="NIFTY25DEC24500CE")])
    k = FakeKite([kt("9", "NIFTY25DEC24500CE", "BUY", 75, 90, "t1", prod="NRML")], INSTR)  # adds, does not close
    assert store.import_from_kite(k)["trades"] == 1 and len(store.list_trades()) == 2


def test_kite_import_survives_instrument_list_failure():
    class Broken(FakeKite):
        def instruments(self, exch):
            raise RuntimeError("network")
    res = store.import_from_kite(Broken([kt("1", "NIFTY25DEC24500CE", "BUY", 75, 100, "t1")], INSTR))
    assert res["trades"] == 0 and res["errors"]


def test_merge_into_strategy_moves_everything_atomically(tmp_path):
    a = store.add_entry(E(), [opt("SELL", 75, 100, "CE", 24800, instrument="C24800", source_key="kite-fill:1"),
                              opt("BUY", 75, 60, "CE", 24800, instrument="C24800", source_key="kite-fill:2")],
                        {"setup": ["Range"]})
    b = store.add_entry(E(), [opt("BUY", 75, 40, "CE", 25000, instrument="C25000"), opt("SELL", 75, 20, "CE", 25000, instrument="C25000")],
                        {"mistake": ["Oversized"]})
    store.set_contract_charges(b, "CN", {"brokerage": 40})
    keep = store.merge_entries([a, b], "Spread")
    assert keep == a and [r["id"] for r in store.list_trades()] == [a]
    r = row(a)
    assert r["n_inst"] == 2 and r["strategy"] == "Spread" and r["gross_pnl"] == pytest.approx(75 * (40 - 20))
    assert r["charges"] == 40 and r["setups"] == "Range" and r["mistakes"] == "Oversized"
    assert len(store.get_entry(a)["legs"]) == 4


def test_merge_rejects_bad_input_and_changes_nothing():
    a = store.add_entry(E(), [opt("BUY", 75, 100)])
    eq = store.add_entry({"trade_date": TODAY, "symbol": "LT", "exchange": "NSE", "product": "MIS"},
                         [{"leg_date": TODAY, "action": "BUY", "quantity": 1, "price": 1}])
    b = store.add_entry(E(symbol="BANKNIFTY"), [opt("BUY", 30, 100)])
    for ids, msg in (([a], "at least two"), ([a, eq], "Only F&O"), ([a, b], "same underlying"), ([a, 9999], "not found")):
        with pytest.raises(ValueError, match=msg):
            store.merge_entries(ids)
    assert len(store.list_trades()) == 3


def test_merge_that_fails_validation_deletes_nothing():
    a = store.add_entry(E(), [opt("BUY", 75, 100, instrument="X1")])
    b = store.add_entry(E(), [opt("SELL", 75, 100, instrument="X2")])
    with pytest.raises(ValueError, match="Strategy"):
        store.merge_entries([a, b], "Moon shot")
    assert len(store.list_trades()) == 2 and len(store.get_entry(b)["legs"]) == 1


def test_charges_breakdown_can_follow_a_filter():
    a = store.add_entry(E(), [opt("BUY", 75, 100), opt("SELL", 75, 110)])
    b = store.add_entry({"trade_date": TODAY, "symbol": "LT", "exchange": "NSE", "product": "MIS"},
                        [{"leg_date": TODAY, "action": "BUY", "quantity": 1, "price": 10},
                         {"leg_date": TODAY, "action": "SELL", "quantity": 1, "price": 12}])
    store.set_contract_charges(a, "N1", {"brokerage": 40, "stt": 10})
    store.set_contract_charges(b, "N2", {"brokerage": 20})
    assert store.charges_breakdown()["brokerage"] == 60
    assert store.charges_breakdown(entry_ids=[a])["brokerage"] == 40 and store.charges_breakdown(entry_ids=[b])["stt"] == 0
    assert sum(store.charges_breakdown(entry_ids=[]).values()) == 0
