"""Behavioural analytics: sample-size guards, tilt / overtrading / stop-loss logic, and card escaping."""
import pandas as pd

from journal import analytics as an


def frame(pnls, **cols):
    n = len(pnls)
    d = pd.DataFrame({"id": range(n), "net_pnl": pnls, "gross_pnl": pnls,
                      "trade_date": pd.to_datetime("2026-01-01") + pd.to_timedelta(range(n), unit="D"),
                      "close_date": pd.to_datetime("2026-01-01") + pd.to_timedelta(range(n), unit="D"),
                      "mistakes": None, "emotions": None, "stop_loss": 1.0, "rating": 3, "holding_days": 0,
                      "weekday": "Monday", "r_multiple": None})
    for k, v in cols.items():
        d[k] = v
    return d


def kp(d):
    return an.kpis(d)


def test_no_notes_from_tiny_samples():
    d = frame([100, -50])
    assert an.coach_notes(d, kp(d)) == []
    assert an.mistake_split(d).empty and an.sequence_effect(d).empty


def test_mistake_cost_detected():
    d = frame([100] * 5 + [-200] * 5, mistakes=[None] * 5 + ["Chased entry"] * 5)
    notes = an.coach_notes(d, kp(d))
    assert notes[0]["level"] == "risk" and "rule-breaking" in notes[0]["title"].lower()
    assert an.mistake_split(d).loc["With a mistake", "Avg P&L"] == -200


def test_tilt_after_loss():
    pnls = [100, -100, -100, 100, -100, -100, 100, -100, -100, 100, 100, -100] * 2
    d = frame(pnls)
    sq = an.sequence_effect(d)
    assert set(sq.index) == {"After a win", "After a loss", "After 2+ losses"}
    assert sq.loc["After 2+ losses", "Trades"] > 0


def test_stop_loss_effect_and_note():
    d = frame([50] * 5 + [-80] * 5, stop_loss=[1.0] * 5 + [None] * 5)
    assert an.stop_loss_effect(d).loc["No stop-loss", "Avg P&L"] == -80
    assert any("stop-loss" in n["title"].lower() for n in an.coach_notes(d, kp(d)))


def test_overtrading_buckets():
    days = pd.to_datetime(["2026-01-01"] * 5 + ["2026-01-02"] * 5 + ["2026-01-03"] + ["2026-01-04"])
    d = frame([-10] * 5 + [-10] * 5 + [50, 60], trade_date=days, close_date=days)
    ot = an.overtrading(d)
    assert ot.loc["5+ trades", "Days"] == 2 and ot.loc["1 trade", "Avg day P&L"] == 55


def test_holding_and_distribution_guards():
    d = frame([10, -10, 10, -10, 10, -10, 10, -10], holding_days=[1, 5, 1, 5, 1, 5, 1, 5])
    assert an.holding_split(d).loc["Losers", "Avg holding (days)"] == 5
    assert not an.pnl_distribution(d).empty and an.pnl_distribution(d.head(5)).empty
    assert an.holding_split(frame([1, 2])).empty


def test_scorecard_and_calendar():
    d = frame([10, -10, 5, 7, -3, 2])
    sc = an.behaviour_scorecard(d, kp(d))
    assert sc["mistake_free_pct"] == 100 and sc["avg_rating"] is None and sc["max_trades_day"] == 1
    assert not an.calendar_frame(d).empty


def test_coach_card_escapes_user_text(monkeypatch):
    from dashboard import ui
    seen = []
    monkeypatch.setattr(ui.st, "html", lambda h: seen.append(h))
    ui.coach_card("risk", "<img src=x onerror=alert(1)>", "<script>x</script>", "<b>y</b>")
    assert "<img" not in seen[0] and "<script>" not in seen[0] and "&lt;script&gt;" in seen[0]
