"""Creating journal trades from a contract note for a day that was never journaled."""
from datetime import date

import pytest

from journal import contract_note as cn
from journal import store


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB", tmp_path / "data" / "journal.db")
    store._META_CACHE.clear()


def note():
    secs = [cn.Security("INE000000001", "ABC", 10, 1000.0, 10, 1100.0, 1.0),   # intraday round trip
            cn.Security("INE000000002", "XYZ", 5, 500.0, 0, 0.0, 0.5),          # bought, still open
            cn.Security("INE000000003", "OLD", 0, 0.0, 4, 400.0, 0.4),          # sold older holdings
            cn.Security("INE000000004", "PART", 10, 1000.0, 6, 700.0, 0.8)]     # partial exit
    ch = dict.fromkeys(cn.CHARGE_KINDS, 0.0)
    ch.update(brokerage=3.0, stt=2.0)
    return cn.Note("CNT-1", date(2026, 12, 10), secs, ch)


def test_proposals():
    props, skipped = cn.proposals(note())
    assert {p["symbol"]: p["product"] for p in props} == {"ABC": "MIS", "XYZ": "CNC"}
    assert {s["symbol"] for s in skipped} == {"OLD", "PART"}
    abc = [p for p in props if p["symbol"] == "ABC"][0]["legs"]
    assert [l["action"] for l in abc] == ["BUY", "SELL"] and abc[0]["price"] == 100.0 and abc[1]["price"] == 110.0


def test_create_missing_adds_trades_and_charges_and_is_idempotent():
    n = note()
    res = cn.create_missing(n)
    assert set(res["created"]) == {"ABC", "XYZ"}
    rows = {r["symbol"]: r for r in store.list_trades()}
    assert rows["ABC"]["status"] == "CLOSED" and round(rows["ABC"]["gross_pnl"]) == 100
    assert rows["ABC"]["charges"] > 0                      # charges attached from the note
    assert rows["XYZ"]["status"] == "OPEN"
    assert cn.create_missing(n)["created"] == []           # second run creates nothing
    assert len(store.list_trades()) == 2
