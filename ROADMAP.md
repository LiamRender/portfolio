# Roadmap

Status: ✅ done · 🔜 next · ⬜ later

## Phase 0: Setup ✅

- ✅ Python 3.12 installed (per-user), dependencies in `requirements.txt`
- ✅ Repo layout: `data/`, `portfolio/`, `site/`, `tests/`, `scripts/`, `theses/`
- ✅ `git init`, `.gitignore`
- ✅ Public repo github.com/LiamRender/portfolio (commits use the GitHub no-reply address)
- ✅ Pages deploys from Actions: https://liamrender.github.io/portfolio/

## Phase 1: Data migration ✅

- ✅ `scripts/migrate_xlsx.py` converts `ratings.xlsx` into `data/trades.csv` + `data/tickers.csv`
- ✅ Fixed the legacy sheet's problems; all judgment calls are listed in `data/legacy/MIGRATION.md`
- ✅ Validation (`portfolio/io.py`) checks the lifecycle, numbers, dates and weights; recorded prices are
  checked against market closes
- 🔜 **Review the migration judgment calls** (MIGRATION.md → "Please confirm"). The conviction and sizing
  items are superseded by Phase 1b.

## Phase 1b: Explicit weights + tracked cash ✅ (2026-12-01)
- ✅ Conviction sizing removed (column, config, validation, site). `weight` is required on OPEN/ADD/TRIM.
- ✅ Hypothetical $1,000 starting portfolio; cash shown as a holding (open book, exposure chart, KPI tile).
- ✅ ADD/TRIM move the *drifted* weight to the target; trade returns use the dollars and shares actually traded.
  The build warns if an ADD actually sells or a TRIM actually buys.
- ✅ History restated: every OPEN before November 2026 at 10%, each ADD doubles the position (OKLO → 20%).
- ✅ November 2026 trades use the sizes set at the time: DNTH 4, IDYA 7, PRAX 7, INSM 10 → 20,
  CAPR 10, COGT/IONS/CELC 10; VIR doubled to 20 on 11-05 @ 11.24 and trimmed back to 10 on 11-09. NRG has no add (10% at open, then drift). INSM closed ahead of the acquisition closing (deal mostly priced in).
- ✅ No 2026-12-01 rebalance: existing positions keep their drifted weights. Same day: SLS short 10% @ 16.74, TWST short 10% @ 115.
- 🔜 Goal: beta-neutral book, overall and by sector, using single-stock positions rather than index hedges (shown on the site).
- ✅ With the November names at their actual sizes, cash no longer goes negative.
- ✅ Tests (23 passing) and Methodology section updated.

## Phase 2: Calculation engine ✅

- ✅ Price/split/dividend data + T-bill rate (`portfolio/market.py`), with a 12h local cache
- ✅ Daily model-portfolio simulation with drift, short proceeds, cash interest, execution slippage
- ✅ Per-trade return, annualized return, CAPM alpha (sign-correct for shorts), ex-ante beta, contribution
- ✅ Portfolio: total/annualized return, vol, Sharpe, Sortino, max drawdown, realized and current beta,
  Jensen's alpha + t-stat, R², tracking error, information ratio, up/down capture, hit rates, monthly returns
- ✅ Gap handling: interpolation from recorded prices when Yahoo lacks history (CRNX), same-day marks
- ✅ 18 unit tests

## Phase 3: Static site ✅

- ✅ KPI tiles, growth-of-100 vs SPY and drawdown chart, monthly table
- ✅ Open book, closed trades and avoid calls (sortable tables) with a detail view per ticker: price chart with
  trade markers, timeline of every note, thesis markdown, model link
- ✅ Contribution by position, long/short exposure, rolling beta, sector exposure, risk table, methodology
- ✅ Light and dark mode, mobile layout

## Phase 4: Automation ✅ (activates once pushed)

- ✅ `.github/workflows/build.yml`: tests → build → deploy to Pages on push, weekdays 22:30 UTC, manual run
- ⬜ Optional: open a GitHub issue automatically when the build has data warnings

## Phase 5: Recruiter polish 🔜

- ✅ `data/profile.json`: name, LinkedIn, GitHub. 🔜 Résumé link: waiting on the edited résumé (see below)
- ✅ Model/thesis links found automatically in github.com/LiamRender/models and /theses (14 models + CRDF thesis
  today). 🔜 Upload models for CELC, COGT, CVNA, DNTH, IDYA, INSM, IONS, MANH, MSTR, NRG, PRAX, QURE, VIR
- 🔜 Write `theses/TICKER.md` for the 3–5 best calls (OKLO, AVXL, ATYR, CRNX, MANH) and the biggest miss
  (QURE, PYPL): thesis, variant view vs consensus, valuation, catalysts, risks, what happened, lessons
- ✅ Upcoming catalysts section: major events for names in the book, exact dates or guided windows
  (researched 2026-12-01; keep it current as dates are set or events pass)
- 🔜 Write a "Process" section: idea sourcing, how position size is chosen, when to add (risk rules are done)
- ✅ Attribution over time: cumulative contribution by long / short / cash and by sector (top 2 + Other)
- ✅ Risk rules on the site: max position 30%, shorts force-covered at a 120% loss, discretionary trims;
  breaches flagged (adopted 2026-12-01; pre-rule history shown for reference only)
- ⬜ Custom domain

## Open questions

- ~~Should conviction sizing stay, or should each trade get an explicit weight?~~ Decided: explicit weights (Phase 1b).
- Is the 3-month T-bill the right rf for you? (It is the standard choice; the legacy sheet used the 10-year.)
