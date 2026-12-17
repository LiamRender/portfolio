"""Model-portfolio simulation and per-trade lifecycle math.

Portfolio model
---------------
* Starts at START_NAV dollars, all cash. Cash (including short-sale proceeds) earns the T-bill
  rate; if longs ever exceed NAV plus short proceeds, the negative cash is a margin loan that
  costs the same rate (and the build warns).
* Each OPEN/ADD/TRIM/CLOSE sets the position to `weight`% of NAV (negative for shorts),
  executed at the recorded price. Between events, share counts are fixed, so weights drift
  with prices like a real book (no hidden daily rebalancing). An ADD/TRIM therefore buys or
  sells whatever it takes to get from the *drifted* weight to the target.
* All return math uses dividend- and split-adjusted prices; recorded prices are converted to
  that basis on their trade date (see Market.to_adjusted).
* Long cap: when a day's long OPEN/ADD takes total long exposure above LONG_CAP_TRIGGER of NAV
  (at that day's close), every long except pair-trade legs (LONG_CAP_EXEMPT), including that day's
  buys, is trimmed by the same fraction so total longs end at LONG_CAP_TARGET.
  `apply_long_cap` writes those trims into the trade log as TRIM rows (auto=True).
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np
import pandas as pd

from . import config
from .io import TRADE_ACTIONS
from .market import Market


# --------------------------------------------------------------------------- market prep

# Gaps bridged by real closes no further apart than this count as market data filled between weekly closes
# (not flagged as interpolated on the site).
MAX_FILL_GAP_DAYS = 10

def add_manual_points(mkt: Market, manual: pd.DataFrame | None) -> tuple[Market, list[str]]:
    """Put data/manual_prices.csv closes into the market data on the days it has no price, so a stock whose
    history the feed no longer serves (e.g. after an acquisition) still gets a real beta and a real price path.
    Real market prices are never overwritten; days in between stay empty (interpolated later, if held).
    Manual closes are used as both close and adjusted close, so use them only for names without dividends."""
    if manual is None or not len(manual):
        return mkt, []
    adj, close, warnings = mkt.adj.copy(), mkt.close.copy(), []
    for t, g in manual.groupby("ticker"):
        if t not in adj:
            continue
        added = 0
        for r in g.itertuples():
            if r.date in adj.index and pd.isna(adj.at[r.date, t]):
                adj.at[r.date, t] = close.at[r.date, t] = float(r.close)
                added += 1
        if added:
            warnings.append(f"{t}: {added} closes from data/manual_prices.csv fill days the market feed has no price for.")
    return replace(mkt, adj=adj, close=close), warnings


def prepare_market(mkt: Market, trades: pd.DataFrame, manual: pd.DataFrame | None = None):
    """Return (market ready for simulation, warnings, {ticker: [(start, end) interpolated spans]}).

    1. Events dated after the last available close (e.g. trades entered today before the
       close) get a calendar day of their own, marked at the recorded price; other names and
       the benchmark are carried flat.
    2. Days inside a holding period with no market price (e.g. history Yahoo no longer serves
       for an acquired company) are filled by log-linear interpolation between known prices:
       recorded trade prices, data/manual_prices.csv rows, and the first real market close.
    """
    adj, close, splits, rf = mkt.adj.copy(), mkt.close.copy(), mkt.splits.copy(), mkt.rf_daily.copy()
    warnings: list[str] = []
    interpolated: dict[str, list[tuple[pd.Timestamp, pd.Timestamp]]] = {}

    last = adj.index[-1]
    late = trades[(trades["date"] > last)]
    if len(late):
        extra = pd.DatetimeIndex(sorted(set(late["date"])))
        idx = adj.index.append(extra)
        adj, close, rf = adj.reindex(idx).ffill(), close.reindex(idx).ffill(), rf.reindex(idx).ffill()
        splits = splits.reindex(idx, fill_value=0.0)
        for r in late[late["price"].notna()].itertuples():
            ratio = mkt.adj.at[last, r.ticker] / mkt.raw_close(r.ticker, last)
            for d in idx[idx >= r.date]:
                close.at[d, r.ticker] = r.price
                adj.at[d, r.ticker] = r.price * ratio
        warnings.append(
            f"No market close yet for {', '.join(f'{d:%Y-%m-%d}' for d in extra)}: "
            f"{', '.join(sorted(set(late[late['price'].notna()]['ticker'])))} marked at recorded prices, "
            f"everything else carried flat until the next close.")

    # Interpolate gaps inside holding periods.
    for ticker, g in trades.groupby("ticker"):
        held = g[g["action"].isin(TRADE_ACTIONS | {"HOLD"})]
        if held.empty:
            continue
        first = held["date"].min()
        closed = g[g["action"].isin(TRADE_ACTIONS)].iloc[-1]["action"] == "CLOSE"
        end = held["date"].max() if closed else adj.index[-1]
        span = adj.index[(adj.index >= first) & (adj.index <= max(end, first))]
        if not len(span):
            continue
        # Include the first trading day on/after the first event (weekend entries).
        missing = span[adj.loc[span, ticker].isna()]
        if not len(missing):
            continue
        pts = {r.date: r.price for r in held.itertuples() if pd.notna(r.price)}
        if manual is not None and len(manual):
            for r in manual[manual["ticker"] == ticker].itertuples():
                pts[r.date] = r.close
        valid = close[ticker].dropna()
        if len(valid):
            pts[valid.index[0]] = valid.iloc[0]
        pts = pd.Series(pts).sort_index()
        if len(pts) < 2:
            raise ValueError(f"{ticker}: no market prices for {missing[0]:%Y-%m-%d}..{missing[-1]:%Y-%m-%d} "
                             f"and too few recorded prices to fill the gap. Add rows to data/manual_prices.csv.")
        x = pts.index.map(pd.Timestamp.toordinal).values.astype(float)
        fill = np.exp(np.interp(missing.map(pd.Timestamp.toordinal).values.astype(float), x, np.log(pts.values)))
        close.loc[missing, ticker] = fill
        adj.loc[missing, ticker] = fill
        # With real closes at least weekly across the gap (e.g. weekly manual_prices rows), the path is market
        # data filled between weekly closes: noted, not flagged. Longer gaps are flagged as interpolated.
        inside = pts[(pts.index >= missing[0] - pd.Timedelta(days=10)) & (pts.index <= missing[-1] + pd.Timedelta(days=10))]
        widest = inside.index.to_series().diff().max() if len(inside) > 1 else pd.Timedelta(days=10 ** 4)
        if widest <= pd.Timedelta(days=MAX_FILL_GAP_DAYS):
            warnings.append(f"{ticker}: {missing[0]:%Y-%m-%d} to {missing[-1]:%Y-%m-%d} priced from weekly closes "
                            f"(data/manual_prices.csv); days between them are filled log-linearly.")
        else:
            interpolated[ticker] = [(missing[0], missing[-1])]
            warnings.append(f"{ticker}: no market prices {missing[0]:%Y-%m-%d} to {missing[-1]:%Y-%m-%d}; "
                            f"interpolated between {len(pts)} known prices (daily returns there are approximate).")

    return replace(mkt, adj=adj, close=close, splits=splits, rf_daily=rf), warnings, interpolated


# --------------------------------------------------------------------------- simulation

@dataclass
class SimResult:
    nav: pd.Series               # portfolio value, starts at START_NAV
    cash: pd.Series
    weights: pd.DataFrame        # signed position weights (fraction of NAV), end of day
    contrib: pd.DataFrame        # daily P&L contribution per ticker, fraction of prior NAV
    interest_contrib: pd.Series  # daily contribution from cash interest
    borrow: pd.DataFrame = None  # daily stock-borrow fee paid per ticker, in dollars (shorts only)
    exec_prices: dict = field(default_factory=dict)  # trades row index -> adjusted exec price
    # trades row index -> (abs units before, abs units after, adjusted exec price)
    fills: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    start_nav: float = config.START_NAV
    # long-cap trims made by the simulation: dicts of date, ticker, weight (% of pre-trade NAV), long exposure
    auto_trims: list = field(default_factory=list)


def target_weight(row) -> float:
    return 0.0 if row.action == "CLOSE" else float(row.weight)


def simulate(trades: pd.DataFrame, mkt: Market, start_nav: float = config.START_NAV,
             borrow_fees: dict | None = None, long_cap: bool = True) -> SimResult:
    """borrow_fees: ticker -> annual stock-loan fee (decimal) charged on short market value, actual/360:
    a constant, or a Series by date (the rate on the prior day applies to each night).
    long_cap: apply the long-exposure cap (see module docstring); the trims go to SimResult.auto_trims."""
    borrow_fees = borrow_fees or {}
    tr = trades[trades["action"].isin(TRADE_ACTIONS)].copy()
    tr["eff"] = tr["date"].map(mkt.trading_day_on_or_after)
    if tr["eff"].isna().any():
        raise ValueError(f"Trades after the last price date: {tr[tr['eff'].isna()][['ticker', 'date']].values}")
    tickers = sorted(tr["ticker"].unique())
    dates = mkt.dates[mkt.dates >= tr["eff"].min()]
    px = mkt.adj.loc[dates, tickers]
    rf = mkt.rf_daily.reindex(dates).fillna(0.0)
    by_day = {d: g for d, g in tr.groupby("eff", sort=False)}

    shares = pd.Series(0.0, index=tickers)
    sign: dict[str, int] = {}
    cash, prev_nav, prev_p = start_nav, start_nav, None
    navs, cashes, weights, contribs, interest, borrows = [], [], [], [], [], []
    fee = pd.DataFrame({t: (v.reindex(dates).ffill().bfill() if isinstance(v := borrow_fees.get(t, 0.0), pd.Series)
                            else float(v)) for t in tickers}, index=dates, dtype=float).fillna(0.0)
    exec_prices, fills, warnings, auto_trims = {}, {}, [], []
    worst_cash = (0.0, None)

    for i, d in enumerate(dates):
        p = px.loc[d]
        held = shares[shares != 0].index
        if p[held].isna().any():
            raise ValueError(f"{d:%Y-%m-%d}: missing price for held {list(p[held][p[held].isna()].index)}")
        p0 = p.fillna(0.0)
        int_today = cash * rf.iloc[i - 1] if i else 0.0
        cash += int_today
        pnl = shares * (p0 - prev_p) if prev_p is not None else pd.Series(0.0, index=tickers)
        # Stock-loan fee on shorts held overnight: short value at the prior close x fee x days / 360.
        borrow = pd.Series(0.0, index=tickers)
        if i:
            days = (d - dates[i - 1]).days
            borrow = (-shares).clip(lower=0) * prev_p * fee.iloc[i - 1] * days / 360
            cash -= float(borrow.sum())
            pnl = pnl - borrow

        if d in by_day:
            nav_pre = cash + float((shares * p0).sum())
            for r in by_day[d].itertuples():
                t = r.ticker
                if r.action == "OPEN":
                    sign[t] = 1 if r.direction == "LONG" else -1
                ex = mkt.to_adjusted(t, d, r.price) if pd.notna(r.price) else float(p[t])
                exec_prices[r.Index] = ex
                tgt = sign[t] * target_weight(r) / 100.0 * nav_pre / ex
                before = shares[t]
                delta = tgt - before
                fills[r.Index] = (abs(before), abs(tgt), ex)
                drifted = abs(before) * ex / nav_pre
                if r.action == "ADD" and abs(tgt) < abs(before):
                    warnings.append(f"{t} ADD {r.date:%Y-%m-%d}: the position had drifted to {drifted:.1%} of NAV, "
                                    f"so getting to {r.weight:g}% sold shares. Should this row be a TRIM?")
                if r.action == "TRIM" and abs(tgt) > abs(before):
                    warnings.append(f"{t} TRIM {r.date:%Y-%m-%d}: the position had drifted to {drifted:.1%} of NAV, "
                                    f"so getting to {r.weight:g}% bought shares. Should this row be an ADD?")
                cash -= delta * ex
                pnl[t] += delta * (p0[t] - ex)  # slippage between recorded price and the close
                shares[t] = tgt if r.action != "CLOSE" else 0.0

            added_long = any(r.action in ("OPEN", "ADD") and sign.get(r.ticker) == 1
                             and r.ticker not in config.LONG_CAP_EXEMPT for r in by_day[d].itertuples())
            longs = shares[shares > 0].index
            long_val = float((shares[longs] * p0[longs]).sum())
            nav_now = cash + float((shares * p0).sum())
            if long_cap and added_long and long_val > config.LONG_CAP_TRIGGER * nav_now:
                # Trim every long by the same fraction, at the close (NAV is unchanged by trading at the close).
                # Pair-trade legs are left alone; every other long (including today's buys) is cut equally.
                trim = [t for t in longs if t not in config.LONG_CAP_EXEMPT]
                kept = long_val - float((shares[trim] * p0[trim]).sum())
                f = max(0.0, config.LONG_CAP_TARGET * nav_now - kept) / (long_val - kept)
                for t in trim:
                    new = shares[t] * f
                    cash += (shares[t] - new) * p0[t]
                    shares[t] = new
                    auto_trims.append(dict(date=d, ticker=t, weight=new * p0[t] / nav_pre * 100,
                                           exposure=long_val / nav_now, cut=1 - f))

        nav = cash + float((shares * p0).sum())
        if cash / nav < worst_cash[0]:
            worst_cash = (cash / nav, d)
        navs.append(nav)
        cashes.append(cash)
        weights.append(shares * p0 / nav)
        contribs.append(pnl / prev_nav)
        interest.append(int_today / prev_nav)
        borrows.append(borrow)
        prev_nav, prev_p = nav, p0

    return SimResult(
        nav=pd.Series(navs, index=dates), cash=pd.Series(cashes, index=dates),
        weights=pd.DataFrame(weights, index=dates), contrib=pd.DataFrame(contribs, index=dates),
        interest_contrib=pd.Series(interest, index=dates), borrow=pd.DataFrame(borrows, index=dates),
        exec_prices=exec_prices, fills=fills, start_nav=start_nav, auto_trims=auto_trims,
        warnings=warnings + ([f"Cash went negative (lowest {worst_cash[0]:.1%} of NAV on {worst_cash[1]:%Y-%m-%d}): "
                              "longs exceeded NAV plus short proceeds; the shortfall is financed at the T-bill rate."]
                             if worst_cash[1] is not None else []))


def apply_long_cap(trades: pd.DataFrame, mkt: Market, **sim_kw) -> tuple[pd.DataFrame, SimResult]:
    """Simulate with the long cap, write its trims into the trade log as TRIM rows (auto=True, at that day's
    close, last on their day; `mkt` is the prepared market, so gaps are already filled), and simulate the augmented log, which reproduces the same book.
    Returns (trades with the auto rows, SimResult whose fills cover every row)."""
    sim = simulate(trades, mkt, **sim_kw)
    trades = trades.assign(auto=False)
    if not sim.auto_trims:
        return trades, sim
    base = int(trades["row"].max()) + 1 if "row" in trades and len(trades) else 0
    rows = []
    for k, a in enumerate(sim.auto_trims):
        rows.append(dict(
            date=a["date"], ticker=a["ticker"], action="TRIM", direction="", price=mkt.raw_close(a["ticker"], a["date"]),
            weight=a["weight"], row=base + k, auto=True,
            note="Trimmed portfolio to allow additional positions."))
    out = pd.concat([trades, pd.DataFrame(rows)], ignore_index=True)
    out = out.sort_values(["date", "row"], kind="stable").reset_index(drop=True)
    sim2 = simulate(out, mkt, **sim_kw)
    if sim2.auto_trims:
        raise RuntimeError("long cap did not converge: the trims written to the log left longs above the cap")
    return out, sim2


def dollar_contributions(sim: SimResult) -> SimResult:
    """The same result with contributions restated as dollar P&L / starting value, so that every position's
    contribution plus cash interest adds up exactly to the portfolio's total (compounded) return.
    The daily-return version (P&L / prior NAV) stays in `sim` for regressions."""
    prev_nav = sim.nav.shift(1).fillna(sim.start_nav)
    scale = prev_nav / sim.start_nav
    return replace(sim, contrib=sim.contrib.mul(scale, axis=0), interest_contrib=sim.interest_contrib * scale)


# --------------------------------------------------------------------------- beta

def estimate_beta(adj: pd.DataFrame, ticker: str, asof: pd.Timestamp,
                  bench: str = config.BENCHMARK) -> tuple[float | None, str]:
    """OLS beta vs the benchmark using data up to `asof` (no look-ahead)."""
    if ticker not in adj:
        return None, "no data"
    s = adj[[ticker, bench]].loc[:asof].dropna()
    if len(s) < 2:
        return None, "no data"
    wk = s.resample("W-FRI").last().pct_change().dropna().iloc[-config.BETA_WEEKS:]
    if len(wk) >= config.BETA_MIN_WEEKS:
        return float(wk[ticker].cov(wk[bench]) / wk[bench].var()), f"{len(wk)}w weekly"
    dy = s.pct_change().dropna().iloc[-252:]
    if len(dy) >= config.BETA_MIN_DAYS:
        return float(dy[ticker].cov(dy[bench]) / dy[bench].var()), f"{len(dy)}d daily"
    return None, "insufficient history"


def position_beta(stock_beta, direction: str):
    """Market exposure per dollar of the position: a short carries the negative of the stock's beta."""
    if stock_beta is None:
        return None
    return -stock_beta if direction == "SHORT" else stock_beta


def resolve_beta(raw_adj: pd.DataFrame, ticker: str, asof: pd.Timestamp, override) -> tuple[float, str]:
    if override is not None and pd.notna(override):
        return float(override), "override"
    b, how = estimate_beta(raw_adj, ticker, asof)
    if b is None:
        return 1.0, f"assumed 1.0 ({how})"
    return b, how


# --------------------------------------------------------------------------- lifecycles

def lifecycles(trades: pd.DataFrame) -> list[dict]:
    """Group events into positions (OPEN..CLOSE)."""
    positions, current, last_closed = [], {}, {}
    for r in trades.itertuples():
        ev = dict(idx=r.Index, date=r.date, action=r.action, price=r.price,
                  weight=r.weight, note=r.note, auto=bool(getattr(r, "auto", False)))
        if r.action == "OPEN":
            pos = dict(ticker=r.ticker, direction=r.direction, open_date=r.date, close_date=None, events=[ev])
            current[r.ticker] = pos
            positions.append(pos)
        elif r.ticker in current:
            pos = current[r.ticker]
            pos["events"].append(ev)
            if r.action == "CLOSE":
                pos["close_date"] = r.date
                last_closed[r.ticker] = current.pop(r.ticker)
        elif r.action == "NOTE" and r.ticker in last_closed:
            last_closed[r.ticker]["events"].append(ev)  # post-mortem after the close
    return positions


def flows_return(flows: list[tuple[str, float, float]], mark: float | None) -> float:
    """Long-style return of a series of fills on one position.

    flows: ("BUY", dollars invested, price) or ("SELL", fraction of units held that is sold, price),
    in time order. Cost is share-weighted (never an average of entry prices). Units still held at
    the end are marked at `mark`. Return = (sale proceeds + marked value) / dollars invested - 1.
    """
    units = cost = proceeds = 0.0
    for kind, amount, price in flows:
        if kind == "BUY":
            units += amount / price
            cost += amount
        else:
            proceeds += units * amount * price
            units *= 1 - amount
    if units and mark is not None:
        proceeds += units * mark
    return proceeds / cost - 1 if cost else float("nan")


def fill_flow(action: str, fill: tuple) -> tuple[str, float] | None:
    """Turn a simulated fill into ("BUY", dollars) or ("SELL", fraction of units); None if no change."""
    before, after, ex = fill
    if after > before:
        return "BUY", (after - before) * ex
    if after < before and before > 0:
        return "SELL", 1.0 if action == "CLOSE" else (before - after) / before
    return None


def running_return(pos: dict, mkt: Market, sim: SimResult) -> pd.Series:
    """Position return (direction-adjusted) at each close while it is held, from its actual fills.

    Same definition as the trade's headline return: (sale proceeds + units held x price) / dollars
    invested - 1, negated for shorts. Used to check the short stop-loss rule day by day.
    """
    fills = {}
    for e in pos["events"]:
        if e["action"] in TRADE_ACTIONS and e["idx"] in sim.fills:
            f = fill_flow(e["action"], sim.fills[e["idx"]])
            if f is not None:
                fills.setdefault(mkt.trading_day_on_or_after(e["date"]), []).append((*f, sim.fills[e["idx"]][2]))
    t = pos["ticker"]
    lo = mkt.trading_day_on_or_after(pos["open_date"])
    hi = mkt.trading_day_on_or_after(pos["close_date"]) if pos["close_date"] is not None else mkt.dates[-1]
    units = cost = proceeds = fees = 0.0
    out = {}
    for d in mkt.dates[(mkt.dates >= lo) & (mkt.dates <= hi)]:
        if d > lo and sim.borrow is not None and t in sim.borrow:
            fees += float(sim.borrow.at[d, t])
        for kind, amount, price in fills.get(d, []):
            if kind == "BUY":
                units += amount / price
                cost += amount
            else:
                proceeds += units * amount * price
                units *= 1 - amount
        if cost:
            r = (proceeds + units * float(mkt.adj.at[d, t])) / cost - 1
            out[d] = -r - fees / cost if pos["direction"] == "SHORT" else r
    return pd.Series(out, dtype=float)


def capm_index(mkt: Market, beta: float, bench: str = config.BENCHMARK) -> pd.Series:
    """Price path of a CAPM-fair asset with this beta: daily rf + beta * (rm - rf), rm = `bench`."""
    rm = mkt.adj[bench].pct_change().fillna(0.0)
    rf = mkt.rf_daily.reindex(rm.index).fillna(0.0)
    return (1 + rf + beta * (rm - rf)).cumprod()


def trade_metrics(pos: dict, mkt: Market, raw_adj: pd.DataFrame, sim: SimResult,
                  beta_override, asof: pd.Timestamp, sector_alpha: bool = False) -> dict:
    """sector_alpha: also compute alpha against the sector index (XBI) with the stock's beta to it, for
    biotech names: the same CAPM construction with XBI in place of SPY."""
    t, short = pos["ticker"], pos["direction"] == "SHORT"
    trades_ev = [e for e in pos["events"] if e["action"] in TRADE_ACTIONS]
    open_d = mkt.trading_day_on_or_after(pos["open_date"])
    end_d = mkt.trading_day_on_or_after(pos["close_date"]) if pos["close_date"] is not None else mkt.dates[-1]
    beta, beta_src = resolve_beta(raw_adj, t, open_d, beta_override)

    capm = capm_index(mkt, beta)
    spy = mkt.adj[config.BENCHMARK]
    sec = mkt.adj[config.SECTOR_BENCHMARK] if config.SECTOR_BENCHMARK in mkt.adj else None
    # The CAPM, SPY and sector-index comparisons invest the same dollars and sell the same fractions on the same days.
    sec_beta = sec_beta_src = sec_capm = None
    if sector_alpha and sec is not None:
        sec_beta, sec_beta_src = estimate_beta(raw_adj, t, open_d, bench=config.SECTOR_BENCHMARK)
        if sec_beta is None:
            sec_beta, sec_beta_src = 1.0, f"assumed 1.0 ({sec_beta_src})"
        sec_capm = capm_index(mkt, sec_beta, config.SECTOR_BENCHMARK)
    flows, flows_capm, flows_spy, flows_sec, flows_sec_capm = [], [], [], [], []
    for e in trades_ev:
        f = fill_flow(e["action"], sim.fills[e["idx"]]) if e["idx"] in sim.fills else None
        if f is None:
            continue
        d = mkt.trading_day_on_or_after(e["date"])
        kind, amount = f
        flows.append((kind, amount, sim.fills[e["idx"]][2]))
        flows_capm.append((kind, amount, float(capm.at[d])))
        flows_spy.append((kind, amount, float(spy.at[d])))
        if sec is not None:
            flows_sec.append((kind, amount, float(sec.at[d])))
        if sec_capm is not None:
            flows_sec_capm.append((kind, amount, float(sec_capm.at[d])))
    is_open = pos["close_date"] is None
    long_ret = flows_return(flows, float(mkt.adj.at[end_d, t]) if is_open else None)
    capm_ret = flows_return(flows_capm, float(capm.at[end_d]) if is_open else None)
    spy_ret = flows_return(flows_spy, float(spy.at[end_d]) if is_open else None)
    sec_ret = flows_return(flows_sec, float(sec.at[end_d]) if is_open else None) if sec is not None else None
    sec_capm_ret = flows_return(flows_sec_capm, float(sec_capm.at[end_d]) if is_open else None) \
        if sec_capm is not None else None

    # Shorts pay the stock-loan fee: total fee dollars over the dollars put to work.
    invested = sum(a for k, a, _ in flows if k == "BUY")
    fees = float(sim.borrow.loc[(sim.borrow.index > open_d) & (sim.borrow.index <= end_d), t].sum())         if short and sim.borrow is not None and t in sim.borrow else 0.0
    borrow_cost = fees / invested if invested else 0.0
    ret = -long_ret - borrow_cost if short else long_ret
    alpha = -(long_ret - capm_ret) - borrow_cost if short else long_ret - capm_ret
    sector_alpha_v = None if sec_capm_ret is None else (
        -(long_ret - sec_capm_ret) - borrow_cost if short else long_ret - sec_capm_ret)
    days = int((end_d - open_d).days)
    ann = (1 + ret) ** (365 / days) - 1 if days >= config.MIN_DAYS_TO_ANNUALIZE and ret > -1 else None

    lo, hi = open_d, end_d
    contrib = float(sim.contrib.loc[lo:hi, t].sum()) if t in sim.contrib else 0.0
    w_now = float(sim.weights[t].iloc[-1]) if (is_open and t in sim.weights) else 0.0
    entry_raw = next((e["price"] for e in trades_ev if e["action"] == "OPEN"), None)
    exit_raw = next((e["price"] for e in trades_ev if e["action"] == "CLOSE"), None)

    return dict(
        ticker=t, direction=pos["direction"], status="OPEN" if is_open else "CLOSED",
        open_date=open_d, close_date=None if is_open else end_d, days=days,
        entry_price=entry_raw, exit_price=exit_raw,
        current_price=float(mkt.close[t].iloc[-1]) if is_open else None,
        ret=ret, ann_ret=ann, spy_ret=spy_ret, sector_bench_ret=sec_ret, capm_ret=(-capm_ret if short else capm_ret),
        alpha=alpha, beta=beta, beta_source=beta_src,
        sector_alpha=sector_alpha_v, sector_beta=sec_beta, sector_beta_source=sec_beta_src, contribution=contrib, borrow_cost=borrow_cost,
        weight_now=w_now, win=bool(ret > 0), alpha_win=bool(alpha > 0), invested=invested,
        events=pos["events"],
    )


def combine_pair(legs: list[dict], name: str, label: str) -> dict:
    """One trade from the legs of a pair trade, for hit rates, averages and the trade list.

    Each leg's return and alpha are per dollar put to work in it (dollars bought for a long, dollars
    shorted for a short). The pair's are per dollar of gross capital across both legs: the legs' total
    P&L (and total alpha) over their total dollars, i.e. the dollar-weighted average of the legs.
    Contribution is the legs' sum; beta is the dollar-weighted signed beta (net market exposure per $)."""
    tot = sum(l["invested"] for l in legs)
    w = [l["invested"] / tot if tot else 1 / len(legs) for l in legs]
    wavg = lambda k: float(sum(wi * l[k] for wi, l in zip(w, legs)))
    signed = lambda l, b: (-b if l["direction"] == "SHORT" else b)
    ret, alpha = wavg("ret"), wavg("alpha")
    is_open = any(l["status"] == "OPEN" for l in legs)
    days = max(l["days"] for l in legs)
    first = legs[0]
    return dict(
        ticker=name, name=label, direction="PAIR", status="OPEN" if is_open else "CLOSED", is_pair=True,
        open_date=min(l["open_date"] for l in legs),
        close_date=None if is_open else max(l["close_date"] for l in legs), days=days,
        entry_price=None, exit_price=None, current_price=None,
        ret=ret, ann_ret=(1 + ret) ** (365 / days) - 1 if days >= config.MIN_DAYS_TO_ANNUALIZE and ret > -1 else None,
        spy_ret=first["spy_ret"], sector_bench_ret=first["sector_bench_ret"], capm_ret=wavg("capm_ret"),
        alpha=alpha, beta=float(sum(wi * signed(l, l["beta"]) for wi, l in zip(w, legs))), beta_source="legs, dollar-weighted",
        sector_alpha=None, sector_beta=None, sector_beta_source=None,
        contribution=float(sum(l["contribution"] for l in legs)),
        borrow_cost=float(sum(wi * l["borrow_cost"] for wi, l in zip(w, legs))),
        weight_now=float(sum(l["weight_now"] for l in legs)), invested=tot,
        win=bool(ret > 0), alpha_win=bool(alpha > 0), legs=legs, leg_weights=w,
    )
