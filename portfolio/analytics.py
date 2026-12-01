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
