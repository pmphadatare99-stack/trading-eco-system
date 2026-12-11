"""Price candles around a journal trade, from Yahoo Finance (yfinance). Read-only; no account data is sent,
only the market symbol (e.g. INDIGO.NS) and a date range.

Yahoo limits: 1-minute candles for about the last 7 days, 5-minute for about 60 days, daily for years. Yahoo has
stocks and indices but NOT individual option/futures contracts, so F&O trades are charted on the underlying.
The functions here are pure apart from fetch(), so the window logic is testable without a network.
"""
import re
from datetime import date, datetime, timedelta

import pandas as pd

INDEX_MAP = {"NIFTY": "^NSEI", "NIFTY50": "^NSEI", "BANKNIFTY": "^NSEBANK", "FINNIFTY": "NIFTY_FIN_SERVICE.NS",
             "MIDCPNIFTY": "NIFTY_MID_SELECT.NS", "SENSEX": "^BSESN", "BANKEX": "BSE-BANK.BO"}
_SYM_RE = re.compile(r"^[A-Z0-9&_\-]{1,30}$")
INTRADAY_DAYS = 58     # Yahoo keeps 5-minute candles ~60 days
PAD = timedelta(minutes=45)


def yahoo_symbol(symbol: str, exchange: str = "NSE") -> str:
    s = (symbol or "").strip().upper()
    if not _SYM_RE.fullmatch(s):
        raise ValueError("Unsupported symbol for charts.")
    if s in INDEX_MAP:
        return INDEX_MAP[s]
    return f"{s}.BO" if exchange in ("BSE", "BFO") else f"{s}.NS"


def plan(entry: dict, today: date | None = None) -> dict:
    """Which candles to fetch for a trade: interval, start/end (dates), and whether it is an intraday view.
    Same-day trades within Yahoo's ~60-day window get 5-minute candles; anything else gets daily candles."""
    today = today or date.today()
    days = sorted(date.fromisoformat(str(l["leg_date"])[:10]) for l in entry["legs"])
    first, last = days[0], days[-1]
    if first == last and (today - first).days <= INTRADAY_DAYS:
        return {"interval": "5m", "start": first, "end": first + timedelta(days=1), "intraday": True}
    return {"interval": "1d", "start": first - timedelta(days=20), "end": min(today, last + timedelta(days=10)) + timedelta(days=1),
            "intraday": False}


def fetch(ysym: str, start: date, end: date, interval: str) -> pd.DataFrame:
    """Candles with columns Time, Open, High, Low, Close (Time in Indian time, no tz). Raises on network errors."""
    import yfinance as yf
    h = yf.Ticker(ysym).history(start=start.isoformat(), end=end.isoformat(), interval=interval, auto_adjust=False)
    if h is None or h.empty:
        return pd.DataFrame(columns=["Time", "Open", "High", "Low", "Close"])
    idx = h.index
    if getattr(idx, "tz", None) is not None:
        idx = idx.tz_convert("Asia/Kolkata").tz_localize(None)
    return pd.DataFrame({"Time": idx, "Open": h["Open"].to_numpy(), "High": h["High"].to_numpy(),
                         "Low": h["Low"].to_numpy(), "Close": h["Close"].to_numpy()}).dropna()


def fills(entry: dict) -> pd.DataFrame:
    """One row per fill: Time (None when unknown), Action, Qty, Price, Label, Contract (F&O) - for chart markers."""
    rows = []
    for l in entry["legs"]:
        t = None
        if l.get("fill_time"):
            t = datetime.combine(date.fromisoformat(str(l["leg_date"])[:10]),
                                 datetime.strptime(l["fill_time"], "%H:%M:%S").time())
        kind = l.get("inst_type") or "EQ"
        contract = "" if kind == "EQ" else (f"{kind} {l['strike']:g}" if l.get("strike") else kind)
        rows.append({"Time": t, "Day": str(l["leg_date"])[:10], "Action": l["action"], "Qty": l["quantity"],
                     "Price": l["price"], "Contract": contract,
                     "Label": f"{l['action']} {l['quantity']} {contract + ' ' if contract else ''}@ {l['price']:,.2f}"})
    return pd.DataFrame(rows)


def fills_from_kite(trades: list[dict], tradingsymbol: str, contract: str = "") -> pd.DataFrame:
    """Today's Kite fills for one position, in the same shape as fills(). `contract` labels F&O fills (e.g. 'CE 24000')."""
    from journal.store import _kite_time
    rows = []
    for t in trades:
        if t.get("tradingsymbol") != tradingsymbol:
            continue
        ft = _kite_time(t)
        ts = t.get("fill_timestamp") or t.get("order_timestamp")
        day = (ts.date() if hasattr(ts, "date") else date.fromisoformat(str(ts)[:10])) if ts else date.today()
        when = datetime.combine(day, datetime.strptime(ft, "%H:%M:%S").time()) if ft else None
        q, p = int(t["quantity"]), float(t["average_price"])
        rows.append({"Time": when, "Day": day.isoformat(), "Action": t["transaction_type"], "Qty": q, "Price": p,
                     "Contract": contract, "Label": f"{t['transaction_type']} {q} {contract + ' ' if contract else ''}@ {p:,.2f}"})
    return pd.DataFrame(rows, columns=["Time", "Day", "Action", "Qty", "Price", "Contract", "Label"])


def markers(f: pd.DataFrame, minutes: int = 5) -> pd.DataFrame:
    """Timed fills grouped per side per candle (many small fills in one candle -> one marker at the weighted price)."""
    t = f.dropna(subset=["Time"]) if not f.empty else f
    if t.empty:
        return t
    t = t.assign(Bucket=pd.to_datetime(t["Time"]).dt.floor(f"{minutes}min"), V=t["Qty"] * t["Price"])
    g = t.groupby(["Action", "Bucket", "Contract"], as_index=False).agg(
        Time=("Time", "min"), Qty=("Qty", "sum"), V=("V", "sum"), Fills=("Qty", "size"))
    g["Price"] = g["V"] / g["Qty"]
    g["Label"] = g.apply(lambda r: f"{r['Action']} {int(r['Qty'])} {r['Contract'] + ' ' if r['Contract'] else ''}"
                                   f"@ {r['Price']:,.2f}" + (f" ({int(r['Fills'])} fills)" if r["Fills"] > 1 else ""), axis=1)
    return g.drop(columns=["V", "Bucket"]).sort_values("Time").reset_index(drop=True)


def crop(c: pd.DataFrame, f: pd.DataFrame, intraday: bool) -> pd.DataFrame:
    """Intraday: keep from 45 min before the first fill to 45 min after the last (whole session if no times)."""
    if c.empty or not intraday or f.empty or f["Time"].isna().all():
        return c
    lo, hi = f["Time"].min() - PAD, f["Time"].max() + PAD
    out = c[(c["Time"] >= lo) & (c["Time"] <= hi)]
    return out if len(out) >= 3 else c


def averages(f: pd.DataFrame) -> dict:
    """Quantity-weighted average buy / sell price."""
    out = {}
    for side in ("BUY", "SELL"):
        s = f[f["Action"] == side]
        if not s.empty:
            out[side] = float((s["Qty"] * s["Price"]).sum() / s["Qty"].sum())
    return out


def execution_stats(c: pd.DataFrame, f: pd.DataFrame) -> dict | None:
    """Equity only: where your average entry/exit sat inside the charted range (0% = low, 100% = high),
    and how much of the high-low range the trade captured."""
    if c.empty or f.empty or (f["Contract"] != "").any():
        return None
    hi, lo = float(c["High"].max()), float(c["Low"].min())
    if hi <= lo:
        return None
    av = averages(f)
    pos = lambda p: (p - lo) / (hi - lo) * 100  # noqa: E731
    out = {"high": hi, "low": lo}
    if "BUY" in av:
        out["buy_pos"] = pos(av["BUY"])
    if "SELL" in av:
        out["sell_pos"] = pos(av["SELL"])
    if "BUY" in av and "SELL" in av:  # long or short, the profit per share is always sell - buy
        out["captured_pct"] = (av["SELL"] - av["BUY"]) / (hi - lo) * 100
    return out
