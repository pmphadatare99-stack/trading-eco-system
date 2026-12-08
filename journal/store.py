"""Trade journal storage: SQLite file data/journal.db (git-ignored, local only).

DESIGN (schema v2)
  journal_entries     one row per *trade idea*: what/why (symbol, plan, stop, target, notes, rating)
  journal_legs        every fill that belongs to a trade (buys/sells, partial exits, scale-ins, charges)
  journal_tags        vocabulary of tags, grouped by kind (setup / emotion / mistake / custom)
  journal_entry_tags  many-to-many link between trades and tags
  journal_charges     taxes & fees per trade by kind (brokerage, STT, GST, ...), imported from contract notes
  journal_attachments chart screenshots: metadata in the DB, image files in data/attachments/<trade id>/
  v_journal_trades    VIEW with derived numbers (avg entry/exit, status, gross/net P&L, R, holding days).
                      Nothing derived is stored, so numbers can never drift out of sync with the legs.
                      The view is plain SQL: open the .db from DuckDB/Excel/BI tools and query it directly.

Evolving it later
  * add a column/table  -> append a step to MIGRATIONS (never edit old steps). The DB is backed up
                           before any migration, and each migration runs in one transaction.
  * one-off custom data -> journal_entries.extra holds JSON, no migration needed to experiment.
  * analysis            -> journal/analytics.py (pandas) reads v_journal_trades.
All SQL is parameterised. Daily backups go to data/backups/ (last 14 kept).
"""
import io
import json
import os
import re
import secrets
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path

DB = Path(__file__).resolve().parent.parent / "data" / "journal.db"
BACKUP_KEEP = 14

PRODUCTS = ["MIS", "CNC", "NRML"]
EXCHANGES = ["NSE", "BSE", "NFO", "BFO", "MCX", "CDS"]
ACTIONS = ["BUY", "SELL"]
TAG_KINDS = ["setup", "emotion", "mistake", "custom"]
DEFAULT_TAGS = {
    "setup": ["Breakout", "Pullback", "Trend follow", "Reversal", "Gap", "Range", "News/Event", "Investment"],
    "emotion": ["Calm", "Confident", "Fear", "FOMO", "Greed", "Revenge", "Hesitant", "Bored"],
    "mistake": ["No stop-loss", "Moved stop-loss", "Oversized", "Chased entry", "Early exit",
                "Held too long", "Broke plan", "Overtraded", "Averaged down"],
    "custom": [],
}
ETF_FILE = Path(__file__).resolve().parent.parent / "config" / "etf_symbols.txt"
ATTACH_MAX_BYTES = 5 * 1024 * 1024
ATTACH_MAX_PER_TRADE = 10
TEXT_LIMITS = {"rationale": 2000, "lessons": 2000}
SYMBOL_RE = re.compile(r"[A-Z0-9&_\-]{1,30}")  # ASCII only: no look-alike unicode symbols
TAG_RE = re.compile(r"^[\w &/+\-.]{1,40}$")
MAX_TAGS_PER_KIND = 10

# ------------------------------------------------------------------ migrations
_V1 = ("""CREATE TABLE IF NOT EXISTS journal_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT, trade_date TEXT NOT NULL, symbol TEXT NOT NULL,
            exchange TEXT NOT NULL DEFAULT 'NSE', product TEXT NOT NULL, side TEXT NOT NULL,
            quantity INTEGER NOT NULL, entry_price REAL NOT NULL, exit_price REAL, stop_loss REAL,
            target REAL, charges REAL NOT NULL DEFAULT 0, status TEXT NOT NULL,
            setup TEXT NOT NULL DEFAULT '', rationale TEXT NOT NULL DEFAULT '',
            emotion TEXT NOT NULL DEFAULT '', mistakes TEXT NOT NULL DEFAULT '', rating INTEGER,
            lessons TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT 'manual',
            source_key TEXT UNIQUE, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""",
       "CREATE INDEX IF NOT EXISTS ix_journal_date ON journal_entries (trade_date)")

_V2_TABLES = ("""CREATE TABLE journal_entries (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            trade_date  TEXT    NOT NULL,
            symbol      TEXT    NOT NULL,
            exchange    TEXT    NOT NULL DEFAULT 'NSE',
            product     TEXT    NOT NULL CHECK (product IN ('MIS','CNC','NRML')),
            side        TEXT    NOT NULL CHECK (side IN ('BUY','SELL')),   -- direction of the first leg
            stop_loss   REAL    CHECK (stop_loss IS NULL OR stop_loss > 0),
            target      REAL    CHECK (target IS NULL OR target > 0),
            rationale   TEXT    NOT NULL DEFAULT '',
            lessons     TEXT    NOT NULL DEFAULT '',
            rating      INTEGER CHECK (rating IS NULL OR rating BETWEEN 1 AND 5),
            extra       TEXT    NOT NULL DEFAULT '{}',                       -- JSON for experiments
            source      TEXT    NOT NULL DEFAULT 'manual',
            source_key  TEXT    UNIQUE,
            created_at  TEXT    NOT NULL,
            updated_at  TEXT    NOT NULL)""",
              "CREATE INDEX ix_journal_entries_date ON journal_entries (trade_date)",
              "CREATE INDEX ix_journal_entries_symbol ON journal_entries (symbol)",
              """CREATE TABLE journal_legs (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            entry_id    INTEGER NOT NULL REFERENCES journal_entries(id) ON DELETE CASCADE,
            leg_date    TEXT    NOT NULL,
            action      TEXT    NOT NULL CHECK (action IN ('BUY','SELL')),
            quantity    INTEGER NOT NULL CHECK (quantity > 0),
            price       REAL    NOT NULL CHECK (price > 0),
            charges     REAL    NOT NULL DEFAULT 0 CHECK (charges >= 0),
            source_key  TEXT    UNIQUE,                                      -- e.g. Kite trade_id
            created_at  TEXT    NOT NULL)""",
              "CREATE INDEX ix_journal_legs_entry ON journal_legs (entry_id)",
              """CREATE TABLE journal_tags (
            id   INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL CHECK (kind IN ('setup','emotion','mistake','custom')),
            name TEXT NOT NULL,
            UNIQUE (kind, name))""",
              """CREATE TABLE journal_entry_tags (
            entry_id INTEGER NOT NULL REFERENCES journal_entries(id) ON DELETE CASCADE,
            tag_id   INTEGER NOT NULL REFERENCES journal_tags(id)    ON DELETE CASCADE,
            PRIMARY KEY (entry_id, tag_id))""")


def _migrate_v2(con):
    """v1 (one flat row per trade) -> v2 (entries + legs + tags). Keeps ids and all data."""
    old = [dict(r) for r in con.execute("SELECT * FROM journal_entries")]
    con.execute("DROP INDEX IF EXISTS ix_journal_date")
    con.execute("ALTER TABLE journal_entries RENAME TO journal_entries_v1")
    for sql in _V2_TABLES:
        con.execute(sql)
    for r in old:
        con.execute(
            "INSERT INTO journal_entries (id,trade_date,symbol,exchange,product,side,stop_loss,target,"
            "rationale,lessons,rating,source,source_key,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [r["id"], r["trade_date"], r["symbol"], r["exchange"], r["product"], r["side"], r["stop_loss"],
             r["target"], r["rationale"], r["lessons"], r["rating"], r["source"], r["source_key"],
             r["created_at"], r["updated_at"]])
        opp = "SELL" if r["side"] == "BUY" else "BUY"
        con.execute("INSERT INTO journal_legs (entry_id,leg_date,action,quantity,price,charges,created_at) "
                    "VALUES (?,?,?,?,?,?,?)",
                    [r["id"], r["trade_date"], r["side"], r["quantity"], r["entry_price"], 0, r["created_at"]])
        if r["exit_price"]:
            con.execute("INSERT INTO journal_legs (entry_id,leg_date,action,quantity,price,charges,created_at) "
                        "VALUES (?,?,?,?,?,?,?)",
                        [r["id"], r["trade_date"], opp, r["quantity"], r["exit_price"], r["charges"] or 0,
                         r["created_at"]])
        for kind, val in (("setup", r["setup"]), ("emotion", r["emotion"]), ("mistake", r["mistakes"])):
            if val and val != "None":
                _set_tags(con, r["id"], {kind: [val]})
    con.execute("DROP TABLE journal_entries_v1")


_VIEWS = ["""CREATE VIEW v_journal_calc AS
        SELECT e.id, e.trade_date, e.symbol, e.exchange, e.product, e.side, e.stop_loss, e.target,
               e.rating, e.source,
               COALESCE(SUM(CASE WHEN l.action =  e.side THEN l.quantity END), 0) AS open_qty,
               COALESCE(SUM(CASE WHEN l.action <> e.side THEN l.quantity END), 0) AS close_qty,
               SUM(CASE WHEN l.action =  e.side THEN l.quantity * l.price END)    AS open_value,
               SUM(CASE WHEN l.action <> e.side THEN l.quantity * l.price END)    AS close_value,
               COALESCE(SUM(l.charges), 0)
                 + (SELECT COALESCE(SUM(c.amount), 0) FROM journal_charges c WHERE c.entry_id = e.id) AS charges,
               MIN(l.leg_date) AS first_leg, MAX(l.leg_date) AS last_leg
        FROM journal_entries e LEFT JOIN journal_legs l ON l.entry_id = e.id
        GROUP BY e.id""",
          """CREATE VIEW v_journal_trades AS
        SELECT c.*,
               c.open_value  / NULLIF(c.open_qty, 0)  AS avg_entry,
               c.close_value / NULLIF(c.close_qty, 0) AS avg_exit,
               MIN(c.open_qty, c.close_qty)           AS closed_qty,
               CASE WHEN c.open_qty > 0 AND c.close_qty >= c.open_qty THEN 'CLOSED' ELSE 'OPEN' END AS status,
               CASE WHEN c.close_qty > 0 THEN
                    (c.close_value / c.close_qty - c.open_value / c.open_qty) * MIN(c.open_qty, c.close_qty)
                    * (CASE WHEN c.side = 'BUY' THEN 1 ELSE -1 END) END                      AS gross_pnl,
               CASE WHEN c.stop_loss IS NOT NULL AND c.open_qty > 0
                    THEN ABS(c.open_value / c.open_qty - c.stop_loss) * c.open_qty END       AS risk,
               CAST(julianday(c.last_leg) - julianday(c.first_leg) AS INTEGER)               AS holding_days
        FROM v_journal_calc c""",
          """CREATE VIEW v_journal_results AS
        SELECT t.*, t.gross_pnl - t.charges AS net_pnl,
               CASE WHEN t.risk > 0 AND t.gross_pnl IS NOT NULL THEN t.gross_pnl / t.risk END AS r_multiple,
               (SELECT GROUP_CONCAT(g.name, ', ') FROM journal_entry_tags x JOIN journal_tags g ON g.id = x.tag_id
                 WHERE x.entry_id = t.id AND g.kind = 'setup')   AS setups,
               (SELECT GROUP_CONCAT(g.name, ', ') FROM journal_entry_tags x JOIN journal_tags g ON g.id = x.tag_id
                 WHERE x.entry_id = t.id AND g.kind = 'emotion') AS emotions,
               (SELECT GROUP_CONCAT(g.name, ', ') FROM journal_entry_tags x JOIN journal_tags g ON g.id = x.tag_id
                 WHERE x.entry_id = t.id AND g.kind = 'mistake') AS mistakes,
               (SELECT GROUP_CONCAT(g.name, ', ') FROM journal_entry_tags x JOIN journal_tags g ON g.id = x.tag_id
                 WHERE x.entry_id = t.id AND g.kind = 'custom')  AS custom_tags
        FROM v_journal_trades t"""]
VIEW_NAMES = ["v_journal_results", "v_journal_trades", "v_journal_calc"]  # drop order

_V3 = ("""CREATE TABLE journal_attachments (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            entry_id      INTEGER NOT NULL REFERENCES journal_entries(id) ON DELETE CASCADE,
            stored_name   TEXT    NOT NULL UNIQUE,   -- random name on disk; the user's filename is never used as a path
            original_name TEXT    NOT NULL,
            mime          TEXT    NOT NULL,
            size          INTEGER NOT NULL,
            created_at    TEXT    NOT NULL)""",
       "CREATE INDEX ix_journal_attachments_entry ON journal_attachments (entry_id)")

_V4 = ("""CREATE TABLE journal_charges (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            entry_id   INTEGER NOT NULL REFERENCES journal_entries(id) ON DELETE CASCADE,
            kind       TEXT    NOT NULL CHECK (kind IN ('brokerage','exchange','clearing','gst','stt','sebi','stamp')),
            amount     REAL    NOT NULL CHECK (amount >= 0),
            source_key TEXT    NOT NULL,                 -- contract note number, so re-importing replaces, never doubles
            created_at TEXT    NOT NULL,
            UNIQUE (entry_id, kind, source_key))""",
       "CREATE INDEX ix_journal_charges_entry ON journal_charges (entry_id)")

# Append new steps; never edit old ones. A step is a tuple of SQL strings or a callable(con).
MIGRATIONS = [_V1, _migrate_v2, _V3, _V4]


def _refresh_views(con):
    for v in VIEW_NAMES:
        con.execute(f"DROP VIEW IF EXISTS {v}")
    for sql in _VIEWS:
        con.execute(sql)


def _backup_file(label: str) -> None:
    if DB.exists() and DB.stat().st_size:
        d = DB.parent / "backups"
        d.mkdir(exist_ok=True)
        dest = d / f"journal-{label}.db"
        if not dest.exists():
            src = sqlite3.connect(DB)
            try:
                dst = sqlite3.connect(dest)
                src.backup(dst)
                dst.close()
            finally:
                src.close()
        for old in sorted(d.glob("journal-*.db"))[:-BACKUP_KEEP]:
            old.unlink(missing_ok=True)


@contextmanager
def connect():
    DB.parent.mkdir(exist_ok=True)
    pending = False
    if DB.exists():
        peek = sqlite3.connect(DB)
        pending = peek.execute("PRAGMA user_version").fetchone()[0] < len(MIGRATIONS)
        peek.close()
    if pending:
        _backup_file(datetime.now().strftime("%Y%m%d-%H%M%S") + "-premigration")
    _backup_file(date.today().strftime("%Y%m%d"))

    con = sqlite3.connect(DB, isolation_level=None)  # explicit transactions below
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")
    con.execute("PRAGMA busy_timeout = 5000")
    try:
        version = con.execute("PRAGMA user_version").fetchone()[0]
        if version < len(MIGRATIONS):
            con.execute("BEGIN")
            try:
                for i, step in enumerate(MIGRATIONS[version:], start=version + 1):
                    if callable(step):
                        step(con)
                    else:
                        for sql in step:
                            con.execute(sql)
                    con.execute(f"PRAGMA user_version = {int(i)}")  # int(): never user input
                _refresh_views(con)
                con.execute("COMMIT")
            except BaseException:
                con.execute("ROLLBACK")
                raise
        con.execute("BEGIN")
        try:
            yield con
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
    finally:
        con.close()


# ------------------------------------------------------------------ ETF exclusion
def is_etf(symbol: str) -> bool:
    """ETFs are kept out of the journal. Kite doesn't flag ETFs, so: names ending in BEES or containing ETF
    (NIFTYBEES, GOLDBEES, ...) plus any symbols listed in config/etf_symbols.txt (one per line, # comments)."""
    s = str(symbol).strip().upper()
    if s.endswith("BEES") or "ETF" in s:
        return True
    try:
        listed = {ln.split("#")[0].strip().upper() for ln in ETF_FILE.read_text(encoding="utf-8").splitlines()}
    except OSError:
        listed = set()
    return s in listed


# ------------------------------------------------------------------ validation
def _num(v, name, *, required=False):
    if v is None or v == "" or (isinstance(v, float) and v != v):  # None / blank / NaN
        if required:
            raise ValueError(f"{name} is required.")
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number.")
    if f in (float("inf"), float("-inf")):
        raise ValueError(f"{name} must be a finite number.")
    return f


def _date(v, name):
    if isinstance(v, datetime):
        v = v.date()
    d = v if isinstance(v, date) else datetime.strptime(str(v)[:10], "%Y-%m-%d").date()
    if d > date.today():
        raise ValueError(f"{name} cannot be in the future.")
    return d


def validate_leg(leg: dict) -> dict:
    if leg.get("action") not in ACTIONS:
        raise ValueError("Each leg needs an action (BUY or SELL).")
    q = _num(leg.get("quantity"), "Quantity", required=True)
    if q <= 0 or q != int(q) or q > 10_000_000:
        raise ValueError("Leg quantity must be a positive whole number.")
    p = _num(leg.get("price"), "Price", required=True)
    if p <= 0:
        raise ValueError("Leg price must be greater than 0.")
    ch = _num(leg.get("charges"), "Charges") or 0.0
    if ch < 0:
        raise ValueError("Charges cannot be negative.")
    return {"leg_date": _date(leg.get("leg_date"), "Leg date").isoformat(), "action": leg["action"],
            "quantity": int(q), "price": p, "charges": ch, "source_key": leg.get("source_key")}


def validate_tags(tags: dict | None) -> dict:
    out = {}
    for kind, names in (tags or {}).items():
        if kind not in TAG_KINDS:
            raise ValueError(f"Unknown tag kind: {kind}")
        clean = []
        for n in names or []:
            n = " ".join(str(n).split())
            if not TAG_RE.fullmatch(n):
                raise ValueError(f"Invalid tag '{n[:20]}': use 1-40 letters, digits, spaces or - / & + .")
            if n.lower() not in (x.lower() for x in clean):
                clean.append(n)
        if len(clean) > MAX_TAGS_PER_KIND:
            raise ValueError(f"At most {MAX_TAGS_PER_KIND} {kind} tags per trade.")
        out[kind] = clean
    return out


def validate(entry: dict, legs: list[dict], tags: dict | None = None):
    """Return (clean_entry, clean_legs, clean_tags) or raise ValueError with a user-facing message."""
    e = {}
    e["trade_date"] = _date(entry.get("trade_date"), "Trade date").isoformat()
    sym = str(entry.get("symbol", "")).strip().upper()
    if not SYMBOL_RE.fullmatch(sym):
        raise ValueError("Symbol is required (letters/digits, e.g. NIFTYBEES, LT, M&M).")
    if is_etf(sym):
        raise ValueError(f"{sym} is an ETF - ETF trades are excluded from the journal "
                         "(edit config/etf_symbols.txt if this is wrong).")
    e["symbol"] = sym
    for k, allowed in (("exchange", EXCHANGES), ("product", PRODUCTS)):
        if entry.get(k) not in allowed:
            raise ValueError(f"{k.capitalize()} must be one of {', '.join(allowed)}.")
        e[k] = entry[k]

    clean_legs = [validate_leg(leg) for leg in legs]
    if not clean_legs:
        raise ValueError("Add at least one leg (your entry fill).")
    if any(l["leg_date"] < e["trade_date"] for l in clean_legs):
        raise ValueError("A leg cannot be dated before the trade date.")
    clean_legs.sort(key=lambda l: l["leg_date"])  # stable: row order kept within a day
    e["side"] = clean_legs[0]["action"]
    open_q = sum(l["quantity"] for l in clean_legs if l["action"] == e["side"])
    close_q = sum(l["quantity"] for l in clean_legs if l["action"] != e["side"])
    if close_q > open_q:
        raise ValueError(f"Exit quantity ({close_q}) is more than entry quantity ({open_q}).")

    avg_entry = sum(l["quantity"] * l["price"] for l in clean_legs if l["action"] == e["side"]) / open_q
    e["stop_loss"], e["target"] = _num(entry.get("stop_loss"), "Stop-loss"), _num(entry.get("target"), "Target")
    e["stop_loss"] = e["stop_loss"] or None  # 0 / blank = not set
    e["target"] = e["target"] or None
    long_ = e["side"] == "BUY"
    if e["stop_loss"] is not None and ((long_ and e["stop_loss"] >= avg_entry) or
                                       (not long_ and e["stop_loss"] <= avg_entry)):
        raise ValueError("Stop-loss must be below entry for a BUY, above entry for a SELL.")
    if e["target"] is not None and ((long_ and e["target"] <= avg_entry) or
                                    (not long_ and e["target"] >= avg_entry)):
        raise ValueError("Target must be above entry for a BUY, below entry for a SELL.")

    r = entry.get("rating")
    if r in (None, 0, ""):
        e["rating"] = None
    elif int(r) in range(1, 6):
        e["rating"] = int(r)
    else:
        raise ValueError("Rating must be 1-5.")
    for k, n in TEXT_LIMITS.items():
        v = str(entry.get(k) or "").strip()
        if len(v) > n:
            raise ValueError(f"{k.capitalize()} is too long (max {n} characters).")
        e[k] = v
    extra = entry.get("extra") or {}
    if isinstance(extra, str):
        extra = json.loads(extra or "{}")
    e["extra"] = json.dumps(extra, ensure_ascii=False)
    if len(e["extra"]) > 10_000:
        raise ValueError("Extra data is too large.")
    return e, clean_legs, validate_tags(tags)


# ------------------------------------------------------------------ writes
def _now():
    return datetime.now().isoformat(timespec="seconds")


def _set_tags(con, entry_id: int, tags: dict) -> None:
    """Replace the tags of the given kinds on an entry (kinds not mentioned are untouched)."""
    for kind, names in tags.items():
        con.execute("DELETE FROM journal_entry_tags WHERE entry_id=? AND tag_id IN "
                    "(SELECT id FROM journal_tags WHERE kind=?)", (entry_id, kind))
        for n in names:
            con.execute("INSERT OR IGNORE INTO journal_tags (kind,name) VALUES (?,?)", (kind, n))
            tid = con.execute("SELECT id FROM journal_tags WHERE kind=? AND name=? COLLATE NOCASE",
                              (kind, n)).fetchone()[0]
            con.execute("INSERT OR IGNORE INTO journal_entry_tags (entry_id,tag_id) VALUES (?,?)",
                        (entry_id, tid))


_E_COLS = ["trade_date", "symbol", "exchange", "product", "side", "stop_loss", "target", "rationale",
           "lessons", "rating", "extra"]
_L_COLS = ["leg_date", "action", "quantity", "price", "charges", "source_key"]


def _insert_legs(con, entry_id, legs):
    for l in legs:
        con.execute(f"INSERT INTO journal_legs (entry_id,{','.join(_L_COLS)},created_at) VALUES (?,{','.join('?' * len(_L_COLS))},?)",
                    [entry_id] + [l[k] for k in _L_COLS] + [_now()])


def add_entry(entry: dict, legs: list[dict], tags: dict | None = None, source="manual", source_key=None) -> int:
    e, ls, tg = validate(entry, legs, tags)
    with connect() as con:
        cur = con.execute(
            f"INSERT INTO journal_entries ({','.join(_E_COLS)},source,source_key,created_at,updated_at) "
            f"VALUES ({','.join('?' * len(_E_COLS))},?,?,?,?)",
            [e[k] for k in _E_COLS] + [source, source_key, _now(), _now()])
        _insert_legs(con, cur.lastrowid, ls)
        _set_tags(con, cur.lastrowid, tg)
        return cur.lastrowid


def update_entry(entry_id: int, entry: dict, legs: list[dict], tags: dict | None = None) -> None:
    e, ls, tg = validate(entry, legs, tags)
    with connect() as con:
        con.execute(f"UPDATE journal_entries SET {','.join(k + '=?' for k in _E_COLS)},updated_at=? WHERE id=?",
                    [e[k] for k in _E_COLS] + [_now(), int(entry_id)])
        con.execute("DELETE FROM journal_legs WHERE entry_id=?", (int(entry_id),))
        _insert_legs(con, int(entry_id), ls)
        _set_tags(con, int(entry_id), {k: tg.get(k, []) for k in TAG_KINDS})


def delete_entry(entry_id: int) -> None:
    with connect() as con:  # legs, tag links and attachment rows go with it (ON DELETE CASCADE)
        con.execute("DELETE FROM journal_entries WHERE id=?", (int(entry_id),))
    shutil.rmtree(_attach_dir() / str(int(entry_id)), ignore_errors=True)  # and the image files


# ------------------------------------------------------------------ taxes & charges
CHARGE_KINDS = ["brokerage", "exchange", "clearing", "gst", "stt", "sebi", "stamp"]


def find_entries(trade_date: date, symbol: str) -> list[int]:
    with connect() as con:
        return [r[0] for r in con.execute(
            "SELECT id FROM journal_entries WHERE trade_date=? AND symbol=? ORDER BY id",
            (_date(trade_date, "Trade date").isoformat(), str(symbol).strip().upper()))]


def set_contract_charges(entry_id: int, source_key: str, charges: dict) -> None:
    """Replace the charges one contract note put on a trade. Charges typed by hand on its fills are cleared
    first, because the contract note is the exact figure and keeping both would double count."""
    clean = {}
    for kind, amt in charges.items():
        if kind not in CHARGE_KINDS:
            raise ValueError(f"Unknown charge kind: {kind}")
        a = _num(amt, kind)
        if a is None or a < 0:
            raise ValueError(f"{kind} must be a number of 0 or more.")
        if a:
            clean[kind] = a
    with connect() as con:
        con.execute("DELETE FROM journal_charges WHERE entry_id=? AND source_key=?", (int(entry_id), str(source_key)))
        if clean:
            con.execute("UPDATE journal_legs SET charges=0 WHERE entry_id=?", (int(entry_id),))
        for kind, a in clean.items():
            con.execute("INSERT INTO journal_charges (entry_id,kind,amount,source_key,created_at) VALUES (?,?,?,?,?)",
                        (int(entry_id), kind, a, str(source_key), _now()))


def charges_breakdown(start: date | None = None, end: date | None = None) -> dict:
    """Total of each tax/fee kind for trades in a date range (ETFs excluded), plus hand-entered fill charges."""
    sql = ("SELECT e.symbol AS symbol, c.kind AS kind, SUM(c.amount) AS amt FROM journal_charges c "
           "JOIN journal_entries e ON e.id=c.entry_id WHERE 1=1")
    args = []
    if start:
        sql += " AND e.trade_date >= ?"; args.append(start.isoformat())
    if end:
        sql += " AND e.trade_date <= ?"; args.append(end.isoformat())
    out = dict.fromkeys(CHARGE_KINDS, 0.0)
    with connect() as con:
        for r in con.execute(sql + " GROUP BY e.symbol, c.kind", args):
            if not is_etf(r["symbol"]):
                out[r["kind"]] += r["amt"]
    return {k: round(v, 2) for k, v in out.items()}


# ------------------------------------------------------------------ attachments (chart screenshots)
_IMAGE_TYPES = [(b"\x89PNG\r\n\x1a\n", "image/png", ".png"), (b"\xff\xd8\xff", "image/jpeg", ".jpg"),
                (b"GIF87a", "image/gif", ".gif"), (b"GIF89a", "image/gif", ".gif")]


def _attach_dir() -> Path:
    return DB.parent / "attachments"


def _sniff(data: bytes):
    """Identify the image from its first bytes (never trust the file name or browser-supplied type)."""
    for magic, mime, ext in _IMAGE_TYPES:
        if data.startswith(magic):
            return mime, ext
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", ".webp"
    return None


def add_attachment(entry_id: int, filename: str, data: bytes) -> int:
    if not data:
        raise ValueError("The file is empty.")
    if len(data) > ATTACH_MAX_BYTES:
        raise ValueError(f"File is larger than {ATTACH_MAX_BYTES // 1024 // 1024} MB.")
    kind = _sniff(data)
    if not kind:
        raise ValueError("Only PNG, JPEG, GIF or WEBP images are allowed.")
    mime, ext = kind
    try:  # fully decode-check: a matching header alone is not proof of a real image
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            if im.width * im.height > 50_000_000:
                raise ValueError("Image dimensions are too large.")
            im.load()
    except ValueError:
        raise
    except Exception:
        raise ValueError("That file is not a valid image.")
    name = re.sub(r"[^\w .\-()]", "_", os.path.basename(str(filename)))[:80] or "screenshot"
    with connect() as con:
        if not con.execute("SELECT 1 FROM journal_entries WHERE id=?", (int(entry_id),)).fetchone():
            raise ValueError("Trade not found.")
        n = con.execute("SELECT COUNT(*) FROM journal_attachments WHERE entry_id=?", (int(entry_id),)).fetchone()[0]
        if n >= ATTACH_MAX_PER_TRADE:
            raise ValueError(f"At most {ATTACH_MAX_PER_TRADE} screenshots per trade.")
        stored = secrets.token_hex(16) + ext
        folder = _attach_dir() / str(int(entry_id))
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / stored
        path.write_bytes(data)
        try:
            cur = con.execute("INSERT INTO journal_attachments (entry_id,stored_name,original_name,mime,size,created_at) "
                              "VALUES (?,?,?,?,?,?)", (int(entry_id), stored, name, mime, len(data), _now()))
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return cur.lastrowid


def list_attachments(entry_id: int) -> list[dict]:
    with connect() as con:
        return [dict(r) for r in con.execute(
            "SELECT id, original_name, mime, size, created_at FROM journal_attachments WHERE entry_id=? ORDER BY id",
            (int(entry_id),))]


def read_attachment(attachment_id: int) -> bytes | None:
    with connect() as con:
        r = con.execute("SELECT entry_id, stored_name FROM journal_attachments WHERE id=?",
                        (int(attachment_id),)).fetchone()
    if not r:
        return None
    path = (_attach_dir() / str(r["entry_id"]) / r["stored_name"]).resolve()
    if _attach_dir().resolve() not in path.parents:  # defence in depth against a tampered DB row
        return None
    return path.read_bytes() if path.exists() else None


def delete_attachment(attachment_id: int) -> None:
    with connect() as con:
        r = con.execute("SELECT entry_id, stored_name FROM journal_attachments WHERE id=?",
                        (int(attachment_id),)).fetchone()
        if r:
            con.execute("DELETE FROM journal_attachments WHERE id=?", (int(attachment_id),))
    if r:
        (_attach_dir() / str(r["entry_id"]) / r["stored_name"]).unlink(missing_ok=True)


# ------------------------------------------------------------------ reads
def list_trades(start: date | None = None, end: date | None = None, symbol: str = "") -> list[sqlite3.Row]:
    sql, args = "SELECT * FROM v_journal_results WHERE 1=1", []
    if start:
        sql += " AND trade_date >= ?"; args.append(start.isoformat())
    if end:
        sql += " AND trade_date <= ?"; args.append(end.isoformat())
    if symbol.strip():
        sql += " AND symbol = ?"; args.append(symbol.strip().upper())
    with connect() as con:
        rows = con.execute(sql + " ORDER BY trade_date DESC, id DESC", args).fetchall()
    return [r for r in rows if not is_etf(r["symbol"])]  # also hides ETFs stored before the rule existed


def get_entry(entry_id: int) -> dict | None:
    with connect() as con:
        e = con.execute("SELECT * FROM journal_entries WHERE id=?", (int(entry_id),)).fetchone()
        if not e:
            return None
        out = dict(e)
        out["legs"] = [dict(r) for r in con.execute(
            "SELECT * FROM journal_legs WHERE entry_id=? ORDER BY leg_date, id", (int(entry_id),))]
        out["tags"] = {k: [] for k in TAG_KINDS}
        for r in con.execute("SELECT g.kind, g.name FROM journal_entry_tags x JOIN journal_tags g ON g.id=x.tag_id "
                             "WHERE x.entry_id=? ORDER BY g.name", (int(entry_id),)):
            out["tags"][r["kind"]].append(r["name"])
        return out


def tag_options(kind: str) -> list[str]:
    """Defaults plus every tag you have ever used, so your own vocabulary grows over time."""
    with connect() as con:
        used = [r[0] for r in con.execute("SELECT name FROM journal_tags WHERE kind=? ORDER BY name", (kind,))]
    return list(dict.fromkeys(DEFAULT_TAGS[kind] + used))


def summary(rows) -> dict:
    nets = [r["net_pnl"] for r in rows if r["status"] == "CLOSED" and r["net_pnl"] is not None]
    wins = [n for n in nets if n > 0]
    return {"trades": len(rows), "closed": len(nets), "open": sum(r["status"] == "OPEN" for r in rows),
            "net": sum(nets), "win_rate": (len(wins) / len(nets) * 100) if nets else None,
            "best": max(nets) if nets else None, "worst": min(nets) if nets else None}


# ------------------------------------------------------------------ Kite import
def import_from_kite(kite, day: date | None = None) -> dict:
    """Create/extend journal trades from today's Kite fills. One trade per symbol+product, one leg per fill.
    ETFs are skipped. Idempotent: fills are keyed by Kite's trade_id, so re-running only adds new fills."""
    day = day or date.today()
    groups: dict[tuple, list] = {}
    for t in kite.trades():
        groups.setdefault((t["exchange"], t["tradingsymbol"], t["product"]), []).append(t)

    res = {"trades": 0, "legs": 0, "skipped": 0, "etf": 0}
    for (exch, sym, prod), fills in groups.items():
        try:
            if is_etf(sym):
                res["etf"] += 1
                continue
            fills.sort(key=lambda t: str(t.get("fill_timestamp") or t.get("order_timestamp") or ""))
            if prod not in PRODUCTS or exch not in EXCHANGES or (prod == "CNC" and fills[0]["transaction_type"] == "SELL"):
                res["skipped"] += 1  # unsupported, or selling old holdings rather than a new trade
                continue
            key = f"kite:{day}:{exch}:{sym}:{prod}"
            legs = [{"leg_date": day, "action": t["transaction_type"], "quantity": t["quantity"],
                     "price": t["average_price"], "charges": 0, "source_key": f"kite-fill:{t['trade_id']}"}
                    for t in fills]
            row = None
            with connect() as con:
                row = con.execute("SELECT id FROM journal_entries WHERE source_key=?", (key,)).fetchone()
            if row is None:
                add_entry({"trade_date": day, "symbol": sym, "exchange": exch, "product": prod}, legs,
                          source="kite", source_key=key)
                res["trades"] += 1
                res["legs"] += len(legs)
                continue
            cur = get_entry(row["id"])
            # Kite is the source of truth for fills of Kite-sourced trades: keep legs already keyed to a Kite fill,
            # add new fills, and drop unkeyed leftovers (they would otherwise be double counted).
            keyed = [l for l in cur["legs"] if str(l["source_key"] or "").startswith("kite-fill:")]
            have = {l["source_key"] for l in keyed}
            new = [l for l in legs if l["source_key"] not in have]
            stale = len(cur["legs"]) - len(keyed)
            if new or stale:
                update_entry(row["id"], cur, [dict(l) for l in keyed] + new, cur["tags"])
                res["legs"] += len(new)
        except ValueError as ex:  # e.g. an intraday reversal or a malformed fill: skip it, keep the rest
            res["skipped"] += 1
            res.setdefault("errors", []).append(f"{sym}: {ex}")
    return res
