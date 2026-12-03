# Project: public stock portfolio track record

## Goal
An interactive, public portfolio tracker hosted on GitHub Pages that shows buy-side recruiters my
investment process and results: every position, the thesis and model behind it, position sizing,
adds/trims/exits with reasoning, and post-mortems. It must be easy for me to update often, and it must
compute alpha and portfolio beta correctly. A recruiter should understand the track record in about 30 seconds
(headline stats + chart) and be able to drill into any trade's reasoning.

## Stack
- **Python 3.12 + pandas** (`portfolio/`) compute everything and write `site/data.json`.
- **Static HTML/CSS/JS + Plotly.js** (`site/`) display it. No framework, no build step.
- **GitHub Actions** rebuilds and deploys to GitHub Pages on every push and each weekday after the close.
- Prices come from Yahoo Finance's chart API via `urllib` (not the `yfinance` package, whose curl backend
  fails on some networks). The risk-free rate comes from FRED DGS3MO, falling back to Yahoo ^IRX.

## Source of truth (hand-edited; everything else is generated)
- `data/trades.csv` is an append-only event log, one row per event, with the ticker on every row.
  Columns: `date,ticker,action,direction,price,weight,note`
  - `action`: OPEN | ADD | TRIM | CLOSE | HOLD (re-affirm, checkpoint price) | NOTE (incl. post-mortem) | AVOID
  - `direction`: LONG/SHORT on OPEN only. `weight`: explicit target % of portfolio *after* the event, always
    positive, required on OPEN/ADD/TRIM. There is no conviction-based sizing (removed 2026-12-01).
  - ADD/TRIM move the position from its *drifted* weight to the target; the build warns if an ADD actually
    sells or a TRIM actually buys. Whatever is not invested is cash.
  - Positions opened before November 2026 were restated at an equal 10% per OPEN, with each ADD doubling the position (exception: the OKLO short opened at 5% and its ADD took it to 10%).
    From November 2026 on, trades use the weights I set at the time (INSM and CAPR opened at 10%, INSM's add doubled it).
  - Enter prices exactly as printed that day. Never enter split-adjusted prices; the code handles splits.
- `data/tickers.csv`: `ticker,name,sector,model_url,thesis_url,beta_override,borrow_fee`. `borrow_fee` is the estimated
  annual stock-loan fee in % for shorted names, used only for days before real data exists (default
  `config.DEFAULT_BORROW_FEE` = 0.5); for 2025 shorts it is set to the name's earliest real IBKR rate. Model/thesis links are found
  automatically: `github.com/LiamRender/models/<TICKER>.xlsx` and `github.com/LiamRender/theses/<TICKER>thesis.pdf`
  are linked when the file exists (`portfolio/links.py`, `config.MODELS_REPO`/`THESES_REPO`). A URL in tickers.csv wins.
- Risk rules (`config.py`, shown on the site, adopted 2026-12-01): max position 30% (a recorded weight above it
  fails validation; drift above it is warned), shorts force-covered at a 120% loss (breaches warned, never auto-traded),
  trims are discretionary.
- `data/catalysts.csv`: `date,ticker,type,event,note`. **Major catalysts only, for names in the current book**
  (PDUFA dates, pivotal/Phase 3 data, NDA/BLA filings, earnings for non-biotech names). `date` is an exact day
  (2027-01-29) or a guided window (2027-02, 2027-Q1, 2027-H2, 2027); `type` is FDA | DATA | REGULATORY | EARNINGS |
  OTHER. Rows for names not held are hidden (with a warning); a row drops off a week after its window ends.
  When a catalyst happens, delete the row (record the outcome as a NOTE in trades.csv if it matters to the thesis).
- `data/profile.json`: name, headline, goal, links shown in the site header (the goal also appears in the risk card with
  current overall and per-sector beta).
- `theses/TICKER.md` (optional): long-form write-up rendered in the position's detail view.
- `data/manual_prices.csv` (optional): `date,ticker,close`, used to fill gaps in market data.
- `data/borrow_fees.csv` (`date,ticker,fee`, annual %): real daily Interactive Brokers borrow rates, fetched from
  iBorrowDesk by the build (`portfolio/borrow.py`) and appended here. iBorrowDesk keeps only ~1 year, so commit this
  file after local builds to keep the history. Do not hand-edit.
- `data/legacy/` is the original `ratings.xlsx` plus migration notes. It is read-only history; never edit it.

## Metric definitions (do not change without updating tests and the site's Methodology section)
- Returns use dividend- and split-adjusted prices. A short's return is −(stock return).
- Multi-leg trades: capital added = the dollars actually bought in the simulation (drifted weight → target),
  share-weighted cost; trims sell the fraction of units they actually sold. Never average entry prices arithmetically.
- **Short borrow fee**: charged daily on short market value at the prior close × that day's real IBKR rate
  (last archived rate on or before the day; tickers.csv estimate before the first one) × days/360, paid from cash and
  booked in the ticker's contribution; a short's return and alpha are reduced by total fees / dollars shorted.
- **Trade alpha (CAPM)**: actual return − return of a synthetic asset compounding daily
  `rf + β(rm − rf)` with the same dates and sizing. **For shorts the alpha is the negative of the long alpha**,
  i.e. `r_short + rf + β(rm − rf)` for one leg. (The legacy sheet wrongly subtracted β(rm − rf) for shorts and
  subtracted a full year of rf regardless of the holding period.)
- **Stock beta**: OLS of 104 weekly returns vs SPY, as of the entry date (no look-ahead); falls back to
  daily data, then `beta_override`, then 1.0 with a warning.
- **Portfolio**: hypothetical book starting at $1,000 (`config.START_NAV`) in cash, positions set to target
  weights at recorded prices, then left to drift (fixed shares). Cash is tracked and shown as a holding; cash and
  short proceeds earn the T-bill rate, and negative cash (longs > NAV + short proceeds) costs that rate and is warned.
  - Realized beta and Jensen's alpha come from regressing daily portfolio excess returns on SPY excess returns.
  - Current (ex-ante) beta = Σ weightᵢ · betaᵢ for today's book.
- Annualized return is shown only for holds ≥ 90 days. Contribution = Σ daily P&L / prior NAV (arithmetic).

## Rules
- Validation must fail loudly. A malformed trades.csv stops the build; a recorded price more than 25% from that
  day's close is a warning.
- Every methodology change needs a unit test in `tests/` (`python -m pytest`).
- No API keys or secrets in the repo; all data sources are free and keyless.
- The site is static and must work from `site/` on GitHub Pages. `site/data.json` is generated and gitignored.
- Public-facing text stays professional: no accusations about named individuals; state views as views.
- Keep the methodology section of `site/index.html` in sync with the code.

## Commands
```
pip install -r requirements.txt
python -m portfolio.build            # writes site/data.json (add --no-cache to force re-download)
python -m http.server -d site 8000   # preview at http://localhost:8000
python -m pytest                     # tests
```
On this machine Python lives at `C:\Users\7sher\AppData\Local\Programs\Python\Python312\python.exe`
(the bare `python` command may hit the Microsoft Store stub).

## Update workflow (mine)
1. Add a row to `data/trades.csv` (Excel or the GitHub web editor). Add new tickers to `tickers.csv`.
2. Optionally write `theses/TICKER.md` and add the model link in `tickers.csv`.
3. Commit and push; Actions rebuilds and deploys. If the build fails, the Actions log says which row is wrong.
