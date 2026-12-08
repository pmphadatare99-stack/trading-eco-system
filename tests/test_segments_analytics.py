r"""Segment/style analytics tests (temp database only)."""
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from journal import analytics as an, store  # noqa: E402

TODAY = date.today()
D = lambda n: TODAY - timedelta(days=n)  # noqa: E731


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB", tmp_path / "data" / "journal.db")


def eq(day, exit_day, buy, sell, sym="LT", qty=10, **kw):
    store.add_entry({"trade_date": day, "symbol": sym, "exchange": "NSE", "product": "MIS" if day == exit_day else "CNC", **kw},
                    [{"leg_date": day, "action": "BUY", "quantity": qty, "price": buy},
                     {"leg_date": exit_day, "action": "SELL", "quantity": qty, "price": sell}])


def fno(day, exit_day, buy, sell, dte=3, strike=24500, qty=75, strategy="Long call/put", **kw):
    ex = day + timedelta(days=dte)
    store.add_entry({"trade_date": day, "symbol": "NIFTY", "exchange": "NFO", "product": "MIS" if day == exit_day else "NRML",
                     "strategy": strategy, **kw},
                    [{"leg_date": day, "action": "BUY", "quantity": qty, "price": buy, "inst_type": "CE", "strike": strike, "expiry": ex},
                     {"leg_date": exit_day, "action": "SELL", "quantity": qty, "price": sell, "inst_type": "CE", "strike": strike, "expiry": ex}])


def seed():
    eq(D(9), D(9), 100, 110)            # equity intraday  +100
    eq(D(8), D(8), 100, 95)             # equity intraday   -50
    eq(D(7), D(4), 100, 130)            # equity swing     +300
    fno(D(6), D(6), 100, 120, dte=0)    # F&O intraday expiry day  +1500
    fno(D(5), D(5), 100, 90, dte=2)     # F&O intraday    -750
    fno(D(3), D(1), 100, 140, dte=9)    # F&O swing       +3000


def test_buckets_and_counts():
    seed()
    df = an.load()
    assert sorted(df["bucket"].unique()) == sorted(an.BUCKETS)
    cmp_ = an.compare(df)
    assert list(cmp_.index) == an.BUCKETS + ["All"]
    assert cmp_.loc["Equity · Intraday", "Trades"] == 2 and cmp_.loc["Equity · Intraday", "Net P&L"] == 50
    assert cmp_.loc["Equity · Swing", "Net P&L"] == 300
    assert cmp_.loc["F&O · Intraday", "Net P&L"] == 750 and cmp_.loc["F&O · Intraday", "Win rate %"] == 50
    assert cmp_.loc["F&O · Swing", "Net P&L"] == 3000
    assert cmp_.loc["All", "Trades"] == 6 and cmp_.loc["All", "Net P&L"] == 4100


def test_subset_filters_match_totals():
    seed()
    df = an.load()
    assert an.kpis(an.subset(df, "EQ"))["net_pnl"] == 350
    assert an.kpis(an.subset(df, "FNO"))["net_pnl"] == 3750
    assert an.kpis(an.subset(df, "FNO", "INTRADAY"))["net_pnl"] == 750
    assert an.kpis(an.subset(df, "ALL", "SWING"))["net_pnl"] == 3300
    assert an.subset(df, "ALL", "ALL").shape == df.shape
    assert an.subset(df, "EQ", "SWING")["symbol"].tolist() == ["LT"]
    assert sum(an.kpis(an.subset(df, s, st))["net_pnl"] for s in ("EQ", "FNO") for st in ("INTRADAY", "SWING")) == 4100


def test_segment_stats_are_independent():
    seed()
    df = an.load()
    k_eq, k_fo = an.kpis(an.subset(df, "EQ")), an.kpis(an.subset(df, "FNO"))
    assert k_eq["trades"] == 3 and k_fo["trades"] == 3
    assert k_eq["win_rate"] == pytest.approx(200 / 3) and k_fo["win_rate"] == pytest.approx(200 / 3)
    assert k_eq["profit_factor"] == pytest.approx(400 / 50) and k_fo["profit_factor"] == pytest.approx(4500 / 750)


def test_dte_and_strategy_breakdowns():
    seed()
    d = an.by_dte(an.load())
    assert list(d.index) == ["Expiry day", "1-2 days", "8+ days"]
    assert d.loc["Expiry day", "Net P&L"] == 1500 and d.loc["1-2 days", "Net P&L"] == -750 and d.loc["8+ days", "Net P&L"] == 3000
    s = an.by_strategy(an.load())
    assert list(s.index) == ["Long call/put"] and s.loc["Long call/put", "Trades"] == 3


def test_open_trades_excluded_and_empty_safe():
    assert an.load().empty and an.compare(an.load()).empty and an.subset(an.load(), "FNO").empty
    store.add_entry({"trade_date": TODAY, "symbol": "NIFTY", "exchange": "NFO", "product": "MIS"},
                    [{"leg_date": TODAY, "action": "BUY", "quantity": 75, "price": 10, "inst_type": "CE", "strike": 24500, "expiry": TODAY + timedelta(days=3)}])
    assert an.load().empty and len(an.load(closed_only=False)) == 1


def test_charges_columns_flow_into_compare():
    fno(D(2), D(2), 100, 120, dte=2)
    i = store.list_trades()[0]["id"]
    store.set_contract_charges(i, "CN", {"brokerage": 40, "stt": 60})
    c = an.compare(an.load())
    assert c.loc["F&O · Intraday", "Charges"] == 100 and c.loc["F&O · Intraday", "Net P&L"] == 1400
    assert c.loc["F&O · Intraday", "Charges % of gross"] == pytest.approx(100 / 1500 * 100)
