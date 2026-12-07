"""Pull today's trades and open positions from Kite into a local SQLite journal."""
import sqlite3
from pathlib import Path

import pandas as pd

from core.kite_client import get_kite

DB = Path(__file__).resolve().parent.parent / "data" / "journal.db"


def sync():
    kite = get_kite()
    DB.parent.mkdir(exist_ok=True)
    con = sqlite3.connect(DB)

    trades = pd.DataFrame(kite.trades())
    if not trades.empty:
        trades = trades.astype({c: str for c in trades.columns
                                if trades[c].dtype == "object"})
        con.execute("CREATE TABLE IF NOT EXISTS trades (trade_id TEXT PRIMARY KEY)")
        existing = {r[0] for r in con.execute("SELECT trade_id FROM trades")}
        new = trades[~trades["trade_id"].isin(existing)]
        new.to_sql("trades", con, if_exists="append", index=False)
        print(f"Saved {len(new)} new trades.")
    else:
        print("No trades today.")

    pos = pd.DataFrame(kite.positions()["net"])
    print(f"Open/net positions: {len(pos)}")
    if not pos.empty:
        print(pos[["tradingsymbol", "quantity", "average_price", "pnl"]].to_string(index=False))
    con.close()


if __name__ == "__main__":
    sync()
