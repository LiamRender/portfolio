"""Load and validate the hand-edited input files.

`data/trades.csv` is the single source of truth. One row per event, ticker on every row:

    date,ticker,action,direction,price,weight,note

action     OPEN | ADD | TRIM | CLOSE | HOLD | NOTE | AVOID
direction  LONG | SHORT   (OPEN only; later rows inherit it)
price      execution price on that date (blank -> that day's close, with a warning)
weight     target position size after the event, % of NAV, always positive. Required on
           OPEN/ADD/TRIM (CLOSE -> 0; HOLD/NOTE/AVOID -> ignored). Whatever is not invested is
           cash. ADD/TRIM are judged against the position's *drifted* weight on the day, so the
           simulation (not this file) checks that an ADD really buys and a TRIM really sells.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

import pandas as pd

from . import config

ACTIONS = {"OPEN", "ADD", "TRIM", "CLOSE", "HOLD", "NOTE", "AVOID"}
TRADE_ACTIONS = {"OPEN", "ADD", "TRIM", "CLOSE"}
DIRECTIONS = {"LONG", "SHORT"}
TRADE_COLUMNS = ["date", "ticker", "action", "direction", "price", "weight", "note"]


class ValidationError(Exception):
    pass


@dataclass
class Inputs:
    trades: pd.DataFrame
    tickers: pd.DataFrame
    catalysts: pd.DataFrame
    profile: dict
    warnings: list[str] = field(default_factory=list)


def _read_csv(path) -> pd.DataFrame:
    # utf-8-sig: Excel writes a BOM when saving "CSV UTF-8".
    df = pd.read_csv(path, encoding="utf-8-sig", dtype=str, keep_default_na=False)
    df.columns = [c.strip().lower() for c in df.columns]
    return df.apply(lambda s: s.str.strip())


def _parse_dates(s: pd.Series, where: str) -> pd.Series:
    # format="mixed" accepts ISO dates and whatever Excel re-saves them as (e.g. 11/9/2026).
    out = pd.to_datetime(s, format="mixed", errors="coerce")
    bad = s[out.isna() & (s != "")]
    if len(bad):
        raise ValidationError(f"{where}: unparseable dates: {sorted(set(bad))}")
    return out


def _num(s: pd.Series, where: str) -> pd.Series:
    cleaned = s.str.replace(r"[$,%]", "", regex=True)
    out = pd.to_numeric(cleaned, errors="coerce")
    bad = s[out.isna() & (s != "")]
    if len(bad):
        raise ValidationError(f"{where}: non-numeric values: {sorted(set(bad))}")
    return out


def load_trades(path=config.TRADES_CSV) -> tuple[pd.DataFrame, list[str]]:
    df = _read_csv(path)
    missing = [c for c in TRADE_COLUMNS if c not in df.columns]
    if missing:
        raise ValidationError(f"trades.csv is missing columns: {missing}")
    df = df[TRADE_COLUMNS].copy()
    df = df[(df["ticker"] != "") | (df["action"] != "")]  # drop blank lines
    df["row"] = df.index + 2  # spreadsheet row number, for error messages
    df["ticker"] = df["ticker"].str.upper()
    df["action"] = df["action"].str.upper()
    df["direction"] = df["direction"].str.upper()
    df["date"] = _parse_dates(df["date"], "trades.csv")
    df["price"] = _num(df["price"], "trades.csv price")
    df["weight"] = _num(df["weight"], "trades.csv weight")
    df = df.sort_values(["date", "row"], kind="stable").reset_index(drop=True)
    warnings = validate_trades(df)
    return df, warnings


def validate_trades(df: pd.DataFrame) -> list[str]:
    """Raise on anything that would make the numbers wrong; return soft warnings."""
    errors, warnings = [], []
    for r in df.itertuples():
        loc = f"trades.csv row {r.row} ({r.ticker} {r.action})"
        if not r.ticker:
            errors.append(f"{loc}: ticker is blank")
        if r.action not in ACTIONS:
            errors.append(f"{loc}: action must be one of {sorted(ACTIONS)}")
        if pd.isna(r.date):
            errors.append(f"{loc}: date is blank")
        if r.action == "OPEN" and r.direction not in DIRECTIONS:
            errors.append(f"{loc}: OPEN needs direction LONG or SHORT")
        if r.action != "OPEN" and r.direction and r.direction not in DIRECTIONS:
            errors.append(f"{loc}: direction must be LONG, SHORT or blank")
        if pd.notna(r.weight) and r.weight < 0:
            errors.append(f"{loc}: weight is a size, enter it as a positive % (direction sets the sign)")
        if pd.notna(r.price) and r.price <= 0:
            errors.append(f"{loc}: price must be positive")
        if r.action in {"OPEN", "ADD", "TRIM"} and pd.isna(r.weight):
            errors.append(f"{loc}: {r.action} needs the target weight (% of NAV) after the trade")
        if r.action in {"OPEN", "ADD", "TRIM"} and pd.notna(r.weight) and r.weight == 0:
            errors.append(f"{loc}: weight 0 means the position is gone; use CLOSE")
        if pd.notna(r.weight) and r.weight > config.MAX_POSITION_WEIGHT:
            errors.append(f"{loc}: weight {r.weight:g}% is above the {config.MAX_POSITION_WEIGHT:g}% max position size")
        if r.action in TRADE_ACTIONS and pd.isna(r.price):
            warnings.append(f"{loc}: no price, using that day's market close")

    # Lifecycle: OPEN -> (ADD|TRIM|HOLD|NOTE)* -> CLOSE, per ticker.
    for ticker, g in df.groupby("ticker", sort=False):
        is_open = False
        for r in g.itertuples():
            loc = f"trades.csv row {r.row} ({ticker} {r.action})"
            if r.action == "OPEN":
                if is_open:
                    errors.append(f"{loc}: {ticker} is already open; use ADD to increase it")
                is_open = True
            elif r.action in {"ADD", "TRIM", "CLOSE", "HOLD"} and not is_open:
                errors.append(f"{loc}: no open {ticker} position to {r.action}")
            if r.action == "CLOSE":
                is_open = False
            if r.action == "AVOID" and is_open:
                errors.append(f"{loc}: AVOID while a position is open")
    if errors:
        raise ValidationError("trades.csv has problems:\n  " + "\n  ".join(errors))
    return warnings


CATALYST_TYPES = {"FDA", "DATA", "REGULATORY", "EARNINGS", "OTHER"}


def parse_window(s: str) -> tuple[pd.Timestamp, pd.Timestamp, str]:
    """A catalyst date: exact day or a guided window -> (start, end, display label).

    Accepts 2026-12-30, 2027-02 (a month), 2027-Q1, 2027-H2, or 2027 (a year).
    """
    s = s.strip().upper()
    m = pd.Series([s]).str.extract(r"^(\d{4})(?:-(Q[1-4]|H[12]|\d{2})(?:-(\d{2}))?)?$").iloc[0]
    if m.isna().all():
        raise ValueError(s)
    year, part, day = m[0], m[1], m[2]
    y = int(year)
    if isinstance(day, str):
        d = pd.Timestamp(f"{year}-{part}-{day}")
        return d, d, f"{d:%b} {d.day}, {y}"
    if not isinstance(part, str):
        return pd.Timestamp(y, 1, 1), pd.Timestamp(y, 12, 31), f"{y}"
    if part.startswith("Q"):
        q = int(part[1])
        start = pd.Timestamp(y, 3 * q - 2, 1)
        return start, start + pd.offsets.QuarterEnd(0), f"{part} {y}"
    if part.startswith("H"):
        h = int(part[1])
        return pd.Timestamp(y, 6 * h - 5, 1), pd.Timestamp(y, 6 * h, 30 if h == 1 else 31), f"{'1H' if h == 1 else '2H'} {y}"
    start = pd.Timestamp(y, int(part), 1)
    return start, start + pd.offsets.MonthEnd(0), f"{start:%b} {y}"


def load_catalysts(path=config.CATALYSTS_CSV) -> pd.DataFrame:
    cols = ["date", "ticker", "type", "event", "note"]
    if not path.exists():
        return pd.DataFrame(columns=cols + ["start", "end", "when"])
    df = _read_csv(path)
    for c in cols:
        if c not in df.columns:
            df[c] = ""
    df = df[(df["ticker"] != "") | (df["event"] != "")].copy()
    df["row"] = df.index + 2
    df["ticker"] = df["ticker"].str.upper()
    df["type"] = df["type"].str.upper().replace("", "OTHER")
    errors, parsed = [], []
    for r in df.itertuples():
        loc = f"catalysts.csv row {r.row} ({r.ticker})"
        try:
            parsed.append(parse_window(r.date))
        except ValueError:
            errors.append(f"{loc}: date '{r.date}' must look like 2027-01-29, 2027-02, 2027-Q1, 2027-H2 or 2027")
            parsed.append((pd.NaT, pd.NaT, ""))
        if r.type not in CATALYST_TYPES:
            errors.append(f"{loc}: type must be one of {sorted(CATALYST_TYPES)}")
        if not r.event:
            errors.append(f"{loc}: event is blank")
    if errors:
        raise ValidationError("catalysts.csv has problems:\n  " + "\n  ".join(errors))
    df["start"] = [p[0] for p in parsed]
    df["end"] = [p[1] for p in parsed]
    df["when"] = [p[2] for p in parsed]
    return df.sort_values(["end", "start", "ticker"]).reset_index(drop=True)


def load_inputs() -> Inputs:
    trades, warnings = load_trades()

    tickers = _read_csv(config.TICKERS_CSV)
    for col in ["ticker", "name", "sector", "model_url", "thesis_url", "beta_override", "borrow_fee"]:
        if col not in tickers.columns:
            tickers[col] = ""
    tickers["ticker"] = tickers["ticker"].str.upper()
    tickers["beta_override"] = _num(tickers["beta_override"], "tickers.csv beta_override")
    tickers["borrow_fee"] = _num(tickers["borrow_fee"], "tickers.csv borrow_fee")
    neg = tickers["ticker"][tickers["borrow_fee"] < 0].tolist()
    if neg:
        raise ValidationError(f"tickers.csv borrow_fee must be >= 0 (annual %): {neg}")
    dupes = tickers["ticker"][tickers["ticker"].duplicated()].tolist()
    if dupes:
        raise ValidationError(f"tickers.csv lists these tickers twice: {dupes}")
    unknown = sorted(set(trades["ticker"]) - set(tickers["ticker"]))
    if unknown:
        warnings.append(f"tickers.csv has no row for {unknown} (sector shows as 'Other')")
    tickers = tickers.set_index("ticker")

    catalysts = load_catalysts()

    profile = json.loads(config.PROFILE_JSON.read_text(encoding="utf-8")) if config.PROFILE_JSON.exists() else {}
    return Inputs(trades, tickers, catalysts, profile, warnings)
