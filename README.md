# 📉 BestLoser - trading ecosystem (Zerodha / Kite Connect)

(App name and symbol live in `core/brand.py`.)

Personal toolkit: dashboard, journal, scanner, research, strategies, bot.
**Safety rule: nothing places real orders until the bot stage, and only after weeks of paper trading.**

## Daily routine (Ctrl+Shift+P -> "Tasks: Run Task")
1. **1. Login to Zerodha (daily)** - token expires every day.
2. **2. Sync journal** - saves trades to `data/journal.db`.
3. **3. Open dashboard** - holdings, P&L, losers.

## Folder map
| Folder | Purpose | Status |
|---|---|---|
| `core/` | Kite login/client helpers | done |
| `dashboard/` | Streamlit app (holdings, losers) | done |
| `journal/` | Trade sync + notes/tags | sync done, notes todo |
| `config/` | Watchlists, settings (no secrets) | todo |
| `scanner/` | Rule-based stock screens | todo |
| `strategies/` | Signal logic only (no orders) | todo |
| `bot/` | Order manager + risk limits | last |

## Roadmap - finish each stage before the next
- [x] **Stage 0** Setup: venv, API login, holdings dashboard
- [ ] **Stage 1** Journal: tags, notes, mistakes per trade; win rate, P&L by tag
- [ ] **Stage 2** Watchlist: `config/watchlist.csv` + dashboard tab (Kite API has no watchlist endpoint)
- [ ] **Stage 3** Data: historical candles (needs Kite *Historical Data* add-on) stored in DuckDB/SQLite
- [ ] **Stage 4** Scanner: volume spikes, 52-week highs, MA crosses -> watchlist
- [ ] **Stage 5** Backtests with brokerage, STT, slippage; keep out-of-sample data
- [ ] **Stage 6** Paper trading: strategy produces signals, logs fake fills
- [ ] **Stage 7** Bot: order placement with daily loss limit, max size, kill switch. Start tiny.

## Rules for yourself
- Never commit `.env` or `access_token.json` (already in `.gitignore`).
- Static IP registration may be required by SEBI/Zerodha for order APIs - check before Stage 7.
- Backtests lie. Distrust anything that looks too good.

## Setup on a new machine
```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python login.py
```

## Trade journal (data + design)
- **Where:** `data/journal.db` (SQLite, local, git-ignored). Daily backups in `data/backups/` (last 14), plus an
  automatic copy before any schema migration. Copy `data/` to move or back up your journal.
- **Model:** a *trade* (`journal_entries`: symbol, stop, target, why, lessons, rating) has many *legs*
  (`journal_legs`: every buy/sell fill, so scale-ins, partial exits and charges work), and many *tags*
  (`journal_tags` by kind: setup / emotion / mistake / custom). P&L, average entry/exit, status, R-multiple and
  holding days are **derived** in the SQL view `v_journal_results`, never stored, so they cannot go stale.
- **Pages:** *Trade Journal* (log / import from Kite / edit) and *Journal Analytics* (win rate, profit factor,
  expectancy, drawdown, P&L by setup / emotion / mistake / symbol / weekday).
- **Extending:** new column or table -> append a step to `MIGRATIONS` in `journal/store.py` (never edit old steps);
  new analysis -> add a function in `journal/analytics.py`; throwaway fields -> `journal_entries.extra` (JSON).
  You can also open `journal.db` in DuckDB, Excel/Power Query or a notebook and query `v_journal_results`.
- **Tests:** `.venv\Scripts\python -m pytest tests -q` (temp database; never touches your real journal).

### Contract notes -> exact taxes per trade
Journal page -> **Contract notes (taxes)** tab: upload the Zerodha contract note PDF(s) and enter the PDF password
(your PAN; used in memory only, never stored). The note's brokerage, exchange fees, GST, STT, SEBI fees and stamp
duty are split across symbols (brokerage exact; others by traded value; ETFs dropped), cross-checked against the
note's own totals, and saved per trade in `journal_charges`. Net P&L and **Journal Analytics** then include them.
Re-importing a note replaces its earlier figures (keyed by contract note number), so nothing is double counted.
Code: `journal/contract_note.py`. Needs `pypdf` and `cryptography` (in requirements.txt).
