"""One-off migration: data/legacy/ratings.xlsx -> data/trades.csv + data/tickers.csv.

Already run; kept so the conversion is reproducible and auditable. Re-running overwrites
the CSVs, so only do it if you deliberately want to regenerate them from the old sheet.

    python scripts/migrate_xlsx.py            # dry run: prints the result
    python scripts/migrate_xlsx.py --write    # writes the CSVs

Every judgment call made here is listed in data/legacy/MIGRATION.md.

NOTE: trades.csv has since been restated (2026-12-01): conviction sizing was removed, every past
OPEN is 10% and each ADD doubles the position. Re-running this script would undo that.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import sys
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from portfolio import config  # noqa: E402

# Conviction -> % of NAV, as used at migration time (no longer part of the live methodology).
CONVICTION_WEIGHTS = {1: 2.5, 2: 3.75, 3: 5.0, 4: 7.5, 5: 10.0}

XLSX = ROOT / "data" / "legacy" / "ratings.xlsx"
FIRST_ROW, LAST_ROW = 3, 51  # rows 52+ are summary formulas, benchmarks and scratch cells

# Columns in the legacy "Main" sheet.
COL = dict(ticker="B", date="C", action="D", price="E", conviction="F", current="G",
           note="I", beta="L", sector="N")

# --- Fixes -----------------------------------------------------------------------------------

# (ticker, legacy action, date) -> replacement fields. Dates are ISO strings.
ROW_FIXES = {
    # NRG appeared twice as separate LONG entries; the second (no conviction, lower price) is
    # treated as adding to the existing position on the pullback.
    ("NRG", "LONG", "2026-11-09"): dict(action="ADD", direction="", weight=15.0, conviction=None,
                                         note="Added on pullback."),
    # Equal-sized adds, matching the sheet's own average-entry math (OKLO H17 used AVERAGE(E17:E18)).
    ("OKLO", "ADD", "2025-09-26"): dict(weight=20.0),
    ("INSM", "ADD", "2026-11-19"): dict(weight=10.0),
    # Close rows with no price: use the sheet's "current price" (G), which its own return used.
    ("AVXL", "CLOSE", "2026-04-23"): dict(price=3.31),
    ("PYPL", "CLOSE", "2026-04-23"): dict(price=49.75),
    # Opened with no price at all: market close on the entry date (filled by fetch below).
    ("DNTH", "LONG", "2026-11-09"): dict(price="MARKET_CLOSE"),
    # Entry was recorded split-adjusted (CVNA split 5:1 on 2026-05-08); the actual price paid was
    # 5 x 80 = 400 (market close that day: 403.02). The 75 exit is post-split, so it stays.
    ("CVNA", "SHORT", "2026-04-23"): dict(price=400.0),
    # Blank action after a CLOSE = a post-mortem note.
    ("ADBE", "", "2026-12-01"): dict(action="NOTE"),
}

SECTOR_FIXES = {
    "Crypto/Fake": "Crypto / Digital Assets",
    "Supply Chain Management": "Supply Chain Software",
    "Automotive Resale": "Auto Retail",
}
# Tickers the legacy sheet left without a sector.
SECTOR_FILL = {t: "Biopharma" for t in ["DNTH", "INSM", "IDYA", "PRAX", "CAPR", "IONS", "CELC"]}
SECTOR_FILL["NRG"] = "Energy"

# Company names (the legacy sheet only had tickers).
NAMES = {
    "CRDF": "Cardiff Oncology", "SRPT": "Sarepta Therapeutics", "AVXL": "Anavex Life Sciences",
    "PYPL": "PayPal", "ATYR": "aTyr Pharma", "ABVX": "Abivax", "SMMT": "Summit Therapeutics",
    "OXY": "Occidental Petroleum", "OKLO": "Oklo", "JOBY": "Joby Aviation", "MSTR": "Strategy (MicroStrategy)",
    "CRNX": "Crinetics Pharmaceuticals", "QURE": "uniQure", "ADBE": "Adobe", "MANH": "Manhattan Associates",
    "ASTS": "AST SpaceMobile", "CVNA": "Carvana", "VIR": "Vir Biotechnology", "NRG": "NRG Energy",
    "COGT": "Cogent Biosciences", "DNTH": "Dianthus Therapeutics", "INSM": "Insmed", "IDYA": "IDEAYA Biosciences",
    "PRAX": "Praxis Precision Medicines", "CAPR": "Capricor Therapeutics", "IONS": "Ionis Pharmaceuticals",
    "CELC": "Celcuity",
}

# Tickers whose market history is unavailable: keep the hand-entered beta as an override.
BETA_OVERRIDES = {"CRNX": 0.30}

# Spelling fixes and wording for a public audience. Applied to every note, in order.
TEXT_FIXES = [
    ("buisness", "business"), ("Buisness", "Business"),
    ("guarenteed", "guaranteed"), ("sattelites", "satellites"), ("sattelitle", "satellite"),
    ("collapes", "collapses"), ("didn't completely collapsed", "didn't completely collapse"), ("publically", "publicly"), ("huntingtons", "Huntington's"),
    ("The companies other drugs", "The company's other drugs"),
    ("doesn’t", "doesn't"), ("don’t", "don't"),
    ("Cheap stock w/ strong", "Cheap stock with strong"),
    ("Leveraged bitcoin holding company w/ stock", "Leveraged bitcoin holding company with stock"),
    ("Very weak/basically completely failed", "Very weak, essentially failed"),
    ("spacex", "SpaceX"), ("starlink", "Starlink"), ("Starlink which", "Starlink, which"),
    ("constant management lies guidance was way more satellites years ago but keep getting delayed",
     "management has repeatedly missed guidance: satellite deployment targets set years ago keep slipping"),
    ("misleading statements made by management", "management statements I view as overly promotional"),
    ("satellite internet isnt even", "satellite internet isn't even"),
    ("Management no plan doesn't elect new ceo; stock to watch for future",
     "No clear plan from management and no new CEO named; on the watchlist for a future entry."),
    ("don't really like original reason of shorting based on just valuation and not something guaranteed to force the stock down",
     "Closed: the original short was based only on valuation, with no catalyst to force the stock down."),
    ("Was wrong. Lots of flaws with this stock", "Post-mortem: I was wrong; the thesis had several flaws."),
    ("Q426 Q127 data readouts good Ph2 likely Ph3 success implied success ~55%",
     "Q4'26 / Q1'27 data readouts. Good Phase 2 data; Phase 3 success likely vs ~55% implied by the market."),
    ("Thesis proven right long term hold", "Thesis proven right; long-term hold."),
    ("Long term hold", "Long-term hold."),
    ("company bought out", "Company acquired."),
    ("buyout rumors", "Buyout rumors."),
    ("Still bad company, risk-reward dynamic changed. Still good hedge if long SPCX",
     "Still a weak company, but the risk/reward has changed. Still a good hedge if long SpaceX."),
    ("Still bad company, risk-reward dynamic changed", "Still a weak company, but the risk/reward has changed."),
    ("Large demand regulatory is likely to be loose and growth looks good cheap",
     "Large power demand, a likely loose regulatory backdrop and good growth at a cheap price."),
    ("Undervalued pipeline+platforms", "Undervalued pipeline and platforms."),
    ("Cheap solid long term stock", "Cheap, solid long-term stock."),
    ("Was wrong. Weak business model. Not a good moat. Bad bet. Better options.",
     "Post-mortem: I was wrong. Weak business model without a real moat; capital is better used elsewhere."),
    ("Current FDA regulations not good for their business model and large DMD competition. Weak outlook.",
     "The current FDA stance is bad for their business model and DMD competition is large. Weak outlook."),
    ("FDA regulatory pathway delayed. Still good data. Good potential.",
     "FDA regulatory pathway delayed, but the data is still good. Good potential."),
    ("Super expensive, not a good business model.", "Very expensive and not a good business model."),
    ("Really good data", "Very good data"), ("really good data", "very good data"),
]


def clean(text: str) -> str:
    text = " ".join(str(text or "").split())
    for old, new in TEXT_FIXES:
        text = text.replace(old, new)
    return text


def as_date(v) -> str:
    if v in (None, ""):
        return ""
    if isinstance(v, (dt.datetime, dt.date)):
        return v.strftime("%Y-%m-%d")
    return (dt.date(1899, 12, 30) + dt.timedelta(days=int(float(v)))).isoformat()  # Excel serial


def as_num(v):
    if v in (None, "") or (isinstance(v, str) and v.startswith("#")):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def read_sheet():
    ws = openpyxl.load_workbook(XLSX, data_only=True)["Main"]
    events, sectors, legacy_betas = [], {}, {}
    ticker = None
    for r in range(FIRST_ROW, LAST_ROW + 1):
        cell = lambda k: ws[f"{COL[k]}{r}"].value  # noqa: E731
        if cell("ticker"):
            ticker = str(cell("ticker")).strip().upper()
            if cell("sector"):
                sectors.setdefault(ticker, str(cell("sector")).strip())
            if as_num(cell("beta")) is not None:
                legacy_betas.setdefault(ticker, as_num(cell("beta")))
        if not cell("date") and not cell("action"):
            continue
        events.append(dict(row=r, ticker=ticker, date=as_date(cell("date")),
                           legacy_action=str(cell("action") or "").strip().upper(),
                           price=as_num(cell("price")), conviction=as_num(cell("conviction")),
                           note=cell("note") or "", opening_row=bool(cell("ticker"))))
    return events, sectors, legacy_betas


def market_close(ticker: str, date: str) -> float:
    import pandas as pd
    from portfolio import market

    d = pd.Timestamp(date)
    adj, close, splits = market.fetch_prices([ticker, config.BENCHMARK], d - pd.Timedelta(days=10))
    m = market.Market(adj, close, splits, None, "")
    return round(m.raw_close(ticker, m.trading_day_on_or_after(d)), 2)


def convert(events):
    rows, log = [], []
    for e in events:
        a = e["legacy_action"]
        out = dict(date=e["date"], ticker=e["ticker"], action="", direction="", price=e["price"],
                   weight=None, conviction=None, note=clean(e["note"]))
        if a in ("LONG", "SHORT"):
            out.update(action="OPEN", direction=a)
            conv = e["conviction"]
            if conv is None:
                conv = 3
                log.append(f"{e['ticker']}: no conviction in the sheet, defaulted to 3")
            out.update(conviction=int(conv), weight=CONVICTION_WEIGHTS[int(conv)])
        elif a == "AVOID":
            out.update(action="AVOID", conviction=int(e["conviction"]) if e["conviction"] else None)
        elif a in ("CLOSE", "HOLD", "ADD"):
            out.update(action=a)
            if a == "CLOSE":
                out["weight"] = 0.0
        fix = ROW_FIXES.get((e["ticker"], a, e["date"]))
        if fix:
            fix = dict(fix)
            if fix.get("price") == "MARKET_CLOSE":
                fix["price"] = market_close(e["ticker"], e["date"])
            if "note" in fix and out["note"]:
                fix["note"] = f"{fix['note']} {out['note']}"
            out.update(fix)
            log.append(f"{e['ticker']} {a or '(blank)'} {e['date']} (sheet row {e['row']}): {fix}")
        if not out["action"]:
            raise SystemExit(f"Unhandled legacy row {e['row']}: {e}")
        rows.append(out)
    return rows, log


def fmt(v):
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v:g}"
    return str(v)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()

    events, sectors, legacy_betas = read_sheet()
    rows, log = convert(events)

    tickers = sorted({r["ticker"] for r in rows})
    ticker_rows = []
    for t in tickers:
        sector = SECTOR_FIXES.get(sectors.get(t, ""), sectors.get(t, "")) or SECTOR_FILL.get(t, "")
        ticker_rows.append(dict(ticker=t, name=NAMES.get(t, ""), sector=sector, model_url="",
                                thesis_url="", beta_override=fmt(BETA_OVERRIDES.get(t))))

    print("\n".join(log))
    print(f"\n{len(rows)} events, {len(tickers)} tickers")
    if not args.write:
        for r in rows:
            print({k: fmt(v) for k, v in r.items() if k != "note"})
        return

    cols = ["date", "ticker", "action", "direction", "price", "weight", "conviction", "note"]
    with open(config.TRADES_CSV, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({k: fmt(r[k]) for k in cols})
    with open(config.TICKERS_CSV, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(ticker_rows[0]))
        w.writeheader()
        w.writerows(ticker_rows)
    with open(ROOT / "data" / "legacy" / "legacy_betas.csv", "w", newline="", encoding="utf-8") as f:
        f.write("ticker,legacy_beta\n" + "".join(f"{t},{b:g}\n" for t, b in sorted(legacy_betas.items())))
    print(f"wrote {config.TRADES_CSV} and {config.TICKERS_CSV}")


if __name__ == "__main__":
    main()
