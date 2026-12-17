# Portfolio Track Record

A public, auto-updating track record of my long/short equity ideas (biotech focus): every position, the
reasoning behind it, sizing, adds, trims and exits, and post-mortems, with alpha and beta measured properly.

**Live site:** [Link](https://liamrender.github.io/portfolio/)

## What's measured
- Hypothetical $1,000 model portfolio vs SPY and XBI (S&P Biotech): total and annualized return, volatility,
  Sharpe, Sortino, max drawdown
- Realized beta and Jensen's alpha from a daily regression on SPY; current beta of today's book
- Benchmark-adjusted alpha: the biotech sleeve against XBI plus the other sectors against SPY, with a t-stat
- Per trade: return, annualized return, CAPM alpha vs SPY (sign-correct for shorts), alpha vs XBI for biotech names,
  contribution to portfolio return (contributions add up exactly to the total return)
- Biotech vs other sectors, for closed and open positions; hit rates, win/loss ratio, sector and long/short
  exposure, rolling beta; shorts pay real daily IBKR borrow fees

The full methodology is on the site and in [CLAUDE.md](CLAUDE.md).

## How it works
```
data/trades.csv ──► portfolio/ (Python) ──► site/data.json ──► site/index.html (Plotly)
      ▲                    ▲
  hand-edited      Yahoo prices + T-bill rate         GitHub Actions: on push + every weekday after the close
```

## Updating
Add a row to `data/trades.csv` and push:

| date | ticker | action | direction | price | weight | note |
|---|---|---|---|---|---|---|
| 2026-12-02 | XYZ | OPEN | LONG | 41.20 | 6 | Why I'm buying |
| 2026-12-20 | XYZ | ADD | | 38.00 | 10 | Added after the data readout |
| 2027-02-01 | XYZ | TRIM | | 55.00 | 5 | Taking some off into strength |
| 2027-03-15 | XYZ | CLOSE | | 61.00 | | Thesis played out |

- `action`: OPEN, ADD, TRIM, CLOSE, HOLD (re-affirm with a checkpoint price), NOTE
- `weight`: target % of the portfolio after the trade (required on OPEN/ADD/TRIM). ADD/TRIM move the
  position from wherever it has drifted to this target. Everything not invested is cash.
- The model portfolio is a hypothetical $1,000 (`START_NAV` in `portfolio/config.py`).
- `price`: the price as printed that day (blank means that day's close)

Upcoming major catalysts for names you hold go in `data/catalysts.csv` (`date,ticker,type,event,note`;
date can be exact, `2027-02`, `2027-Q1`, `2027-H2` or `2027`).

Add new tickers to `data/tickers.csv` (sector, model link). Long write-ups go in `theses/TICKER.md`
(see `theses/_TEMPLATE.md`).

## Local preview
```
pip install -r requirements.txt
python -m portfolio.build
python -m http.server -d site 8000      # http://localhost:8000
python -m pytest
```

## Deploying
1. `gh repo create <name> --public --source . --push`
2. GitHub → Settings → Pages → Source: **GitHub Actions**
3. The workflow in `.github/workflows/build.yml` runs on every push and each weekday at 22:30 UTC.

The live record starts 2026-12-17: every trade from then on is timestamped by git as it is made. Earlier trades
(July 2025 to mid-December 2026) were recorded in spreadsheets at the time and migrated here; the original spreadsheet
is in `data/legacy/` (see `MIGRATION.md` there).

*Paper portfolio for educational purposes. Not investment advice.*
