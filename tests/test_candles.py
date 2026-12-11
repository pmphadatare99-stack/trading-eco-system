"""Fill times and the price-chart helpers (no network: fetch() is not called here)."""
from datetime import date, datetime, time

import pandas as pd
import pytest

from journal import candles, store

TODAY = date.today()


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB", tmp_path / "data" / "journal.db")
    store._META_CACHE.clear()


def E():
    return {"trade_date": TODAY, "symbol": "INDIGO", "exchange": "NSE", "product": "MIS"}


@pytest.mark.parametrize("v,want", [("09:21", "09:21:00"), ("09:21:05", "09:21:05"), (time(14, 3), "14:03:00"),
                                    ("2026-12-11 09:21:05", "09:21:05"), (datetime(2026, 1, 1, 10, 0, 7), "10:00:07"),
                                    (None, None), ("", None)])
def test_fill_time_parsing(v, want):
    assert store._fill_time(v) == want


@pytest.mark.parametrize("bad", ["25:00", "9am", "12:61", "1;DROP TABLE x"])
def test_fill_time_rejects_junk(bad):
    with pytest.raises(ValueError):
        store._fill_time(bad)


def test_fill_time_saved_and_kept_on_edit():
    i = store.add_entry(E(), [dict(leg_date=TODAY, action="BUY", quantity=10, price=100, fill_time="09:30"),
                              dict(leg_date=TODAY, action="SELL", quantity=10, price=110)])
    e = store.get_entry(i)
    assert [l["fill_time"] for l in e["legs"]] == ["09:30:00", None]
    store.update_entry(i, e, e["legs"], e["tags"])
    assert store.get_entry(i)["legs"][0]["fill_time"] == "09:30:00"


class FakeKite:
    def __init__(self, t):
        self.t = t

    def trades(self):
        return self.t


def kt(tid, side, ts):
    return {"trade_id": tid, "tradingsymbol": "INDIGO", "exchange": "NSE", "product": "MIS", "transaction_type": side,
            "quantity": 10, "average_price": 100.0, "fill_timestamp": ts}


def test_import_saves_times_and_backfills_old_fills():
    store.import_from_kite(FakeKite([kt("1", "BUY", "2026-12-11 09:21:05"), kt("2", "SELL", "junk")]))
    legs = store.get_entry(store.list_trades()[0]["id"])["legs"]
    assert {l["source_key"]: l["fill_time"] for l in legs} == {"kite-fill:1": "09:21:05", "kite-fill:2": None}
    store.import_from_kite(FakeKite([kt("1", "BUY", "2026-12-11 09:21:05"), kt("2", "SELL", "2026-12-11 10:00:00")]))
    legs = store.get_entry(store.list_trades()[0]["id"])["legs"]
    assert {l["source_key"]: l["fill_time"] for l in legs} == {"kite-fill:1": "09:21:05", "kite-fill:2": "10:00:00"}
    assert len(legs) == 2


def test_yahoo_symbol():
    assert candles.yahoo_symbol("INDIGO") == "INDIGO.NS"
    assert candles.yahoo_symbol("NIFTY", "NFO") == "^NSEI"
    assert candles.yahoo_symbol("RELIANCE", "BSE") == "RELIANCE.BO"
    with pytest.raises(ValueError):
        candles.yahoo_symbol("../etc")


def test_plan_intraday_vs_daily():
    e = {"legs": [{"leg_date": "2026-12-10"}, {"leg_date": "2026-12-10"}]}
    assert candles.plan(e, today=date(2026, 12, 11))["interval"] == "5m"
    assert candles.plan(e, today=date(2027, 6, 1))["interval"] == "1d"      # too old for 5-minute candles
    swing = {"legs": [{"leg_date": "2026-12-01"}, {"leg_date": "2026-12-05"}]}
    assert candles.plan(swing, today=date(2026, 12, 11))["interval"] == "1d"


def candles_df():
    t = pd.date_range("2026-12-10 09:15", periods=75, freq="5min")
    return pd.DataFrame({"Time": t, "Open": 100.0, "High": 110.0, "Low": 90.0, "Close": 101.0})


def test_crop_and_execution_stats():
    e = {"legs": [{"leg_date": "2026-12-10", "action": "BUY", "quantity": 10, "price": 95.0, "fill_time": "10:00:00"},
                  {"leg_date": "2026-12-10", "action": "SELL", "quantity": 10, "price": 105.0, "fill_time": "11:00:00"}]}
    f = candles.fills(e)
    c = candles.crop(candles_df(), f, intraday=True)
    assert c["Time"].min() >= pd.Timestamp("2026-12-10 09:15") and c["Time"].max() <= pd.Timestamp("2026-12-10 11:45")
    s = candles.execution_stats(c, f)
    assert round(s["buy_pos"]) == 25 and round(s["sell_pos"]) == 75 and round(s["captured_pct"]) == 50


def test_fno_has_no_execution_stats_on_underlying():
    e = {"legs": [{"leg_date": "2026-12-10", "action": "BUY", "quantity": 75, "price": 120.0, "inst_type": "CE",
                   "strike": 24000.0, "fill_time": "10:00:00"}]}
    f = candles.fills(e)
    assert f.loc[0, "Contract"] == "CE 24000" and candles.execution_stats(candles_df(), f) is None


def test_chart_builds_for_all_cases():
    from dashboard import ui
    timed = candles.fills({"legs": [{"leg_date": "2026-12-10", "action": "BUY", "quantity": 1, "price": 95.0,
                                     "fill_time": "10:00:00"}]})
    untimed = candles.fills({"legs": [{"leg_date": "2026-12-10", "action": "BUY", "quantity": 1, "price": 95.0}]})
    for f, on_price in ((timed, True), (untimed, True), (timed, False)):
        assert ui.candle_chart(candles_df(), f, True, on_price, "t").to_dict()


def test_markers_group_fills_per_candle():
    e = {"legs": [{"leg_date": "2026-12-10", "action": "BUY", "quantity": 100, "price": 100.0, "fill_time": "10:00:05"},
                  {"leg_date": "2026-12-10", "action": "BUY", "quantity": 300, "price": 104.0, "fill_time": "10:03:59"},
                  {"leg_date": "2026-12-10", "action": "BUY", "quantity": 50, "price": 99.0, "fill_time": "10:05:00"},
                  {"leg_date": "2026-12-10", "action": "SELL", "quantity": 450, "price": 110.0, "fill_time": "10:04:00"}]}
    m = candles.markers(candles.fills(e))
    assert len(m) == 3                                         # two BUY candles + one SELL
    first = m[(m["Action"] == "BUY")].iloc[0]
    assert first["Qty"] == 400 and first["Price"] == 103.0 and "(2 fills)" in first["Label"]
