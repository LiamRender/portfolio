"""Build site/data.json from the trade log.

    python -m portfolio.build              # uses a local price cache (<12h old) if present
    python -m portfolio.build --no-cache   # always re-download (what CI does)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import sys

import numpy as np
import pandas as pd

from . import analytics, borrow, config, engine, links
from .io import ValidationError, load_inputs
from .market import load_market


def _clean(o):
    """Make a structure JSON-safe: NaN -> null, timestamps -> ISO dates, numpy -> python."""
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, (pd.Timestamp, dt.date)):
        return None if pd.isna(o) else o.strftime("%Y-%m-%d")
    if isinstance(o, (np.bool_, bool)):
        return bool(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (float, np.floating)):
        return None if (math.isnan(o) or math.isinf(o)) else float(f"{float(o):.6g}")
    if o is pd.NaT:
        return None
    return o


def _load_manual_prices():
    path = config.DATA_DIR / "manual_prices.csv"
    if not path.exists():
        return None
    df = pd.read_csv(path, encoding="utf-8-sig")
    df.columns = [c.strip().lower() for c in df.columns]
    df["date"] = pd.to_datetime(df["date"], format="mixed")
    df["ticker"] = df["ticker"].str.upper().str.strip()
    return df


def _price_sanity(trades, mkt) -> list[str]:
    out = []
    for r in trades[trades["price"].notna()].itertuples():
        d = mkt.trading_day_on_or_after(r.date)
        if d is None or r.ticker not in mkt.close or pd.isna(mkt.close.at[d, r.ticker]):
            continue
        raw = mkt.raw_close(r.ticker, d)
        dev = r.price / raw - 1
        if abs(dev) > config.PRICE_SANITY_TOLERANCE:
            out.append(f"{r.ticker} {r.action} {r.date:%Y-%m-%d}: recorded {r.price:g} vs market close "
                       f"{raw:.2f} ({dev:+.0%}). Typo, or a split-adjusted price?")
    return out


def _split_factor(mkt, t, d):
    try:
        c = float(mkt.close.at[d, t])
        return mkt.raw_close(t, d) / c if c else 1.0
    except (KeyError, ValueError):
        return 1.0


def _avg_borrow_fee(sim, tr, rates: pd.Series, is_real: pd.Series, fallback_warnings: list):
    """Calendar-day-weighted average annual fee charged over the nights the short was held, and the share
    of those nights priced with real (archived broker) rates rather than the tickers.csv estimate."""
    paid = sim.borrow[tr["ticker"]]
    paid = paid[(paid.index > tr["open_date"]) & (paid.index <= (tr["close_date"] or paid.index[-1]))]
    nights = paid.index[paid > 0]
    if len(nights) == 0:
        return None, None
    idx = sim.borrow.index
    prev = idx[idx.get_indexer(nights) - 1]
    days = pd.Series((nights - prev).days, index=prev, dtype=float)
    avg = float((rates.reindex(prev) * days).sum() / days.sum())
    real = float((is_real.reindex(prev).astype(float) * days).sum() / days.sum())
    if real < 1:
        fallback_warnings.append(f"{tr['ticker']}: no real borrow-fee data for {1 - real:.0%} of the short's days; "
                                 "the tickers.csv estimate was used for those")
    return avg, real


def build(use_cache: bool = True) -> dict:
    inp = load_inputs()
    trades, tickers_meta = inp.trades, inp.tickers
    warnings = list(inp.warnings)

    names = sorted(trades["ticker"].unique())
    raw_mkt = load_market(names, trades["date"].min(), use_cache)
    warnings += _price_sanity(trades, raw_mkt)
    mkt, prep_warn, interpolated = engine.prepare_market(raw_mkt, trades, _load_manual_prices())
    warnings += prep_warn

    shorted = trades.loc[trades["direction"] == "SHORT", "ticker"].unique()
    fee_archive, fee_warn = borrow.refresh(shorted)
    warnings += fee_warn
    borrow_fees, fee_is_real = {}, {}
    for t in shorted:
        f = tickers_meta.at[t, "borrow_fee"] if t in tickers_meta.index else float("nan")
        fallback = config.DEFAULT_BORROW_FEE if pd.isna(f) else float(f)
        borrow_fees[t], fee_is_real[t] = borrow.daily_rates(fee_archive, t, mkt.dates, fallback)
    sim = engine.simulate(trades, mkt, borrow_fees=borrow_fees)
    warnings += sim.warnings
    asof = mkt.dates[-1]
    bench = mkt.adj[config.BENCHMARK]

    def meta(t, col, default=""):
        return tickers_meta.at[t, col] if t in tickers_meta.index and pd.notna(tickers_meta.at[t, col]) \
            and tickers_meta.at[t, col] != "" else default

    positions, avoids = engine.lifecycles(trades)
    trade_rows = [engine.trade_metrics(p, mkt, raw_mkt.adj, sim, meta(p["ticker"], "beta_override", None), asof)
                  for p in positions]
    for tr in trade_rows:
        tr["sector"] = meta(tr["ticker"], "sector", "Other")
        tr["name"] = meta(tr["ticker"], "name")
        tr["interpolated"] = tr["ticker"] in interpolated
        tr["borrow_fee"] = tr["borrow_fee_real_share"] = None
        if tr["direction"] == "SHORT":
            tr["borrow_fee"], tr["borrow_fee_real_share"] = _avg_borrow_fee(
                sim, tr, borrow_fees[tr["ticker"]], fee_is_real[tr["ticker"]], fallback_warnings=warnings)
        if tr["beta_source"].startswith("assumed"):
            warnings.append(f"{tr['ticker']}: beta {tr['beta_source']}; set beta_override in tickers.csv")

    # ---- current book
    w_now = sim.weights.iloc[-1]
    w_now = w_now[w_now.abs() > 1e-9]
    cur_beta = {t: engine.resolve_beta(raw_mkt.adj, t, asof, meta(t, "beta_override", None)) for t in w_now.index}
    exante_beta = float(sum(w_now[t] * cur_beta[t][0] for t in w_now.index))
    for tr in trade_rows:
        if tr["status"] == "OPEN":
            tr["beta_now"], tr["beta_now_source"] = cur_beta.get(tr["ticker"], (None, ""))
            tr["position_beta"] = engine.position_beta(tr["beta_now"], tr["direction"])
            tr["beta_contribution"] = tr["weight_now"] * (tr["beta_now"] or 0)
            tr["value_now"] = tr["weight_now"] * float(sim.nav.iloc[-1])

    sectors = {}
    for t, w in w_now.items():
        s = sectors.setdefault(meta(t, "sector", "Other"), dict(long=0.0, short=0.0, beta=0.0))
        s["long" if w > 0 else "short"] += float(w)
        s["beta"] += float(w) * cur_beta[t][0]  # signed beta contribution to the portfolio
    sector_rows = sorted(({"sector": k, **v, "net": v["long"] + v["short"], "gross": v["long"] - v["short"]}
                          for k, v in sectors.items()), key=lambda r: -r["gross"])

    long_exp, short_exp = float(w_now[w_now > 0].sum()), float(w_now[w_now < 0].sum())

    # ---- risk rules (flag breaches; never trade automatically)
    effective = pd.Timestamp(config.RISK_RULES_EFFECTIVE)
    max_w = float(w_now.abs().max()) if len(w_now) else 0.0
    max_w_ticker = str(w_now.abs().idxmax()) if len(w_now) else None
    drift_breaches = [dict(ticker=t, weight=float(abs(w))) for t, w in w_now.items()
                      if abs(w) * 100 > config.MAX_POSITION_WEIGHT]
    for b_ in drift_breaches:
        warnings.append(f"RISK RULE: {b_['ticker']} has drifted to {b_['weight']:.1%} of the portfolio, above the "
                        f"{config.MAX_POSITION_WEIGHT:g}% max. Trim it (trims are discretionary, so nothing was changed).")
    stop = -config.SHORT_STOP_LOSS
    short_rows = []
    for p in positions:
        if p["direction"] != "SHORT":
            continue
        rr = engine.running_return(p, mkt, sim)
        if rr.empty:
            continue
        worst_d = rr.idxmin()
        after = rr[rr.index >= effective]
        breach = after[after <= stop]
        row = dict(ticker=p["ticker"], open=p["close_date"] is None, worst=float(rr.min()), worst_date=worst_d,
                   current=float(rr.iloc[-1]) if p["close_date"] is None else None,
                   breach_date=breach.index[0] if len(breach) else None,
                   pre_rule_breach=bool((rr[rr.index < effective] <= stop).any()))
        short_rows.append(row)
        if row["breach_date"] is not None:
            warnings.append(f"RISK RULE: {p['ticker']} short hit the {config.SHORT_STOP_LOSS:.0%} stop-loss on "
                            f"{row['breach_date']:%Y-%m-%d} ({float(breach.iloc[0]):.0%}). Record the cover as a CLOSE.")
    risk = dict(
        max_position_weight=config.MAX_POSITION_WEIGHT / 100, short_stop_loss=config.SHORT_STOP_LOSS,
        effective=effective, largest_position=max_w, largest_position_ticker=max_w_ticker,
        drift_breaches=drift_breaches, shorts=short_rows,
        open_short_worst=min((r["current"] for r in short_rows if r["open"]), default=None),
    )

    # ---- statistics
    stats = analytics.portfolio_stats(sim.nav, bench, mkt.rf_daily)
    stats.update(analytics.hit_rates(trade_rows))
    stats.update(exante_beta=exante_beta, long_exposure=long_exp, short_exposure=short_exp,
                 gross_exposure=long_exp - short_exp, net_exposure=long_exp + short_exp,
                 cash_weight=float(sim.cash.iloc[-1] / sim.nav.iloc[-1]),
                 cash_value=float(sim.cash.iloc[-1]), nav=float(sim.nav.iloc[-1]),
                 start_nav=float(sim.nav.iloc[0]),
                 positions_open=int(len(w_now)))
    contrib_total = sim.contrib.sum()
    stats["contribution_long"] = float(sum(t["contribution"] for t in trade_rows if t["direction"] == "LONG"))
    stats["contribution_short"] = float(sum(t["contribution"] for t in trade_rows if t["direction"] == "SHORT"))
    stats["contribution_cash"] = float(sim.interest_contrib.sum())
    # Borrow fees are already inside each short's contribution; shown separately for transparency.
    stats["contribution_borrow"] = -float((sim.borrow.sum(axis=1) / sim.nav.shift(1)).fillna(0.0).sum())

    # ---- time series
    b = bench.reindex(sim.nav.index)
    weights = sim.weights
    _, dd = analytics.max_drawdown(sim.nav)
    _, bdd = analytics.max_drawdown(b)
    rb = analytics.rolling_beta(sim.nav, b)
    series = dict(
        dates=list(sim.nav.index),
        portfolio=list(sim.nav / sim.nav.iloc[0] * config.START_NAV),
        benchmark=list(b / b.iloc[0] * config.START_NAV),
        cash=list(sim.cash / sim.nav),
        drawdown=list(dd), benchmark_drawdown=list(bdd),
        long=list(weights.clip(lower=0).sum(axis=1)), short=list(weights.clip(upper=0).sum(axis=1)),
        rolling_beta_dates=list(rb.index), rolling_beta=list(rb),
    )
    # Attribution over time: cumulative contribution by side (long/short/cash) and by sector.
    side = pd.DataFrame("", index=sim.contrib.index, columns=sim.contrib.columns)
    for p in positions:
        lo = mkt.trading_day_on_or_after(p["open_date"])
        hi = mkt.trading_day_on_or_after(p["close_date"]) if p["close_date"] is not None else None
        side.loc[lo:hi, p["ticker"]] = p["direction"].title()
    sector = side.copy()
    for t in sector.columns:
        sector[t] = sector[t].where(sector[t] == "", meta(t, "sector", "Other"))
    cash_extra = {"Cash": sim.interest_contrib}
    by_side = analytics.cumulative_attribution(sim.contrib, side, max_groups=2, extra=cash_extra)
    by_sector = analytics.cumulative_attribution(sim.contrib, sector, max_groups=2, extra=cash_extra)
    attribution = dict(dates=list(sim.contrib.index),
                       side={k: list(v) for k, v in by_side.items()},
                       sector={k: list(v) for k, v in by_sector.items()})

    monthly = analytics.monthly_returns(sim.nav, b)
    monthly_rows = [dict(month=d.strftime("%Y-%m"), portfolio=r.portfolio, benchmark=r.benchmark)
                    for d, r in monthly.iterrows()]

    # ---- avoid calls
    avoid_rows = []
    for a in avoids:
        t = a["ticker"]
        d = raw_mkt.trading_day_on_or_after(a["date"])
        now = float(raw_mkt.close[t].iloc[-1])
        call_px = a["price"] if pd.notna(a["price"]) else raw_mkt.raw_close(t, d)
        call_adj = call_px / _split_factor(raw_mkt, t, d)
        avoid_rows.append(dict(ticker=t, name=meta(t, "name"), sector=meta(t, "sector", "Other"),
                               date=a["date"], price=call_px, current_price=now,
                               change=now / call_adj - 1,
                               spy_change=float(raw_mkt.adj[config.BENCHMARK].iloc[-1] / raw_mkt.adj[config.BENCHMARK].at[d] - 1),
                               note=a["note"]))

    # ---- per-ticker detail (chart + timeline)
    found, link_warn = links.discover(sorted(set(trades["ticker"])))
    warnings += link_warn
    details = {}
    for t in sorted(set(trades["ticker"])):
        ev = trades[trades["ticker"] == t]
        start = mkt.dates.searchsorted(ev["date"].min())
        end_i = mkt.dates.searchsorted(ev["date"].max()) if ev.iloc[-1]["action"] in ("CLOSE", "NOTE") else len(mkt.dates) - 1
        lo, hi = max(0, start - 30), min(len(mkt.dates) - 1, end_i + 30)
        px = mkt.close[t].iloc[lo:hi + 1].dropna()
        events = []
        for r in ev.itertuples():
            d = mkt.trading_day_on_or_after(r.date)
            chart_px = (r.price / _split_factor(mkt, t, d)) if (pd.notna(r.price) and d is not None) else (
                float(mkt.close.at[d, t]) if d is not None and pd.notna(mkt.close.at[d, t]) else None)
            events.append(dict(date=r.date, action=r.action, direction=r.direction, price=r.price,
                               chart_price=chart_px, weight=r.weight, note=r.note))
        thesis_md = config.THESES_DIR / f"{t}.md"
        details[t] = dict(
            name=meta(t, "name"), sector=meta(t, "sector", "Other"),
            model_url=meta(t, "model_url") or found[t].get("model_url", ""),
            thesis_url=meta(t, "thesis_url") or found[t].get("thesis_url", ""),
            thesis_md=thesis_md.read_text(encoding="utf-8") if thesis_md.exists() else "",
            dates=list(px.index), prices=list(px.values), events=events,
            interpolated=[[a, b] for a, b in interpolated.get(t, [])],
        )

    # ---- catalysts
    # Only names in today's book; a catalyst drops off a week after its window ends, or when the position closes.
    cats = inp.catalysts
    held = set(w_now.index)
    cat_rows = []
    for r in cats.itertuples():
        if r.ticker not in held:
            warnings.append(f"catalysts.csv: {r.ticker} '{r.event}' is not in the current book, so it is hidden.")
            continue
        if r.end < asof - pd.Timedelta(days=7):
            continue
        cat_rows.append(dict(start=r.start, end=r.end, when=r.when, exact=bool(r.start == r.end),
                             days=int((r.start - asof).days), days_end=int((r.end - asof).days), ticker=r.ticker, name=meta(r.ticker, "name"),
                             type=r.type.title() if r.type != "FDA" else "FDA", event=r.event, note=r.note,
                             weight=float(w_now[r.ticker])))

    def strip(tr):
        return {k: v for k, v in tr.items() if k != "events"}

    out = dict(
        generated_at=dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        as_of=asof, market_data_as_of=raw_mkt.dates[-1],
        inception=sim.nav.index[0],
        profile=inp.profile,
        settings=dict(benchmark=config.BENCHMARK, rf_source=mkt.rf_source,
                      start_nav=config.START_NAV, beta_weeks=config.BETA_WEEKS,
                      min_days_to_annualize=config.MIN_DAYS_TO_ANNUALIZE, rolling_beta_days=config.ROLLING_BETA_DAYS),
        stats=stats,
        series=series, monthly=monthly_rows, attribution=attribution,
        open_positions=sorted([strip(t) for t in trade_rows if t["status"] == "OPEN"], key=lambda r: -abs(r["weight_now"])),
        closed_trades=sorted([strip(t) for t in trade_rows if t["status"] == "CLOSED"], key=lambda r: r["close_date"], reverse=True),
        avoids=avoid_rows, sectors=sector_rows, risk=risk, catalysts=cat_rows, details=details,
        warnings=warnings,
    )
    return _clean(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--out", default=str(config.SITE_DIR / "data.json"))
    args = ap.parse_args()
    try:
        data = build(use_cache=not args.no_cache)
    except ValidationError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"), allow_nan=False)
    s = data["stats"]
    print(f"Wrote {args.out}  (as of {data['as_of']})")
    print(f"  Value ${s['nav']:,.2f} from ${s['start_nav']:,.0f} | cash {s['cash_weight']:.1%} (${s['cash_value']:,.2f})")
    print(f"  Return {s['total_return']:+.1%} vs {config.BENCHMARK} {s['bench_total_return']:+.1%} | "
          f"alpha {s['alpha_annual']:+.1%}/yr (t={s['alpha_t']:.2f}) | beta {s['beta']:.2f} realized, "
          f"{s['exante_beta']:.2f} current | Sharpe {s['sharpe']:.2f} | maxDD {s['max_drawdown']:.1%}")
    for w in data["warnings"]:
        print(f"  WARNING: {w}")


if __name__ == "__main__":
    main()
