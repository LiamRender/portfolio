"""One-time import of historical IBKR borrow fees from ChartExchange CSV exports.

    python -m portfolio.borrow_import nasdaq-crdf.borrow_fee_ib.csv nyse-oklo.borrow_fee_ib.csv ...

Each export (columns updated,fee,available,rebate; one row per IBKR update, Eastern time) is condensed to one
rate per day (`borrow.condense_intraday`), checked against the live archive on every overlapping day (it must
match: same IBKR feed), and the days before the archive starts are written to data/borrow_fees_backfill.csv.
The raw exports are large and are not committed.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import pandas as pd

from . import borrow, config

MIN_MATCH = 0.99  # share of overlapping days that must agree with the archive


def ticker_from_name(path: Path) -> str:
    m = re.match(r"(?:[a-z]+-)?([a-z0-9.]+)\.borrow_fee_ib\.csv$", path.name, re.I)
    if not m:
        raise ValueError(f"{path.name}: cannot tell the ticker; expected e.g. nasdaq-crdf.borrow_fee_ib.csv")
    return m.group(1).upper()


def import_export(path: Path, archive: pd.DataFrame, start=config.BORROW_BACKFILL_START) -> tuple[pd.DataFrame, str]:
    t = ticker_from_name(path)
    daily = borrow.condense_intraday(pd.read_csv(path), t)
    live = archive[archive["ticker"] == t].set_index("date")["fee"]
    both = pd.concat([live, daily.set_index("date")["fee"]], axis=1, join="inner").dropna()
    match = float(((both.iloc[:, 0] - both.iloc[:, 1]).abs() < 1e-3).mean()) if len(both) else float("nan")
    if len(both) and match < MIN_MATCH:
        raise ValueError(f"{t}: export agrees with the archive on only {match:.1%} of {len(both)} overlapping days; "
                         "not the same feed or a different time zone. Nothing imported.")
    first_live = live.index.min() if len(live) else pd.Timestamp.max
    keep = daily[(daily["date"] >= pd.Timestamp(start)) & (daily["date"] < first_live)].copy()
    keep["source"] = "IBKR via ChartExchange export"
    note = (f"{t}: {len(keep)} days {keep['date'].min():%Y-%m-%d}..{keep['date'].max():%Y-%m-%d}; "
            f"matches archive on {match:.1%} of {len(both)} overlapping days" if len(keep) else f"{t}: nothing before the archive")
    return keep, note


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("files", nargs="+", type=Path)
    args = ap.parse_args()
    archive = borrow.load_archive()
    out = []
    try:
        for f in args.files:
            rows, note = import_export(f, archive)
            out.append(rows)
            print(note)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)
    path = config.BORROW_BACKFILL_CSV
    old = pd.read_csv(path, dtype={"ticker": str}, parse_dates=["date"]) if path.exists() else None
    new = pd.concat([x for x in ([old] if old is not None else []) + out if len(x)], ignore_index=True)
    new = new.drop_duplicates(["date", "ticker"], keep="last").sort_values(["ticker", "date"])
    new["date"] = new["date"].dt.strftime("%Y-%m-%d")
    new.to_csv(path, index=False, lineterminator="\n")
    print(f"Wrote {path} ({len(new)} rows)")


if __name__ == "__main__":
    main()
