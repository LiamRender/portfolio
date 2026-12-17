"""Real stock-borrow (stock-loan) fees for shorts.

Source: Interactive Brokers' published daily borrow fees, via iBorrowDesk (free, keyless). iBorrowDesk only
keeps about a year of history, so every fetched day is archived in `data/borrow_fees.csv` (date,ticker,fee;
fee = annual %). Commit that file after a local build so the history survives once iBorrowDesk drops it.

Older history (before iBorrowDesk's window) comes from `data/borrow_fees_backfill.csv`, built once from
ChartExchange's export of the same IBKR feed by `python -m portfolio.borrow_import`; see `with_backfill`.

A short is charged, each night, the most recent archived rate on or before that day. Days before a ticker's
first archived rate fall back to the estimate in tickers.csv (`borrow_fee`), else `config.DEFAULT_BORROW_FEE`.
"""
from __future__ import annotations

import gzip
import json
import time
import urllib.request

import pandas as pd

from . import config

COLUMNS = ["date", "ticker", "fee"]


def load_archive(path=config.BORROW_FEES_CSV) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=COLUMNS)
    df = pd.read_csv(path, encoding="utf-8-sig", dtype={"ticker": str})
    df["date"] = pd.to_datetime(df["date"])
    df["ticker"] = df["ticker"].str.upper().str.strip()
    df["fee"] = pd.to_numeric(df["fee"], errors="raise")
    return df[COLUMNS]


def parse_response(body: bytes) -> dict:
    """JSON body of an iBorrowDesk reply; it may arrive gzip-compressed even unasked (urllib won't inflate it)."""
    if body[:2] == b"\x1f\x8b":
        body = gzip.decompress(body)
    return json.loads(body.decode("utf-8"))


def fetch_ibkr(ticker: str, tries: int = 4) -> pd.DataFrame:
    url = config.BORROW_FEE_URL.format(ticker=ticker)
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}),
                                        timeout=30) as r:
                daily = parse_response(r.read()).get("daily") or []
            break
        except (OSError, ValueError):  # ValueError covers bad JSON and UnicodeDecodeError
            if attempt == tries - 1:
                raise
            time.sleep(2 * (attempt + 1))
    df = pd.DataFrame([(d["date"], ticker, d["fee"]) for d in daily if d.get("fee") is not None], columns=COLUMNS)
    df["date"] = pd.to_datetime(df["date"])
    return df


def merge(archive: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    """Union of archive and new rows; for a date already archived the newly fetched value wins."""
    out = pd.concat([df for df in (archive, new) if len(df)], ignore_index=True) if len(archive) or len(new)         else archive.copy()
    out["date"] = pd.to_datetime(out["date"])
    out["fee"] = out["fee"].astype(float)
    out = out.drop_duplicates(["date", "ticker"], keep="last").sort_values(["ticker", "date"])
    return out.reset_index(drop=True)


def refresh(tickers, fetch: bool = True, path=config.BORROW_FEES_CSV) -> tuple[pd.DataFrame, list[str]]:
    """Archive plus freshly fetched rates for `tickers`; writes the archive back when it grew."""
    archive, warnings = load_archive(path), []
    if not fetch:
        return archive, warnings
    fetched = []
    for t in sorted(tickers):
        try:
            fetched.append(fetch_ibkr(t))
        except Exception as e:  # network trouble must not stop the build; archived rates still apply
            warnings.append(f"{t}: could not fetch borrow fees ({type(e).__name__}); using archived rates")
    merged = merge(archive, pd.concat(fetched, ignore_index=True)) if fetched else archive
    if len(merged) != len(archive) or not merged.equals(archive):
        out = merged.copy()
        out["date"] = out["date"].dt.strftime("%Y-%m-%d")
        out.to_csv(path, index=False, lineterminator="\n")
    return merged, warnings


def condense_intraday(df: pd.DataFrame, ticker: str, cutoff: str = config.BORROW_DAILY_CUTOFF) -> pd.DataFrame:
    """Intraday IBKR fee updates (columns updated, fee; Eastern time) -> one rate per day: the last update at or
    before `cutoff` that day, i.e. the rate in force at the close. Updates after the cutoff count toward the next day."""
    hh, mm = (int(x) for x in cutoff.split(":"))
    d = df[["updated", "fee"]].dropna().copy()
    d["updated"] = pd.to_datetime(d["updated"])
    d = d.sort_values("updated")
    d["date"] = (d["updated"] - pd.Timedelta(hours=hh, minutes=mm, seconds=1)).dt.normalize() + pd.Timedelta(days=1)
    out = d.groupby("date", as_index=False)["fee"].last()
    out["ticker"] = ticker.upper()
    return out[COLUMNS]


def load_backfill(path=config.BORROW_BACKFILL_CSV) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=COLUMNS)
    df = pd.read_csv(path, encoding="utf-8-sig", dtype={"ticker": str})
    df["date"] = pd.to_datetime(df["date"])
    df["fee"] = pd.to_numeric(df["fee"], errors="raise")
    return df[COLUMNS]


def with_backfill(archive: pd.DataFrame, backfill: pd.DataFrame) -> pd.DataFrame:
    """Archive plus backfilled history; on a date both have, the live archive wins."""
    return merge(backfill, archive) if len(backfill) else archive


def daily_rates(archive: pd.DataFrame, ticker: str, dates: pd.DatetimeIndex,
                fallback_pct: float) -> tuple[pd.Series, pd.Series]:
    """(annual fee as a decimal for each date, True where it comes from real data)."""
    obs = archive.loc[archive["ticker"] == ticker].set_index("date")["fee"].sort_index()
    real = obs.reindex(obs.index.union(dates)).ffill().reindex(dates)
    is_real = real.notna()
    return real.fillna(fallback_pct) / 100.0, is_real
