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
  - `action`: OPEN | ADD | TRIM | CLOSE | HOLD (re-affirm, checkpoint price) | NOTE (incl. post-mortem)
  - `direction`: LONG/SHORT on OPEN only. `weight`: explicit target % of portfolio *after* the event, always
    positive, required on OPEN/ADD/TRIM. There is no conviction-based sizing (removed 2026-12-01).
  - ADD/TRIM move the position from its *drifted* weight to the target; the build warns if an ADD actually
    sells or a TRIM actually buys. Whatever is not invested is cash.
  - Positions opened before November 2026 were restated at an equal 10% per OPEN, with each ADD doubling the position (exceptions: the OKLO short opened at 5% and its ADD took it to 10%; the 2026-01-11 basket, added later from
    another ratings file, uses the weights I gave: CAPR 10%, ALKS 10%, KOD 5%, NTLA 7%, IMTX 7%, TRDA 6%; entry prices
    are the 2026-01-12 closes because the 11th was a Sunday; likewise the 2026-02-14 opens of BCYC 5% and MDGL 10% use the
    2026-02-17 closes; the 2025-08-28 MSTR/IBIT pair trade is 10% gross at 2:1, MSTR short 6.67% and IBIT long 3.33%).
    From November 2026 on, trades use the weights I set at the time (INSM and CAPR opened at 10%, INSM's add doubled it).
  - Enter prices exactly as printed that day. Never enter split-adjusted prices; the code handles splits.
- `data/tickers.csv`: `ticker,name,sector,model_url,thesis_url,beta_override,borrow_fee`. `borrow_fee` is the estimated
  annual stock-loan fee in % for shorted names, used only for days before real data exists (default
  `config.DEFAULT_BORROW_FEE` = 0.5); for 2025 shorts it is set to the name's earliest real IBKR rate. Model/thesis links are found
  automatically: `github.com/LiamRender/models/<TICKER>.xlsx` and `github.com/LiamRender/theses/<TICKER>thesis.pdf`
  are linked when the file exists (`portfolio/links.py`, `config.MODELS_REPO`/`THESES_REPO`). A URL in tickers.csv wins.
- Risk rules (`config.py`, shown on the site, adopted 2026-12-01): max position 30% (a recorded weight above it
  fails validation; drift above it is warned), shorts force-covered at a 120% loss (breaches warned, never auto-traded),
  trims are discretionary except for the long cap below.
- **Long cap** (`config.LONG_CAP_TRIGGER`/`LONG_CAP_TARGET`, `engine.apply_long_cap`, whole history): when a day's long
  OPEN/ADD takes total longs above 100% of NAV at that day's close, every long (including that day's buys) is trimmed by
  the same fraction so longs end at 98%. Pair-trade legs (`config.LONG_CAP_EXEMPT`, currently IBIT) are never trimmed and
  their buys don't trigger it. Each auto trim's note is "Trimmed portfolio to allow additional positions."
- **Pair trades** (`config.PAIR_TRADES`: name, legs, OPEN date, label): the legs are separate positions in trades.csv; the
  site keeps them together in the trade tables (joined by a bracket) and links them in the detail view, and
  `LONG_CAP_EXEMPT` is every pair leg. Add a new pair there when you open one.
  **A pair counts as one trade** (`engine.combine_pair`) in hit rates, trade counts, averages, best/worst and the
  contribution chart: return and alpha = the legs' total P&L (total alpha) over their total dollars committed (bought
  for the long, shorted for the short), i.e. the dollar-weighted average of the legs; contribution = sum. Each leg
  still has its own row (indented under the pair) and detail view. Long/short contribution and side hit rates use legs.
- Site tables show notes per position (`build.position_notes`): open book = latest note, closed trades = the CLOSE note
  or a post-mortem after it (never a re-opened position's notes, never an automatic trim). "Current sector exposure"
  shows all `LIFE_SCIENCE_SECTORS` as one "Biotech & life sciences" row. `#trade-TICKER` in the URL opens that trade.
  The trims are added to the in-memory trade log as TRIM rows (`auto=True`, at the close, last on their day), so they
  count in each trade's return like any other trim; they are never written to trades.csv.
- `data/catalysts.csv`: `date,ticker,type,event,note`. **Major catalysts only, for names in the current book**
  (PDUFA dates, pivotal/Phase 3 data, NDA/BLA filings, earnings for non-biotech names). `date` is an exact day
  (2027-01-29) or a guided window (2027-02, 2027-Q1, 2027-H2, 2027); `type` is FDA | DATA | REGULATORY | EARNINGS |
  OTHER. Rows for names not held are hidden (with a warning); a row drops off a week after its window ends.
  When a catalyst happens, delete the row (record the outcome as a NOTE in trades.csv if it matters to the thesis).
- `data/profile.json`: name, headline, goal, links shown in the site header (the goal also appears in the risk card with
  current overall and per-sector beta).
- `theses/TICKER.md` (optional): long-form write-up rendered in the position's detail view.
- `data/manual_prices.csv` (optional): `date,ticker,close,source`, used to fill gaps in market data. Rows go into the
  raw price data on days the feed has no price (never overwriting it), so betas use them; days between rows that fall
  inside a holding period are filled log-linearly. Gaps bridged by closes at most `engine.MAX_FILL_GAP_DAYS` (10) apart
  count as real (weekly) market data and are not flagged on the site; longer gaps are flagged as interpolated (≈). CRNX (acquired 2026; Yahoo dropped its history) has Alpha Vantage weekly
  closes 2023-08 to 2026-08, giving its 104-week beta at entry (1.65 vs SPY; the legacy sheet's 0.30 was wrong).
- `data/borrow_fees.csv` (`date,ticker,fee`, annual %): real daily Interactive Brokers borrow rates, fetched from
  iBorrowDesk by the build (`portfolio/borrow.py`) and appended here. iBorrowDesk keeps only ~1 year, so commit this
  file after local builds to keep the history. Do not hand-edit.
- `data/borrow_fees_backfill.csv` (`date,ticker,fee,source`): IBKR rates older than iBorrowDesk's window, condensed from
  ChartExchange exports (`*.borrow_fee_ib.csv`, gitignored) by `python -m portfolio.borrow_import FILES`. Daily rate =
  last IBKR update by 16:30 ET (reproduces iBorrowDesk exactly); the import fails unless it matches the archive on ≥99%
  of overlapping days. The live archive wins on overlaps. Do not hand-edit.
- `data/legacy/` is the original `ratings.xlsx` plus migration notes. It is read-only history; never edit it.
- **Git history starts 2026-12-17** (one fresh commit: the live record begins there). The full development history
  before that is archived outside this repo. From now on, commit each trade on the day it is made: the commit
  timestamps are the public proof of timing, so never rewrite or squash history again.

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
- **Sector benchmark**: XBI (`config.SECTOR_BENCHMARK`) is shown next to SPY (growth/drawdown chart, risk table,
  each trade's "XBI same period", book beta/alpha vs XBI from the same daily regression). CAPM alpha and beta stay on SPY.
- **Biotech vs other**: sectors in `config.LIFE_SCIENCE_SECTORS` form the biotech & life sciences group. Per group and
  status: equal-weighted avg/median return, SPY CAPM alpha, and for biotech names alpha vs XBI (same CAPM construction,
  XBI as market, stock's weekly beta to XBI as of entry), summed contribution (`analytics.group_summary`).
  Never compare the long/short biotech book's raw return with XBI's; always beta-adjust.
- **Sleeve alpha** (`analytics.sleeve_regression`): sleeve daily P&L / prior NAV minus prior net weight × rf, regressed on
  SPY and on XBI excess returns. Intercept × 252 = sleeve alpha; sleeve alphas/betas sum to the whole book's.
- **Benchmark-adjusted alpha** (`analytics.benchmark_adjusted_alpha`, top tiles): biotech sleeve alpha vs XBI +
  other-sector sleeve alpha vs SPY (sleeve alphas are in portfolio terms, so sizing is built in and they add);
  exact t-stat for the sum of the two OLS intercepts using the sleeves' residual covariance.
- Annualized return is shown only for holds ≥ 90 days. Contribution = Σ dollar P&L / starting NAV, so contributions + cash interest add up exactly to total return
  (`engine.dollar_contributions`; regressions use the daily P&L / prior NAV version).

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
