# Migration from `ratings.xlsx` (2026-12-01)

`ratings.xlsx` (sheet "Main") was converted by `scripts/migrate_xlsx.py` into `data/trades.csv` (49 events)
and `data/tickers.csv` (27 tickers). The original workbook is kept here unchanged.

## Structural changes
| Legacy sheet | Now |
|---|---|
| Ticker only on the first row of each block | Ticker on every row |
| `LONG`/`SHORT` in Direction | `action=OPEN`, `direction=LONG/SHORT` |
| `HOLD` rows | `HOLD` checkpoints (price + note, no trade) |
| Blank action after a close (ADBE row 30) | `NOTE` (post-mortem) |
| Conviction/Size 3–5 | `conviction` + explicit `weight` (% of NAV) from conviction: 3→5%, 4→7.5%, 5→10% |
| Hand-typed Current Price, SPY Price, RFR, Beta | Fetched automatically (Yahoo, FRED/^IRX); beta estimated |
| Formulas for %, W/L, alpha, "IRR", conviction-adj. alpha, averages, win rate | Computed in Python (see CLAUDE.md) |
| Model / Thesis columns ("X") | `model_url` / `thesis_url` in tickers.csv (empty, to fill in) |
| Hand-typed betas | Not used; kept in `legacy_betas.csv` for comparison. CRNX keeps 0.30 as an override (no market history) |

## Formula errors fixed
1. **Short alpha sign.** The sheet used `H − R − β(Rm − R)` for shorts too. For a short, market exposure is −β,
   so the market term is added back. Every short alpha was understated; e.g. ATYR went from 81% to 88%.
2. **Risk-free rate not scaled to the holding period.** The sheet subtracted a full year's rate (4.27%) from a
   6-day trade. Now rf compounds daily over the actual hold, using the 3-month T-bill instead of the 10-year.
3. **Mismatched periods on open positions.** Stock return ran to today but SPY return stopped at the HOLD row's date
   (e.g. OXY). Both now use identical dates.
4. **"IRR" was simple return ÷ years** (CRDF showed 2,424%). Replaced by a compound annualized return, shown
   only for holds ≥ 90 days.
5. **Averaged entry prices** (OKLO `AVERAGE(E17:E18)`) replaced by share-weighted cost: 75.4% instead of 76.5%.
6. **Errors:** `#REF!` in K13, V13, K52, L52, V52 (ABVX alpha pointed at a deleted cell); `#DIV/0!` in H41 (DNTH,
   no price); a stray formula in L49. All gone.
7. **Equal-weighted summary stats** (32% average return, 68.75% win rate over rows 3–37 only) replaced with a
   sized, time-weighted model portfolio and hit rates over all trades.
8. **Stale current date** (C57 = 2026-11-24 vs A1 = 12/1/2026): dates now come from market data.

## Data fixes (row numbers refer to the legacy sheet)
| Ticker | Issue | Fix |
|---|---|---|
| CVNA (row 35) | Entry recorded as 80, the **split-adjusted** price (5:1 split 2026-05-08); actual close that day 403.02 | Entry = 400 (5 × 80). Return unchanged at +6.25% |
| AVXL (row 8) | CLOSE row had no price | 3.31 from the sheet's Current Price (matches that day's close) |
| PYPL (row 10) | CLOSE row had no price | 49.75 from the sheet's Current Price (matches that day's close) |
| DNTH (row 41) | No price, conviction, sector or note | Entry = 90.00, the market close on 2026-11-09 |
| NRG (rows 39 & 46) | Two separate LONG entries | Second one is an `ADD` on 2026-11-09 @ 97.40 taking the position 10% → 15% |
| OKLO (row 18) | ADD with no size | Equal-sized add (10% → 20%), matching the sheet's averaging |
| INSM (row 43) | ADD with no size | Equal-sized add (5% → 10%) |
| CRNX | Yahoo has no price history before 2026-08-31 (company acquired) | Price path interpolated between recorded prices; flagged ≈ on the site |
| ABVX (row 13) | Alpha `#REF!` | Recomputed |

**Recorded prices were checked against actual market closes.** 45 of 46 are within 6.3%; the only outlier
was CVNA (above). The QURE HOLD at 44.50 vs a 49.56 close (−10%) is left as recorded.

## Text cleanup (public-facing)
- Spelling: buisness, guarenteed, sattelite(s), collapes, publically, huntingtons, "companies other drugs".
- Sector names: "Crypto/Fake" → "Crypto / Digital Assets"; "Supply Chain Management" → "Supply Chain Software";
  "Automotive Resale" → "Auto Retail". Missing sectors filled (Biopharma for the Nov 2026 biotech names, Energy for NRG).
- Tone: "constant management lies" (ASTS) → "management has repeatedly missed guidance…"; "misleading statements
  made by management" (OKLO) → "management statements I view as overly promotional". Short fragments
  ("Was wrong… Bad bet.", "Q426 Q127…") were rewritten as full sentences. The full list is `TEXT_FIXES` in the
  migration script, so any of it can be reverted.

## Please confirm
- [ ] **Default conviction 3 (5% of NAV)** for DNTH, INSM, IDYA, PRAX, CAPR, IONS, CELC (the sheet had none)
- [ ] NRG second entry = add on the pullback (not a separate position)
- [ ] OKLO add sized equal to the original (short peaks around 20% of NAV)
- [ ] CRNX entry date 2025-09-22 and close 2026-09-01 @ 85
- [ ] The note rewrites still say what you meant
