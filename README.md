# Trading Ecosystem (Zerodha / Kite Connect)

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
