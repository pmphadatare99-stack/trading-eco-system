"""Zerodha equity contract note (PDF) -> per-trade taxes & charges in the journal.

A contract note lists charges for the whole day. We split them per symbol like this:
  * brokerage                    exact per symbol (brokerage/share x quantity from the securities table)
  * GST                          by each symbol's share of (brokerage + exchange + SEBI fees)
  * stamp duty                   by share of buy value (it is charged on buys only)
  * STT, exchange, SEBI, clearing  by share of traded value (buy + sell)
ETF shares are dropped (ETFs are not journaled). The note's own totals are cross-checked
(charges must equal pay-in minus net receivable) and anything that doesn't add up is rejected.

The PDF password (your PAN) is only used to open the file in memory; it is never stored or logged.
"""
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime

from journal import store

MAX_PDF_BYTES = 10 * 1024 * 1024
CHARGE_KINDS = ["brokerage", "exchange", "clearing", "gst", "stt", "sebi", "stamp"]

_LABELS = [  # (kind, regex on the line's label)
    ("brokerage", r"Taxable value of Supply \(Brokerage\)"),
    ("exchange", r"Exchange transaction charges"),
    ("clearing", r"Clearing charges"),
    ("gst", r"^\s*(?:CGST|SGST|IGST)\b"),
    ("stt", r"Securities transaction tax"),
    ("sebi", r"SEBI turnover fees"),
    ("stamp", r"Stamp duty"),
]
_NUM = r"-?[\d,]+(?:\.\d+)?"
_DEC = re.compile(r"\(?-?[\d,]+\.\d{2}\)?")
_ROW = re.compile(rf"^\s*(IN[A-Z0-9]{{10}})\s+(\S+)\s+((?:{_NUM}\s+){{11}}{_NUM})\s*$", re.M)


@dataclass
class Security:
    isin: str
    symbol: str
    buy_qty: int
    buy_value: float
    sell_qty: int
    sell_value: float
    brokerage: float


@dataclass
class Note:
    number: str
    trade_date: date
    securities: list[Security]
    charges: dict = field(default_factory=dict)  # kind -> total ₹ for the whole note

    @property
    def total_charges(self) -> float:
        return round(sum(self.charges.values()), 2)


def _f(s: str) -> float:
    return float(s.replace(",", "").replace("(", "").replace(")", ""))


def _last_amount(line: str):
    found = _DEC.findall(line)
    return abs(_f(found[-1])) if found else None


def parse_text(text: str) -> Note:
    text = text.replace("−", "-")
    m = re.search(r"Trade Date:\s*(\d{2}/\d{2}/\d{4})", text)
    n = re.search(r"Contract Note No:\s*([A-Za-z0-9/_\-]{1,40})(?:\s|$)", text)
    if not (m and n):
        raise ValueError("This doesn't look like a Zerodha contract note (no trade date / number found).")
    trade_date = datetime.strptime(m.group(1), "%d/%m/%Y").date()

    secs = []
    for isin, sym, nums in _ROW.findall(text):
        v = [_f(x) for x in nums.split()]
        bq, bwap, bbr, sq, swap, sbr = v[0], v[1], v[2], v[5], v[6], v[7]
        secs.append(Security(isin, sym, int(bq), bq * bwap, int(sq), sq * swap, bq * bbr + sq * sbr))
    if not secs:
        raise ValueError("No equity trades found in this contract note (only equity notes are supported).")

    charges = dict.fromkeys(CHARGE_KINDS, 0.0)
    pay_in = net = None
    for line in text.splitlines():
        for kind, rx in _LABELS:
            if re.search(rx, line):
                amt = _last_amount(line)
                if amt is not None:
                    charges[kind] += amt
        if line.lstrip().startswith("Pay in/Pay out obligation"):
            pay_in = _last_amount(line)
        if line.lstrip().startswith("Net amount receivable"):
            net = _last_amount(line)
    if pay_in is None or net is None:
        raise ValueError("Could not read the totals section of the contract note.")
    # Check: levies shown must equal the gap between obligation and net payable/receivable.
    if abs(abs(pay_in - net) - sum(charges.values())) > 0.06:
        raise ValueError(f"Charges ({sum(charges.values()):.2f}) don't match the note's totals "
                         f"({abs(pay_in - net):.2f}); the format may have changed. Nothing was imported.")
    return Note(n.group(1), trade_date, secs, {k: round(v, 2) for k, v in charges.items()})


def parse_pdf(data: bytes, password: str) -> Note:
    if len(data) > MAX_PDF_BYTES:
        raise ValueError("PDF is larger than 10 MB.")
    if not data.startswith(b"%PDF"):
        raise ValueError("That file is not a PDF.")
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(password or ""):
            raise ValueError("Wrong PDF password (it is your PAN in capital letters).")
        text = "\n".join(p.extract_text(extraction_mode="layout") or "" for p in reader.pages)
    except ValueError:
        raise
    except (PyPdfError, OSError, KeyError, TypeError):
        raise ValueError("Could not read this PDF.")
    return parse_text(text)


def allocate(note: Note) -> dict[str, dict[str, float]]:
    """Split the note's charges across symbols; ETFs are excluded from the result."""
    secs = note.securities
    traded = {s.symbol: s.buy_value + s.sell_value for s in secs}
    buys = {s.symbol: s.buy_value for s in secs}
    t_traded, t_buys = sum(traded.values()) or 1.0, sum(buys.values())

    # brokerage: exact per symbol, rescaled if the rounded per-share figures drift from the total
    raw = {s.symbol: s.brokerage for s in secs}
    scale = note.charges["brokerage"] / sum(raw.values()) if sum(raw.values()) else 0.0
    brok = {k: v * scale for k, v in raw.items()}

    by_traded = {k: v / t_traded for k, v in traded.items()}
    gst_base = {k: brok[k] + (note.charges["exchange"] + note.charges["sebi"]) * by_traded[k] for k in traded}
    t_gst = sum(gst_base.values()) or 1.0

    out = {}
    for s in secs:
        k = s.symbol
        if store.is_etf(k):
            continue
        out[k] = {
            "brokerage": brok[k],
            "exchange": note.charges["exchange"] * by_traded[k],
            "clearing": note.charges["clearing"] * by_traded[k],
            "gst": note.charges["gst"] * gst_base[k] / t_gst,
            "stt": note.charges["stt"] * by_traded[k],
            "sebi": note.charges["sebi"] * by_traded[k],
            "stamp": note.charges["stamp"] * (buys[k] / t_buys if t_buys else 0.0),
        }
        out[k] = {kind: round(v, 2) for kind, v in out[k].items()}
    return out


def plan(note: Note) -> dict:
    """What applying this note would do (no writes)."""
    alloc = allocate(note)
    rows, unmatched = [], []
    for sym, ch in alloc.items():
        ids = store.find_entries(note.trade_date, sym)
        total = round(sum(ch.values()), 2)
        if ids:
            rows.append({"symbol": sym, "entry_ids": ids, "charges": ch, "total": total})
        else:
            unmatched.append({"symbol": sym, "total": total})
    etfs = [s.symbol for s in note.securities if store.is_etf(s.symbol)]
    return {"matched": rows, "unmatched": unmatched, "etf": etfs}


def apply(note: Note) -> dict:
    """Write the charges to the matching journal trades. Safe to run again (replaces earlier values)."""
    p = plan(note)
    for row in p["matched"]:
        first, *rest = row["entry_ids"]  # several trades for one symbol/day: charges go to the first
        store.set_contract_charges(first, note.number, row["charges"])
        for other in rest:
            store.set_contract_charges(other, note.number, {})
    return p


def proposals(note: Note) -> tuple[list[dict], list[dict]]:
    """Journal trades that could be built from a note for symbols the journal does not have yet (a day you missed).
    A note only has day totals per security (qty and average price per side), not the order of fills, so:
      * bought and sold the same quantity -> one BUY leg then one SELL leg (an intraday long), product MIS
      * bought only                       -> one BUY leg that stays open, product CNC (delivery)
      * anything else (sold older holdings, or sold more than bought) is skipped and reported.
    Returns (proposals, skipped)."""
    have = {u["symbol"] for u in plan(note)["unmatched"]}
    out, skipped = [], []
    for s in note.securities:
        if s.symbol not in have:
            continue
        if s.buy_qty and s.sell_qty and s.buy_qty == s.sell_qty:
            legs = [{"leg_date": note.trade_date, "action": "BUY", "quantity": s.buy_qty, "price": round(s.buy_value / s.buy_qty, 4), "charges": 0},
                    {"leg_date": note.trade_date, "action": "SELL", "quantity": s.sell_qty, "price": round(s.sell_value / s.sell_qty, 4), "charges": 0}]
            out.append({"symbol": s.symbol, "product": "MIS", "legs": legs, "kind": "intraday round trip"})
        elif s.buy_qty and not s.sell_qty:
            legs = [{"leg_date": note.trade_date, "action": "BUY", "quantity": s.buy_qty, "price": round(s.buy_value / s.buy_qty, 4), "charges": 0}]
            out.append({"symbol": s.symbol, "product": "CNC", "legs": legs, "kind": "bought, still open"})
        else:
            skipped.append({"symbol": s.symbol, "why": "sold older holdings or a partial exit - add it by hand"})
    return out, skipped


def create_missing(note: Note) -> dict:
    """Create journal trades for the proposals, then attach the note's charges to them. Safe to re-run:
    symbols that already have a trade for that day are no longer proposed."""
    props, skipped = proposals(note)
    made = []
    for p in props:
        entry = {"trade_date": note.trade_date, "symbol": p["symbol"], "exchange": "NSE", "product": p["product"]}
        try:
            store.add_entry(entry, p["legs"], source="contract_note", source_key=f"cn:{note.number}:{p['symbol']}")
            made.append(p["symbol"])
        except ValueError as ex:
            skipped.append({"symbol": p["symbol"], "why": str(ex)})
    if made:
        apply(note)
    return {"created": made, "skipped": skipped}
