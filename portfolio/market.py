"""Market data: prices (Yahoo Finance chart API) and the risk-free rate (FRED 3-month T-bill)."""
from __future__ import annotations

import io
import json
import pickle
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import config


@dataclass
class Market:
    adj: pd.DataFrame     # dividend+split adjusted close: used for all return math
    close: pd.DataFrame   # split-adjusted close, no dividend adjustment
    splits: pd.DataFrame  # split ratio on split dates (0 elsewhere)
    rf_daily: pd.Series   # daily risk-free return on each trading day
    rf_source: str

    @property
    def dates(self) -> pd.DatetimeIndex:
        return self.adj.index

    def trading_day_on_or_after(self, d: pd.Timestamp) -> pd.Timestamp | None:
        i = self.dates.searchsorted(d)
        return self.dates[i] if i < len(self.dates) else None

    def raw_close(self, ticker: str, d: pd.Timestamp) -> float:
        """The close actually printed on day d (undo splits that happened after d)."""
        factor = 1.0
        if ticker in self.splits:
            s = self.splits[ticker]
            later = s[(s.index > d) & (s > 0)]
            factor = float(np.prod(later.values)) if len(later) else 1.0
        return float(self.close.at[d, ticker]) * factor

    def to_adjusted(self, ticker: str, d: pd.Timestamp, recorded_price: float) -> float:
        """Convert a price recorded on day d into the adjusted-price basis used for returns."""
        raw = self.raw_close(ticker, d)
        return recorded_price * float(self.adj.at[d, ticker]) / raw


UA = {"User-Agent": "Mozilla/5.0 (portfolio-tracker)"}
CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}?period1={p1}&period2={p2}&interval=1d&events=div%2Csplits&includeAdjustedClose=true"


def _get_json(url: str, tries: int = 4) -> dict:
    last = None
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                return json.loads(r.read().decode())
        except Exception as e:  # 429 rate limits, timeouts
            last = e
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"{url}: {last}")


def _chart(sym: str, start: pd.Timestamp) -> pd.DataFrame:
    """Daily close / adjusted close / split ratio for one symbol from Yahoo's chart API."""
    p1 = int(start.timestamp())
    p2 = int(time.time()) + 86400
    res = _get_json(CHART_URL.format(sym=urllib.parse.quote(sym), p1=p1, p2=p2))["chart"]["result"][0]
    offset = res["meta"].get("gmtoffset", 0)
    idx = pd.to_datetime(np.array(res.get("timestamp", []), dtype="int64") + offset, unit="s").normalize()
    q = res["indicators"]["quote"][0]
    close = pd.Series(q.get("close", []), index=idx, dtype="float64")
    adj_list = res["indicators"].get("adjclose", [{}])[0].get("adjclose")
    adj = pd.Series(adj_list, index=idx, dtype="float64") if adj_list else close.copy()
    splits = pd.Series(0.0, index=idx)
    for ev in (res.get("events", {}).get("splits") or {}).values():
        d = pd.to_datetime(ev["date"] + offset, unit="s").normalize()
        if d in splits.index:
            splits[d] = ev["numerator"] / ev["denominator"]
    df = pd.DataFrame({"close": close, "adj": adj, "split": splits})
    return df[~df.index.duplicated(keep="last")].dropna(subset=["close"])


def _download(tickers: list[str], start: pd.Timestamp) -> dict[str, pd.DataFrame]:
    out, failed = {}, {}
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(_chart, t, start): t for t in tickers}
        for f in as_completed(futs):
            t = futs[f]
            try:
                out[t] = f.result()
            except Exception as e:
                failed[t] = str(e)
    if failed:
        raise RuntimeError("Price download failed for: " + "; ".join(f"{k} ({v})" for k, v in failed.items()))
    return out


def fetch_prices(tickers: list[str], start: pd.Timestamp, use_cache: bool = True):
    tickers = sorted(set(tickers))
    start_s = start.strftime("%Y-%m-%d")
    cache = config.CACHE_DIR / "prices.pkl"
    if use_cache and cache.exists():
        with open(cache, "rb") as f:
            c = pickle.load(f)
        fresh = time.time() - c["ts"] < config.CACHE_MAX_AGE_HOURS * 3600
        if fresh and set(tickers) <= set(c["tickers"]) and c["start"] <= start_s:
            return c["adj"][tickers], c["close"][tickers], c["splits"].reindex(columns=tickers, fill_value=0)

    raw = _download(tickers, start)
    adj = pd.DataFrame({t: raw[t]["adj"] for t in tickers}).sort_index()
    close = pd.DataFrame({t: raw[t]["close"] for t in tickers}).sort_index()
    splits = pd.DataFrame({t: raw[t]["split"] for t in tickers}).sort_index().fillna(0.0)
    # Keep only days the benchmark traded; carry prices over single-name gaps (halts, delistings).
    keep = adj[config.BENCHMARK].notna() if config.BENCHMARK in adj else adj.notna().any(axis=1)
    adj, close, splits = adj[keep].ffill(), close[keep].ffill(), splits[keep]

    if use_cache:
        config.CACHE_DIR.mkdir(exist_ok=True)
        with open(cache, "wb") as f:
            pickle.dump({"ts": time.time(), "tickers": tickers, "start": start_s,
                         "adj": adj, "close": close, "splits": splits}, f)
    return adj, close, splits


def _fred_3m(start: pd.Timestamp) -> pd.Series:
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS3MO&cosd={start:%Y-%m-%d}"
    # Python's default User-Agent: FRED stalls requests carrying some custom agent strings until they time out.
    with urllib.request.urlopen(url, timeout=60) as r:
        df = pd.read_csv(io.StringIO(r.read().decode()))
    df.columns = ["date", "rate"]
    s = pd.to_numeric(df["rate"], errors="coerce")
    s.index = pd.to_datetime(df["date"])
    return s.dropna() / 100.0


def _irx(start: pd.Timestamp) -> pd.Series:
    return _chart("^IRX", start)["close"] / 100.0


def fetch_rf(dates: pd.DatetimeIndex) -> tuple[pd.Series, str]:
    """Daily risk-free return for each trading day: (1 + annual yield)^(1/252) - 1."""
    annual, source = None, ""
    for name, fn in [("FRED DGS3MO (3-month T-bill)", _fred_3m), ("^IRX (13-week T-bill)", _irx)]:
        try:
            s = fn(dates[0] - pd.Timedelta(days=10))
            if len(s):
                annual, source = s, name
                break
        except Exception:
            continue
    if annual is None:
        annual = pd.Series(config.RF_FALLBACK, index=dates)
        source = f"constant {config.RF_FALLBACK:.2%} fallback (rate feeds unavailable)"
    annual = annual.reindex(annual.index.union(dates)).ffill().bfill().reindex(dates)
    return (1 + annual) ** (1 / 252) - 1, source


def load_market(tickers: list[str], first_trade: pd.Timestamp, use_cache: bool = True) -> Market:
    start = first_trade - pd.Timedelta(days=config.HISTORY_LOOKBACK_DAYS)
    adj, close, splits = fetch_prices(list(tickers) + [config.BENCHMARK, config.SECTOR_BENCHMARK], start, use_cache)
    rf, src = fetch_rf(adj.index)
    return Market(adj, close, splits, rf, src)
