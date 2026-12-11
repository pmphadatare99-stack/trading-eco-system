"""Positions page renders for open/closed/F&O positions, no positions, and a logged-out session."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

PAGE = str(Path(__file__).resolve().parent.parent / "dashboard" / "positions.py")


def pos(sym, exch, prod, qty, avg, ltp, pnl, real, unreal, bq, sq, bp, sp, mult=1):
    return {"tradingsymbol": sym, "exchange": exch, "product": prod, "quantity": qty, "average_price": avg,
            "last_price": ltp, "pnl": pnl, "m2m": pnl, "realised": real, "unrealised": unreal, "buy_quantity": bq,
            "sell_quantity": sq, "buy_price": bp, "sell_price": sp, "multiplier": mult}


class Fake:
    def __init__(self, net, fills=None):
        self.net, self.fills = net, fills or []

    def positions(self):
        return {"net": self.net, "day": self.net}

    def trades(self):
        return self.fills

    def instruments(self, exch):
        return [{"tradingsymbol": "NIFTY26DEC24000CE", "name": "NIFTY", "instrument_type": "CE", "strike": 24000.0,
                 "expiry": None, "lot_size": 75}]


CALLS = []


def fake_candles(ysym, start, end, interval):
    import pandas as pd
    CALLS.append(ysym)
    t = pd.date_range(f"{start} 09:15", periods=75, freq="5min")
    return pd.DataFrame({"Time": t, "Open": 100.0, "High": 110.0, "Low": 90.0, "Close": 105.0})


def run(monkeypatch, kite):
    import core.kite_client as kc
    monkeypatch.setattr(kc, "get_kite", kite)
    import streamlit as st
    from dashboard import ui
    from journal import store
    monkeypatch.setattr(ui, "candles_cached", fake_candles)   # never call Yahoo from tests
    store._META_CACHE.clear()
    st.cache_data.clear()  # the page caches positions for 15 s; each test needs its own data
    at = AppTest.from_file(PAGE, default_timeout=60)
    return at.run()


def test_renders_open_and_closed(monkeypatch):
    net = [pos("INDIGO", "NSE", "MIS", 0, 0, 5780, 70172, 70172, 0, 800, 800, 5692.28, 5780),
           pos("TCS", "NSE", "MIS", 100, 2700, 2690, -1000, 0, -1000, 100, 0, 2700, 0),
           pos("NIFTY26DEC24000CE", "NFO", "NRML", -75, 120, 100, 1500, 0, 1500, 0, 75, 0, 120)]
    at = run(monkeypatch, lambda: Fake(net))
    assert not at.exception
    assert any("MIS" in w.value for w in at.warning)          # open MIS warning
    assert len(at.dataframe) == 2                              # open + closed tables


def test_no_positions(monkeypatch):
    at = run(monkeypatch, lambda: Fake([]))
    assert not at.exception and not at.dataframe


def test_logged_out(monkeypatch):
    def boom():
        raise SystemExit("no token")
    at = run(monkeypatch, boom)
    assert not at.exception


def test_realised_split_ignores_kites_fields(monkeypatch):
    """Kite sends realised = 0 and the whole P&L as unrealised for closed intraday positions; we fix the split."""
    net = [pos("INDIGO", "NSE", "MIS", 0, 0, 5780, 70176, 0, 70176, 800, 800, 5692.28, 5780),        # closed
           pos("TCS", "NSE", "MIS", 50, 2700, 2690, 500, 0, 500, 100, 50, 2700, 2720)]               # half closed
    at = run(monkeypatch, lambda: Fake(net))
    assert not at.exception
    m = {x.label: x.value for x in at.metric}
    # INDIGO all realised (70,176) + TCS 50 x (2720-2700) = 1,000 realised; TCS remaining 500-1000 = -500 open
    assert m["Realised"] == "+₹71,176" and m["Unrealised (open)"] == "−₹500"


def test_chart_for_equity_and_fno(monkeypatch):
    from datetime import date
    d = date.today().isoformat()
    fills = [{"trade_id": "1", "tradingsymbol": "INDIGO", "exchange": "NSE", "product": "MIS", "transaction_type": "BUY",
              "quantity": 10, "average_price": 95.0, "fill_timestamp": f"{d} 10:00:00"},
             {"trade_id": "2", "tradingsymbol": "INDIGO", "exchange": "NSE", "product": "MIS", "transaction_type": "SELL",
              "quantity": 10, "average_price": 108.0, "fill_timestamp": f"{d} 11:00:00"}]
    net = [pos("INDIGO", "NSE", "MIS", 0, 0, 108, 130, 0, 130, 10, 10, 95, 108),
           pos("NIFTY26DEC24000CE", "NFO", "NRML", -75, 120, 100, 50, 0, 50, 0, 75, 0, 120)]
    CALLS.clear()
    at = run(monkeypatch, lambda: Fake(net, fills))
    assert not at.exception
    assert CALLS == ["INDIGO.NS"]                               # largest |P&L| position charted first
    assert any("bought at 25%" in c.value for c in at.caption)  # 95 in a 90-110 range
    at.selectbox(key="pos_chart").set_value(1).run()
    assert not at.exception and CALLS[-1] == "^NSEI"           # option charted on its underlying
    assert any("underlying" in c.value for c in at.caption)
