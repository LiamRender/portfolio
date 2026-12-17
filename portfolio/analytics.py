"""Portfolio-level statistics from the simulated NAV series."""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import config

TD = 252  # trading days per year


def regression(y: pd.Series, x: pd.Series) -> dict:
    """OLS y = a + b x, with the alpha t-stat."""
    df = pd.concat([y, x], axis=1).dropna()
    y, x = df.iloc[:, 0].values, df.iloc[:, 1].values
    n = len(y)
    if n < 3 or np.var(x) == 0:
        return dict(alpha=np.nan, beta=np.nan, r2=np.nan, alpha_t=np.nan, n=n)
    b = np.cov(y, x, ddof=1)[0, 1] / np.var(x, ddof=1)
    a = y.mean() - b * x.mean()
    resid = y - a - b * x
    s2 = (resid ** 2).sum() / (n - 2)
    se_a = np.sqrt(s2 * (1 / n + x.mean() ** 2 / ((x - x.mean()) ** 2).sum()))
    r2 = 1 - (resid ** 2).sum() / ((y - y.mean()) ** 2).sum()
    return dict(alpha=a, beta=b, r2=r2, alpha_t=a / se_a if se_a else np.nan, n=n)


def max_drawdown(nav: pd.Series) -> tuple[float, pd.Series]:
    dd = nav / nav.cummax() - 1
    return float(dd.min()), dd


def portfolio_stats(nav: pd.Series, bench: pd.Series, rf: pd.Series) -> dict:
    bench = bench.reindex(nav.index).ffill()
    rf = rf.reindex(nav.index).fillna(0.0)
    rp = nav.pct_change().iloc[1:]
    rb = bench.pct_change().iloc[1:]
    rfd = rf.iloc[1:]
    n = len(rp)
    years = n / TD

    tot = nav.iloc[-1] / nav.iloc[0] - 1
    btot = bench.iloc[-1] / bench.iloc[0] - 1
    cagr = (1 + tot) ** (1 / years) - 1 if years > 0 else np.nan
    bcagr = (1 + btot) ** (1 / years) - 1 if years > 0 else np.nan

    ex_p, ex_b = rp - rfd, rb - rfd
    vol = rp.std() * np.sqrt(TD)
    bvol = rb.std() * np.sqrt(TD)
    downside = np.sqrt((np.minimum(ex_p, 0) ** 2).mean()) * np.sqrt(TD)
    reg = regression(ex_p, ex_b)
    active = rp - rb
    te = active.std() * np.sqrt(TD)
    mdd, _ = max_drawdown(nav)
    bmdd, _ = max_drawdown(bench)

    up, down = rb > 0, rb < 0
    return dict(
        days=n, years=years,
        total_return=tot, bench_total_return=btot, excess_return=tot - btot,
        cagr=cagr, bench_cagr=bcagr,
        volatility=vol, bench_volatility=bvol,
        sharpe=ex_p.mean() * TD / vol if vol else np.nan,
        bench_sharpe=ex_b.mean() * TD / bvol if bvol else np.nan,
        sortino=ex_p.mean() * TD / downside if downside else np.nan,
        max_drawdown=mdd, bench_max_drawdown=bmdd,
        beta=reg["beta"], alpha_annual=reg["alpha"] * TD, alpha_t=reg["alpha_t"], r2=reg["r2"],
        correlation=float(np.corrcoef(rp, rb)[0, 1]) if n > 2 else np.nan,
        tracking_error=te, information_ratio=active.mean() * TD / te if te else np.nan,
        up_capture=rp[up].mean() / rb[up].mean() if up.any() else np.nan,
        down_capture=rp[down].mean() / rb[down].mean() if down.any() else np.nan,
        rf_annual_avg=float(rfd.mean() * TD),
    )


def rolling_beta(nav: pd.Series, bench: pd.Series, window: int = config.ROLLING_BETA_DAYS) -> pd.Series:
    rp = nav.pct_change()
    rb = bench.reindex(nav.index).ffill().pct_change()
    return (rp.rolling(window).cov(rb) / rb.rolling(window).var()).dropna()


def monthly_returns(nav: pd.Series, bench: pd.Series) -> pd.DataFrame:
    bench = bench.reindex(nav.index).ffill()
    m = pd.DataFrame({"portfolio": nav, "benchmark": bench}).resample("ME").last()
    first = pd.DataFrame({"portfolio": [nav.iloc[0]], "benchmark": [bench.iloc[0]]},
                         index=[nav.index[0] - pd.Timedelta(days=1)])
    return pd.concat([first, m]).pct_change().iloc[1:]


def cumulative_attribution(contrib: pd.DataFrame, labels: pd.DataFrame, max_groups: int = 2,
                           extra: dict[str, pd.Series] | None = None) -> dict[str, pd.Series]:
    """Cumulative contribution (sum of daily P&L / prior NAV) per group over time.

    contrib: daily contribution per ticker. labels: same shape, the group each ticker belonged to
    that day ("" = not held; its contribution, e.g. exit-day slippage, goes to the ticker's last group).
    The `max_groups` largest groups by |total| are kept; the rest fold into "Other". `extra` series
    (e.g. cash interest) are added as their own groups. Groups always add up to the total.
    """
    labels = labels.reindex_like(contrib).replace("", np.nan).ffill().bfill().fillna("Other")
    groups = {}
    for g in pd.unique(labels.values.ravel()):
        groups[g] = contrib.where(labels == g, 0.0).sum(axis=1)
    order = sorted(groups, key=lambda g: -abs(groups[g].sum()))
    keep = [g for g in order if g != "Other"][:max_groups]
    out = {g: groups[g] for g in keep}
    rest = [g for g in groups if g not in keep]
    if rest:
        out["Other"] = sum(groups[g] for g in rest)
    for k, v in (extra or {}).items():
        out[k] = v.reindex(contrib.index).fillna(0.0)
    return {k: v.cumsum() for k, v in out.items()}


def hit_rates(trades: list[dict]) -> dict:
    closed = [t for t in trades if t["status"] == "CLOSED"]
    rets = np.array([t["ret"] for t in closed]) if closed else np.array([])
    wins, losses = rets[rets > 0], rets[rets <= 0]
    alphas = np.array([t["alpha"] for t in closed]) if closed else np.array([])
    return dict(
        closed_count=len(closed), open_count=sum(t["status"] == "OPEN" for t in trades),
        win_rate=len(wins) / len(rets) if len(rets) else np.nan,
        alpha_win_rate=float((alphas > 0).mean()) if len(alphas) else np.nan,
        avg_win=wins.mean() if len(wins) else np.nan,
        avg_loss=losses.mean() if len(losses) else np.nan,
        win_loss_ratio=abs(wins.mean() / losses.mean()) if len(wins) and len(losses) and losses.mean() else np.nan,
        long_win_rate=_rate([t for t in closed if t["direction"] == "LONG"]),
        short_win_rate=_rate([t for t in closed if t["direction"] == "SHORT"]),
        median_days_held=float(np.median([t["days"] for t in closed])) if closed else np.nan,
    )


def _rate(ts):
    return sum(t["win"] for t in ts) / len(ts) if ts else np.nan


def _nanmean(xs) -> float:
    a = np.array([np.nan if x is None else x for x in xs], dtype=float)
    return float(np.nanmean(a)) if np.isfinite(a).any() else np.nan


def _sleeve_excess(contrib: pd.DataFrame, weights: pd.DataFrame, cols: list[str], rf: pd.Series) -> pd.Series:
    """Sleeve P&L / prior NAV less its prior net weight x rf (see sleeve_regression)."""
    net = weights.shift(1).fillna(0.0)[cols].sum(axis=1)
    return (contrib[cols].sum(axis=1) - net * rf).iloc[1:]


def benchmark_adjusted_alpha(contrib: pd.DataFrame, weights: pd.DataFrame, group_of: dict[str, str], rf: pd.Series,
                             bench_of_group: dict[str, pd.Series]) -> dict:
    """Whole-book alpha with each sleeve measured against its own benchmark (e.g. biotech vs XBI, the rest vs
    SPY): the sum of the sleeves' Jensen's alphas. Each sleeve is its own OLS (excess return on its index's
    excess return). Sleeve returns are in portfolio terms, so their alphas are already scaled by sleeve size and
    add up. The t-stat is exact for the sum of the intercepts: each intercept is a linear combination of its
    residuals, and the variance of the sum uses the sleeves' residual covariance (they move together)."""
    rf = rf.reindex(contrib.index).fillna(0.0)
    data = {}
    for g, px in bench_of_group.items():
        cols = [t for t in contrib.columns if group_of.get(t) == g]
        y = _sleeve_excess(contrib, weights, cols, rf)
        x = (px.reindex(contrib.index).ffill().pct_change() - rf).iloc[1:]
        data[g] = pd.concat([y, x], axis=1)
    idx = None
    for df in data.values():
        ok = df.dropna().index
        idx = ok if idx is None else idx.intersection(ok)
    n = len(idx)
    if n < 4:
        return dict(alpha_annual=np.nan, alpha_t=np.nan, n=n)
    alpha, rows, resid = 0.0, [], []
    for df in data.values():
        y, x = df.loc[idx].iloc[:, 0].values, df.loc[idx].iloc[:, 1].values
        X = np.column_stack([np.ones(n), x])
        A = np.linalg.solve(X.T @ X, X.T)        # coefficients = A @ y
        coef = A @ y
        alpha += coef[0]
        rows.append(A[0])                        # intercept weights on each day's observation
        resid.append(y - X @ coef)
    S = np.atleast_2d(np.cov(np.vstack(resid), ddof=2))
    var = sum(S[i, j] * rows[i] @ rows[j] for i in range(len(rows)) for j in range(len(rows)))
    return dict(alpha_annual=float(alpha * TD), alpha_t=float(alpha / np.sqrt(var)) if var > 0 else np.nan, n=n)


def sleeve_regression(contrib: pd.DataFrame, weights: pd.DataFrame, group_of: dict[str, str], rf: pd.Series,
                      markets: dict[str, pd.Series]) -> list[dict]:
    """Jensen's alpha and beta of each sleeve (group of tickers) against each market index.

    A sleeve's daily excess return, in portfolio terms, is its P&L / prior NAV minus its prior net weight
    times rf (the financing a net-long sleeve uses, or the interest a net-short sleeve's proceeds earn, which
    the book books as cash interest). Regressing that on the index's excess return measures alpha after
    removing whatever exposure to the index the sleeve actually had, so a short-heavy, near beta-neutral
    sleeve is not judged against the index's own return. With the same x, sleeve alphas and betas add up to
    the whole book's."""
    rf = rf.reindex(contrib.index).fillna(0.0)
    out = []
    for g in sorted(set(group_of.values())):
        cols = [t for t in contrib.columns if group_of.get(t) == g]
        y = _sleeve_excess(contrib, weights, cols, rf)
        # Averaged over the whole record (like the book's), so sleeve exposures add up to the book's.
        row = dict(group=g, avg_net=float(weights[cols].sum(axis=1).mean()),
                   avg_gross=float(weights[cols].abs().sum(axis=1).mean()))
        for name, px in markets.items():
            rm = px.reindex(contrib.index).ffill().pct_change()
            reg = regression(y, (rm - rf).iloc[1:])
            row[name] = dict(beta=reg["beta"], alpha_annual=reg["alpha"] * TD, alpha_t=reg["alpha_t"], r2=reg["r2"])
        out.append(row)
    return out


def group_summary(trades: list[dict], group_of) -> list[dict]:
    """Per group (e.g. biotech vs other) and status (OPEN / CLOSED): trade count, hit rate, equal-weighted
    average return and CAPM alpha, average return vs SPY and vs the sector index (same side), and the summed
    contribution to portfolio return. avg_sector_alpha is the CAPM alpha against the sector index (XBI, with the
    stock's beta to XBI), averaged over the trades that have one (biotech names). An "All" group is appended."""
    out = []
    for status in ("CLOSED", "OPEN"):
        ts = [t for t in trades if t["status"] == status]
        groups = {}
        for t in ts:
            groups.setdefault(group_of(t), []).append(t)
        keys = sorted(groups, key=lambda g: -len(groups[g])) + (["All"] if len(groups) > 1 else [])
        for g in keys:
            gt = ts if g == "All" else groups[g]
            rets = np.array([t["ret"] for t in gt], dtype=float)
            best = max(gt, key=lambda t: t["ret"])
            worst = min(gt, key=lambda t: t["ret"])
            out.append(dict(
                status=status, group=g, count=len(gt),
                longs=sum(t["direction"] == "LONG" for t in gt), shorts=sum(t["direction"] == "SHORT" for t in gt),
                pairs=sum(t["direction"] == "PAIR" for t in gt),
                win_rate=float((rets > 0).mean()),
                long_win_rate=_rate([t for t in gt if t["direction"] == "LONG"]),
                short_win_rate=_rate([t for t in gt if t["direction"] == "SHORT"]),
                avg_ret=float(rets.mean()), median_ret=float(np.median(rets)),
                avg_alpha=float(np.mean([t["alpha"] for t in gt])),
                avg_sector_alpha=_nanmean(t.get("sector_alpha") for t in gt),
                sector_alpha_count=sum(t.get("sector_alpha") is not None for t in gt),
                contribution=float(sum(t["contribution"] for t in gt)),
                best=dict(ticker=best["ticker"], direction=best["direction"], ret=best["ret"]),
                worst=dict(ticker=worst["ticker"], direction=worst["direction"], ret=worst["ret"]),
            ))
    return out
