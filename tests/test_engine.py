"""Unit tests for the return / alpha / beta math. Run: python -m pytest"""
import io as _io
import textwrap

import numpy as np
import pandas as pd
import pytest

from portfolio import analytics, engine
from portfolio.io import ValidationError, validate_trades, load_trades, load_catalysts, parse_window
from portfolio.market import Market

DATES = pd.bdate_range("2026-01-05", periods=6)


def make_market(prices: dict, rf_daily=0.0, closes=None, splits=None) -> Market:
    adj = pd.DataFrame(prices, index=DATES[: len(next(iter(prices.values())))])
    close = pd.DataFrame(closes, index=adj.index) if closes else adj.copy()
    sp = pd.DataFrame(splits or {}, index=adj.index).reindex(columns=adj.columns).fillna(0.0)
    return Market(adj=adj, close=close, splits=sp, rf_daily=pd.Series(rf_daily, index=adj.index), rf_source="test")


def trades_df(rows):
    df = pd.DataFrame(rows, columns=["date", "ticker", "action", "direction", "price", "weight", "note"])
    df["date"] = pd.to_datetime(df["date"])
    df["row"] = range(2, len(df) + 2)
    return df


# ------------------------------------------------------------------ flows_return

def test_single_long_flow():
    assert engine.flows_return([("BUY", 10, 100.0), ("SELL", 1.0, 110.0)], None) == pytest.approx(0.10)


def test_equal_sized_add_uses_share_weighted_cost():
    # $10 at 100 then +$10 at 50 -> 0.1 + 0.2 units for $20; exit at 100 -> +50%
    # (a simple average of entry prices, 75, would wrongly give +33%)
    r = engine.flows_return([("BUY", 10, 100.0), ("BUY", 10, 50.0), ("SELL", 1.0, 100.0)], None)
    assert r == pytest.approx(0.5)


def test_trim_realizes_part():
    r = engine.flows_return([("BUY", 10, 100.0), ("SELL", 0.5, 120.0)], mark=150.0)
    assert r == pytest.approx((0.05 * 120 + 0.05 * 150) / 10 - 1)


def test_trim_of_drifted_position_sells_from_drifted_weight():
    # 50% at 100; stock doubles (position is now 2/3 of NAV). TRIM to 50% sells 1/4 of the shares,
    # even though the recorded target weight did not change (50 -> 50).
    m = make_market({"XYZ": [100.0, 200.0, 200.0], "SPY": [100.0] * 3})
    tr = trades_df([[DATES[0], "XYZ", "OPEN", "LONG", 100.0, 50, ""],
                    [DATES[1], "XYZ", "TRIM", "", 200.0, 50, ""]])
    sim = engine.simulate(tr, m)
    before, after, _ = sim.fills[1]
    assert (before - after) / before == pytest.approx(0.25)
    assert sim.weights["XYZ"].iloc[-1] == pytest.approx(0.5)
    assert not sim.warnings
    pos = engine.lifecycles(tr)
    t = engine.trade_metrics(pos[0], m, m.adj, sim, 1.0, DATES[2])
    assert t["ret"] == pytest.approx(1.0)  # every unit is worth 200 vs cost 100


def test_add_that_actually_sells_is_flagged():
    m = make_market({"XYZ": [100.0, 300.0], "SPY": [100.0] * 2})
    tr = trades_df([[DATES[0], "XYZ", "OPEN", "LONG", 100.0, 20, ""],
                    [DATES[1], "XYZ", "ADD", "", 300.0, 25, ""]])  # drifted to ~43%, so 25% is a sale
    sim = engine.simulate(tr, m)
    assert any("Should this row be a TRIM" in w for w in sim.warnings)


def test_cash_is_tracked_in_dollars_and_negative_cash_is_flagged():
    m = make_market({"A": [100.0, 100.0], "B": [100.0, 100.0], "SPY": [100.0] * 2})
    tr = trades_df([[DATES[0], "A", "OPEN", "LONG", 100.0, 60, ""]])
    sim = engine.simulate(tr, m, start_nav=1000.0)
    assert sim.cash.iloc[-1] == pytest.approx(400.0)
    tr = trades_df([[DATES[0], "A", "OPEN", "LONG", 100.0, 60, ""],
                    [DATES[0], "B", "OPEN", "LONG", 100.0, 60, ""]])
    sim = engine.simulate(tr, m, start_nav=1000.0, long_cap=False)
    assert sim.cash.iloc[-1] == pytest.approx(-200.0)
    assert any("Cash went negative" in w for w in sim.warnings)


# ------------------------------------------------------------------ long cap

def test_long_cap_trims_every_long_by_the_same_fraction_to_98pct():
    # A at 70% drifts to 1050/1350 = 77.8% when it rises 50%; opening B at 30% takes longs to 107.8%.
    m = make_market({"A": [100.0, 150.0, 150.0], "B": [100.0, 100.0, 120.0], "SPY": [100.0] * 3})
    tr = trades_df([[DATES[0], "A", "OPEN", "LONG", 100.0, 70, ""],
                    [DATES[1], "B", "OPEN", "LONG", 100.0, 30, ""]])
    raw = engine.simulate(tr, m, long_cap=False)
    assert raw.weights.iloc[1][["A", "B"]].sum() > 1.0
    out, sim = engine.apply_long_cap(tr, m)
    w = sim.weights.iloc[1]
    assert w[["A", "B"]].sum() == pytest.approx(0.98)
    # same fraction off each long, so their ratio is unchanged
    assert w["A"] / w["B"] == pytest.approx(raw.weights.iloc[1]["A"] / raw.weights.iloc[1]["B"])
    auto = out[out["auto"]]
    assert list(auto["ticker"]) == ["A", "B"] and set(auto["action"]) == {"TRIM"}
    assert (auto["date"] == DATES[1]).all() and not out.loc[~out["auto"], "auto"].any()
    # NAV is unchanged by trimming at the close; the auto rows reproduce the capped book exactly
    assert sim.nav.iloc[1] == pytest.approx(raw.nav.iloc[1])
    assert engine.simulate(out, m, long_cap=False).nav.iloc[-1] == pytest.approx(sim.nav.iloc[-1])
    # the trim counts in A's trade return: it sold part of A at 150
    pos = engine.lifecycles(out)
    a = next(p for p in pos if p["ticker"] == "A")
    assert [e["action"] for e in a["events"]] == ["OPEN", "TRIM"]
    assert engine.trade_metrics(a, m, m.adj, sim, 1.0, DATES[2])["ret"] == pytest.approx(0.5)


def test_long_cap_leaves_pair_trade_legs_alone(monkeypatch):
    # P (a pair leg) 20% + A 50% + new B 40% = 110% long: only A and B are cut, equally, to bring longs to 98%.
    monkeypatch.setattr(engine.config, "LONG_CAP_EXEMPT", {"P"})
    m = make_market({"A": [100.0, 100.0], "B": [100.0, 100.0], "P": [100.0, 100.0], "SPY": [100.0] * 2})
    tr = trades_df([[DATES[0], "P", "OPEN", "LONG", 100.0, 20, ""],
                    [DATES[0], "A", "OPEN", "LONG", 100.0, 50, ""],
                    [DATES[1], "B", "OPEN", "LONG", 100.0, 40, ""]])
    out, sim = engine.apply_long_cap(tr, m)
    w = sim.weights.iloc[1]
    assert w["P"] == pytest.approx(0.20)
    assert w[["A", "B", "P"]].sum() == pytest.approx(0.98)
    assert w["A"] / w["B"] == pytest.approx(50 / 40)
    assert set(out.loc[out["auto"], "ticker"]) == {"A", "B"}
    assert (out.loc[out["auto"], "note"] == "Trimmed portfolio to allow additional positions.").all()


def test_long_cap_ignores_days_without_long_buys_and_short_proceeds():
    # 60% + 35% long = 95%, under the cap: nothing happens.
    m = make_market({"A": [100.0, 100.0], "B": [100.0, 100.0], "C": [100.0, 100.0], "SPY": [100.0] * 2})
    tr = trades_df([[DATES[0], "A", "OPEN", "LONG", 100.0, 60, ""],
                    [DATES[0], "B", "OPEN", "LONG", 100.0, 35, ""],
                    [DATES[0], "C", "OPEN", "SHORT", 100.0, 30, ""]])
    out, sim = engine.apply_long_cap(tr, m)
    assert not out["auto"].any() and not sim.auto_trims
    # longs drifting above 100% with no buying that day are left alone
    m = make_market({"A": [100.0, 300.0], "SPY": [100.0] * 2})
    tr = trades_df([[DATES[0], "A", "OPEN", "LONG", 100.0, 95, ""],
                    [DATES[1], "A", "HOLD", "", 300.0, None, ""]])
    out, sim = engine.apply_long_cap(tr, m)
    assert not sim.auto_trims and sim.weights["A"].iloc[-1] > 0.98


# ------------------------------------------------------------------ alpha signs

def _one_day_trade(direction, stock_ret, mkt_ret, rf, beta):
    m = make_market({"XYZ": [100.0, 100 * (1 + stock_ret)], "SPY": [100.0, 100 * (1 + mkt_ret)]}, rf_daily=rf)
    tr = trades_df([[DATES[0], "XYZ", "OPEN", direction, 100.0, 10, ""],
                    [DATES[1], "XYZ", "CLOSE", "", 100 * (1 + stock_ret), 0, ""]])
    sim = engine.simulate(tr, m)
    pos = engine.lifecycles(tr)
    return engine.trade_metrics(pos[0], m, m.adj, sim, beta, DATES[1])


def test_long_alpha_is_capm():
    t = _one_day_trade("LONG", 0.05, 0.02, 0.0001, 1.5)
    assert t["ret"] == pytest.approx(0.05)
    assert t["alpha"] == pytest.approx(0.05 - (0.0001 + 1.5 * (0.02 - 0.0001)))


def test_short_alpha_adds_back_market_move():
    # The old sheet subtracted beta*(rm - rf) for shorts too. Correct: short alpha = r_short + rf + beta*(rm - rf).
    t = _one_day_trade("SHORT", -0.5, 0.02, 0.0001, 1.5)
    assert t["ret"] == pytest.approx(0.5)
    assert t["alpha"] == pytest.approx(0.5 + 0.0001 + 1.5 * (0.02 - 0.0001))


def test_short_that_just_tracks_market_has_zero_alpha():
    t = _one_day_trade("SHORT", 0.03, 0.03, 0.0, 1.0)
    assert t["ret"] == pytest.approx(-0.03)
    assert t["alpha"] == pytest.approx(0.0, abs=1e-12)


# ------------------------------------------------------------------ simulation

def test_full_weight_long_tracks_stock_and_contributions_add_up():
    px = [100, 102, 99, 105, 110, 108]
    m = make_market({"XYZ": [float(p) for p in px], "SPY": [100.0] * 6}, rf_daily=0.0)
    tr = trades_df([[DATES[0], "XYZ", "OPEN", "LONG", 100.0, 100, ""]])
    sim = engine.simulate(tr, m, start_nav=100.0)
    assert sim.nav.iloc[-1] == pytest.approx(108.0)
    daily = sim.nav.pct_change().iloc[1:]
    assert np.allclose(daily.values, (sim.contrib.sum(axis=1) + sim.interest_contrib).iloc[1:].values)


def test_short_proceeds_earn_rf_and_execution_slippage_counts():
    m = make_market({"XYZ": [100.0, 100.0], "SPY": [100.0, 100.0]}, rf_daily=0.001)
    # Sold short at 101 while it closed at 100: +1% of the 100% short on day one.
    tr = trades_df([[DATES[0], "XYZ", "OPEN", "SHORT", 101.0, 100, ""]])
    sim = engine.simulate(tr, m, start_nav=100.0)
    nav0 = 100 + 100 * (101 - 100) / 101
    assert sim.nav.iloc[0] == pytest.approx(nav0)
    cash0 = 100 + 100.0  # equity + proceeds (100% of NAV_pre = 100)
    assert sim.nav.iloc[1] == pytest.approx(nav0 + cash0 * 0.001)


def test_split_adjusted_execution_price():
    # 2:1 split after day 0: split-adjusted close on day 0 is 50, actually printed 100.
    m = make_market({"XYZ": [50.0, 55.0], "SPY": [1.0, 1.0]}, splits={"XYZ": [0.0, 2.0]})
    assert m.raw_close("XYZ", DATES[0]) == pytest.approx(100.0)
    assert m.to_adjusted("XYZ", DATES[0], 100.0) == pytest.approx(50.0)


# ------------------------------------------------------------------ analytics

def test_regression_recovers_beta_and_alpha():
    rng = np.random.default_rng(0)
    x = pd.Series(rng.normal(0, 0.01, 2000))
    y = 0.0004 + 1.5 * x + pd.Series(rng.normal(0, 0.001, 2000))
    r = analytics.regression(y, x)
    assert r["beta"] == pytest.approx(1.5, abs=0.02)
    assert r["alpha"] == pytest.approx(0.0004, abs=0.0001)


def test_running_return_tracks_short_loss_for_stop_rule():
    # Short at 100; stock goes to 150 then 230: the short is down 50%, then 130% (past a 120% stop).
    m = make_market({"XYZ": [100.0, 150.0, 230.0], "SPY": [100.0] * 3})
    tr = trades_df([[DATES[0], "XYZ", "OPEN", "SHORT", 100.0, 10, ""]])
    sim = engine.simulate(tr, m)
    pos = engine.lifecycles(tr)
    rr = engine.running_return(pos[0], m, sim)
    assert list(rr.round(6)) == [0.0, -0.5, -1.3]
    t = engine.trade_metrics(pos[0], m, m.adj, sim, 1.0, DATES[2])
    assert t["ret"] == pytest.approx(rr.iloc[-1])


def test_cumulative_attribution_adds_up_and_folds_small_groups():
    idx = pd.bdate_range("2026-01-05", periods=3)
    contrib = pd.DataFrame({"A": [0.01, 0.02, 0.0], "B": [0.0, -0.01, 0.005], "C": [0.001, 0.0, 0.0],
                            "D": [0.0, 0.0, 0.0001]}, index=idx)
    labels = pd.DataFrame({"A": ["Bio"] * 3, "B": ["Energy"] * 3, "C": ["Tech", "Tech", ""],
                           "D": ["", "", "Fin"]}, index=idx)
    interest = pd.Series([0.0, 0.0001, 0.0001], index=idx)
    out = analytics.cumulative_attribution(contrib, labels, max_groups=2, extra={"Cash": interest})
    assert list(out) == ["Bio", "Energy", "Other", "Cash"]
    assert out["Other"].iloc[-1] == pytest.approx(0.0011)
    total = sum(v.iloc[-1] for v in out.values())
    assert total == pytest.approx(contrib.values.sum() + interest.sum())


def test_estimate_beta_weekly():
    idx = pd.bdate_range("2024-01-01", periods=600)
    rng = np.random.default_rng(1)
    rm = rng.normal(0.0005, 0.01, 600)
    spy = 100 * np.cumprod(1 + rm)
    stock = 100 * np.cumprod(1 + 2.0 * rm)
    adj = pd.DataFrame({"SPY": spy, "XYZ": stock}, index=idx)
    b, how = engine.estimate_beta(adj, "XYZ", idx[-1])
    assert "weekly" in how and b == pytest.approx(2.0, abs=0.15)


# ------------------------------------------------------------------ validation

def _csv(text):
    return _io.StringIO(textwrap.dedent(text).strip() + "\n")


@pytest.mark.parametrize("body, msg", [
    ("2026-01-05,XYZ,ADD,,10,10,", "no open XYZ position"),
    ("2026-01-05,XYZ,OPEN,,10,5,", "needs direction"),
    ("2026-01-05,XYZ,OPEN,LONG,10,-5,", "positive"),
    ("2026-01-05,XYZ,OPEN,LONG,10,5,\n2026-01-06,XYZ,OPEN,LONG,10,5,", "already open"),
    ("2026-01-05,XYZ,OPEN,LONG,10,,", "needs the target weight"),
    ("2026-01-05,XYZ,OPEN,LONG,10,5,\n2026-01-06,XYZ,TRIM,,10,0,", "use CLOSE"),
    ("2026-01-05,XYZ,OPEN,LONG,10,31,", "above the 30% max"),
    ("2026-01-05,XYZ,BUY,LONG,10,5,", "action must be"),
])
def test_validation_rejects(body, msg):
    src = _csv("date,ticker,action,direction,price,weight,note\n" + body)
    with pytest.raises(ValidationError, match=msg):
        load_trades(src)


@pytest.mark.parametrize("raw, start, end, label", [
    ("2026-12-30", "2026-12-30", "2026-12-30", "Dec 30, 2026"),
    ("2027-02", "2027-02-01", "2027-02-28", "Feb 2027"),
    ("2027-q1", "2027-01-01", "2027-03-31", "Q1 2027"),
    ("2027-H2", "2027-07-01", "2027-12-31", "2H 2027"),
    ("2027", "2027-01-01", "2027-12-31", "2027"),
])
def test_catalyst_windows(raw, start, end, label):
    s, e, lab = parse_window(raw)
    assert (s, e, lab) == (pd.Timestamp(start), pd.Timestamp(end), label)


def test_catalyst_bad_date_fails_loudly(tmp_path):
    p = tmp_path / "c.csv"
    p.write_text("date,ticker,type,event,note\nsoon,XYZ,FDA,PDUFA,\n")
    with pytest.raises(ValidationError, match="must look like"):
        load_catalysts(p)


def test_validation_accepts_excel_style_dates_and_percent_signs():
    src = _csv("""
        date,ticker,action,direction,price,weight,note
        1/5/2026,XYZ,OPEN,long,$10.00,5%,
        1/9/2026,XYZ,CLOSE,,12,,done
    """)
    df, warnings = load_trades(src)
    assert list(df["action"]) == ["OPEN", "CLOSE"] and df["weight"].iloc[0] == 5 and not warnings


def test_position_beta_sign_follows_side():
    assert engine.position_beta(1.33, "SHORT") == -1.33
    assert engine.position_beta(-0.5, "SHORT") == 0.5   # short a negative-beta stock adds market exposure
    assert engine.position_beta(1.2, "LONG") == 1.2
    assert engine.position_beta(None, "SHORT") is None


def test_short_borrow_fee_accrues_daily_and_lowers_return_and_alpha():
    # 100% short, flat stock, no rf: the only P&L is the borrow fee on the short value (actual/360).
    m = make_market({"XYZ": [100.0] * 3, "SPY": [100.0] * 3})
    tr = trades_df([[DATES[0], "XYZ", "OPEN", "SHORT", 100.0, 100, ""]])
    fee = 0.36
    sim = engine.simulate(tr, m, start_nav=100.0, borrow_fees={"XYZ": fee})
    days = (DATES[2] - DATES[0]).days
    expected_fee = 100.0 * fee * days / 360
    assert sim.borrow["XYZ"].sum() == pytest.approx(expected_fee)
    assert sim.nav.iloc[-1] == pytest.approx(100.0 - expected_fee)
    # Fees run through the ticker's contribution, so contributions still reconcile with NAV.
    assert np.allclose(sim.nav.pct_change().iloc[1:].values,
                       (sim.contrib.sum(axis=1) + sim.interest_contrib).iloc[1:].values)
    pos = engine.lifecycles(tr)
    t = engine.trade_metrics(pos[0], m, m.adj, sim, 1.0, DATES[2])
    assert t["borrow_cost"] == pytest.approx(expected_fee / 100.0)
    assert t["ret"] == pytest.approx(-expected_fee / 100.0)
    assert t["alpha"] == pytest.approx(-expected_fee / 100.0)
    rr = engine.running_return(pos[0], m, sim)
    assert rr.iloc[-1] == pytest.approx(t["ret"])


def test_longs_pay_no_borrow_fee():
    m = make_market({"XYZ": [100.0] * 3, "SPY": [100.0] * 3})
    tr = trades_df([[DATES[0], "XYZ", "OPEN", "LONG", 100.0, 100, ""]])
    sim = engine.simulate(tr, m, start_nav=100.0, borrow_fees={"XYZ": 0.5})
    assert sim.borrow["XYZ"].sum() == 0.0
    assert sim.nav.iloc[-1] == pytest.approx(100.0)


def test_short_borrow_fee_uses_each_days_rate():
    # A daily rate series: each night is charged the rate of the day it starts (the prior trading day).
    m = make_market({"XYZ": [100.0] * 4, "SPY": [100.0] * 4})
    tr = trades_df([[DATES[0], "XYZ", "OPEN", "SHORT", 100.0, 100, ""]])
    rates = pd.Series([0.36, 0.72, 3.60, 9.99], index=DATES[:4])
    sim = engine.simulate(tr, m, start_nav=100.0, borrow_fees={"XYZ": rates})
    for i in (1, 2, 3):
        days = (DATES[i] - DATES[i - 1]).days
        assert sim.borrow["XYZ"].iloc[i] == pytest.approx(100.0 * rates.iloc[i - 1] * days / 360)


def test_borrow_daily_rates_real_data_then_fallback(tmp_path):
    from portfolio import borrow
    archive = pd.DataFrame({"date": pd.to_datetime(["2026-01-06", "2026-01-08"]), "ticker": ["XYZ", "XYZ"],
                            "fee": [12.0, 3.0]})
    rates, real = borrow.daily_rates(archive, "XYZ", DATES[:5], fallback_pct=20.0)
    # Before the first real rate -> estimate; then the latest real rate on or before each day.
    assert list(rates.round(4)) == [0.20, 0.12, 0.12, 0.03, 0.03]
    assert list(real) == [False, True, True, True, True]
    # Merging keeps archived history and lets a fresh fetch win on overlapping dates.
    new = pd.DataFrame({"date": pd.to_datetime(["2026-01-08", "2026-01-09"]), "ticker": ["XYZ", "XYZ"],
                        "fee": [4.0, 5.0]})
    merged = borrow.merge(archive, new)
    assert list(merged["fee"]) == [12.0, 4.0, 5.0]
    # refresh without fetching reads the archive file as-is.
    p = tmp_path / "fees.csv"
    p.write_text("date,ticker,fee\n2026-01-06,xyz,12\n")
    got, warn = borrow.refresh(["XYZ"], fetch=False, path=p)
    assert list(got["ticker"]) == ["XYZ"] and got["fee"].iloc[0] == 12.0 and not warn


def test_borrow_response_parses_plain_and_gzipped_json():
    import gzip, json
    from portfolio import borrow
    body = json.dumps({"daily": [{"date": "2026-12-11", "fee": 3.2}]}).encode()
    assert borrow.parse_response(body)["daily"][0]["fee"] == 3.2
    assert borrow.parse_response(gzip.compress(body))["daily"][0]["fee"] == 3.2


def test_group_summary_splits_by_group_and_status():
    def tr(ticker, g, status, direction, ret, alpha=0.0, contrib=0.0, sector_alpha=None):
        return dict(ticker=ticker, g=g, status=status, direction=direction, ret=ret, alpha=alpha,
                    contribution=contrib, win=ret > 0, sector_alpha=sector_alpha)
    trades = [
        tr("A", "Bio", "CLOSED", "LONG", 0.30, alpha=0.2, contrib=0.03, sector_alpha=0.1),
        tr("B", "Bio", "CLOSED", "SHORT", 0.20, alpha=0.1, contrib=0.02, sector_alpha=0.3),
        tr("C", "Other", "CLOSED", "LONG", -0.10, alpha=-0.15, contrib=-0.01),
        tr("D", "Bio", "OPEN", "LONG", 0.05),
    ]
    rows = analytics.group_summary(trades, lambda t: t["g"])
    by = {(r["status"], r["group"]): r for r in rows}
    bio = by[("CLOSED", "Bio")]
    assert bio["count"] == 2 and bio["longs"] == 1 and bio["shorts"] == 1
    assert bio["win_rate"] == 1.0 and bio["avg_ret"] == pytest.approx(0.25)
    assert bio["avg_sector_alpha"] == pytest.approx(0.2) and bio["contribution"] == pytest.approx(0.05)
    assert np.isnan(by[("CLOSED", "Other")]["avg_sector_alpha"])
    assert by[("CLOSED", "All")]["avg_sector_alpha"] == pytest.approx(0.2)  # only trades that have one
    assert by[("CLOSED", "All")]["count"] == 3
    assert by[("CLOSED", "All")]["contribution"] == pytest.approx(0.04)
    assert ("OPEN", "All") not in by  # only one open group, no total row needed


def test_dollar_contributions_add_up_to_compounded_total_return():
    px = [100, 110, 99, 120, 130, 117]
    m = make_market({"XYZ": [float(p) for p in px], "ABC": [50.0, 45, 40, 44, 30, 33], "SPY": [100.0] * 6},
                    rf_daily=0.001)
    tr = trades_df([[DATES[0], "XYZ", "OPEN", "LONG", 100.0, 60, ""],
                    [DATES[0], "ABC", "OPEN", "SHORT", 50.0, 40, ""]])
    sim = engine.simulate(tr, m, start_nav=100.0)
    daily_sum = sim.contrib.values.sum() + sim.interest_contrib.sum()
    total = sim.nav.iloc[-1] / 100.0 - 1
    assert abs(daily_sum - total) > 0.002  # summing daily returns does not reproduce the compounded total
    d = engine.dollar_contributions(sim)
    assert d.contrib.values.sum() + d.interest_contrib.sum() == pytest.approx(total)


def test_sleeve_alphas_add_up_and_a_hedged_sleeve_has_no_index_beta():
    idx = pd.bdate_range("2026-01-05", periods=300)
    rng = np.random.default_rng(1)
    rm = pd.Series(rng.normal(0.0005, 0.02, len(idx)), index=idx)
    idio = pd.Series(rng.normal(0.0, 0.01, len(idx)), index=idx)
    rf = pd.Series(0.0001, index=idx)
    mkt_px = (1 + rm).cumprod()
    # Sleeve "Bio": +50% long a stock = market + idio, -50% short the market (beta-neutral pair).
    # Sleeve "Other": 30% long the market.
    contrib = pd.DataFrame({"L": 0.5 * (rm + idio), "S": -0.5 * rm, "O": 0.3 * rm}, index=idx)
    weights = pd.DataFrame({"L": 0.5, "S": -0.5, "O": 0.3}, index=idx)
    rows = analytics.sleeve_regression(contrib, weights, {"L": "Bio", "S": "Bio", "O": "Other"}, rf, {"XBI": mkt_px})
    by = {r["group"]: r for r in rows}
    assert by["Bio"]["XBI"]["beta"] == pytest.approx(0.0, abs=0.05)
    assert by["Other"]["XBI"]["beta"] == pytest.approx(0.3, abs=1e-9)
    assert by["Bio"]["avg_net"] == pytest.approx(0.0) and by["Bio"]["avg_gross"] == pytest.approx(1.0)
    # Whole book (with the remaining 70% in cash earning rf) has alpha = sum of sleeve alphas.
    book_ex = (contrib.sum(axis=1) + (1 - 0.3) * rf - rf).iloc[1:]
    book = analytics.regression(book_ex, (mkt_px.pct_change() - rf).iloc[1:])
    assert by["Bio"]["XBI"]["alpha_annual"] + by["Other"]["XBI"]["alpha_annual"] == pytest.approx(book["alpha"] * 252)
    # Benchmark-adjusted book alpha: Bio vs XBI plus Other vs SPY equals the sum of those two sleeve alphas.
    spy_px = (1 + pd.Series(rng.normal(0.0004, 0.01, len(idx)), index=idx)).cumprod()
    rows2 = analytics.sleeve_regression(contrib, weights, {"L": "Bio", "S": "Bio", "O": "Other"}, rf,
                                        {"XBI": mkt_px, "SPY": spy_px})
    b2 = {r["group"]: r for r in rows2}
    adj = analytics.benchmark_adjusted_alpha(contrib, weights, {"L": "Bio", "S": "Bio", "O": "Other"}, rf,
                                             {"Bio": mkt_px, "Other": spy_px})
    assert adj["alpha_annual"] == pytest.approx(b2["Bio"]["XBI"]["alpha_annual"] + b2["Other"]["SPY"]["alpha_annual"])
    # With one sleeve, the t-stat is the ordinary OLS intercept t-stat.
    one = analytics.benchmark_adjusted_alpha(contrib, weights, {"L": "Bio", "S": "Bio", "O": "Other"}, rf,
                                             {"Bio": mkt_px})
    y_bio = (contrib["L"] + contrib["S"]).iloc[1:]   # net weight 0, so no financing term
    assert one["alpha_t"] == pytest.approx(analytics.regression(y_bio, (mkt_px.pct_change() - rf).iloc[1:])["alpha_t"])
    assert np.isfinite(adj["alpha_t"])


def test_borrow_intraday_export_condenses_to_rate_at_the_close_and_archive_wins():
    from portfolio import borrow
    raw = pd.DataFrame({"updated": ["2025-08-01 09:30:00", "2025-08-01 16:15:00", "2025-08-01 16:45:00",
                                    "2025-08-04 10:00:00", "2025-08-04 16:29:59"],
                        "fee": [5.0, 6.0, 7.0, 8.0, 9.0]})
    d = borrow.condense_intraday(raw, "xyz", cutoff="16:30")
    # Aug 1: last update by 16:30 is 6.0; the 16:45 update counts toward the next day (Aug 2).
    assert d.set_index("date")["fee"].to_dict() == {pd.Timestamp("2025-08-01"): 6.0, pd.Timestamp("2025-08-02"): 7.0,
                                                    pd.Timestamp("2025-08-04"): 9.0}
    assert set(d["ticker"]) == {"XYZ"}
    archive = pd.DataFrame({"date": pd.to_datetime(["2025-08-04"]), "ticker": ["XYZ"], "fee": [8.5]})
    both = borrow.with_backfill(archive, d)
    assert both.set_index("date")["fee"].to_dict()[pd.Timestamp("2025-08-04")] == 8.5
    assert len(both) == 3


def test_borrow_import_rejects_an_export_that_disagrees_with_the_archive(tmp_path):
    from portfolio import borrow_import
    f = tmp_path / "nasdaq-xyz.borrow_fee_ib.csv"
    f.write_text("updated,fee,available,rebate\n2025-08-01 16:00:00,5,1,0\n2025-12-04 16:00:00,9,1,0\n")
    archive = pd.DataFrame({"date": pd.to_datetime(["2025-12-04"]), "ticker": ["XYZ"], "fee": [1.0]})
    with pytest.raises(ValueError, match="agrees with the archive"):
        borrow_import.import_export(f, archive, start="2025-01-01")
    archive["fee"] = 9.0
    rows, _ = borrow_import.import_export(f, archive, start="2025-01-01")
    assert list(rows["date"]) == [pd.Timestamp("2025-08-01")]  # only days before the archive starts


def test_manual_prices_fill_only_missing_days_and_feed_beta():
    idx = pd.bdate_range("2023-01-06", periods=600)
    rng = np.random.default_rng(3)
    spy = pd.Series(100 * np.cumprod(1 + rng.normal(0, 0.01, len(idx))), index=idx)
    stock = spy ** 1.5 / spy.iloc[0] ** 0.5          # true beta about 1.5
    adj = pd.DataFrame({"SPY": spy, "XYZ": np.nan}, index=idx)
    adj.iloc[-1, 1] = 99.0                             # the feed only has the very last day
    m = Market(adj=adj, close=adj.copy(), splits=pd.DataFrame(0.0, index=idx, columns=adj.columns),
               rf_daily=pd.Series(0.0, index=idx), rf_source="test")
    fridays = idx[idx.weekday == 4]
    manual = pd.DataFrame({"date": list(fridays) + [idx[-1]], "ticker": "XYZ",
                           "close": list(stock[fridays]) + [1.0]})
    m2, warn = engine.add_manual_points(m, manual)
    assert m2.adj["XYZ"].iloc[-1] == 99.0             # real price kept, manual row for that day ignored
    assert m2.adj["XYZ"].notna().sum() == len(fridays) + 1 and warn
    b, how = engine.estimate_beta(m2.adj, "XYZ", idx[-2])
    assert "weekly" in how and b == pytest.approx(1.5, abs=0.1)


def test_position_notes_come_only_from_that_position():
    from portfolio.build import position_notes
    tr = trades_df([[DATES[0], "X", "OPEN", "SHORT", 100.0, 10, "why I shorted"],
                    [DATES[1], "X", "TRIM", "", 90.0, 5, "Trimmed portfolio to allow additional positions."],
                    [DATES[2], "X", "CLOSE", "", 80.0, 0, "covered at the catalyst"],
                    [DATES[3], "X", "OPEN", "SHORT", 90.0, 10, ""],
                    [DATES[4], "X", "CLOSE", "", 70.0, 0, ""]])
    tr["auto"] = [False, True, False, False, False]
    first, second = engine.lifecycles(tr)
    assert position_notes(first["events"]) == dict(open_note="why I shorted", exit_note="covered at the catalyst",
                                                   latest_note="covered at the catalyst")
    # the re-opened short has no notes of its own, so it must not borrow the first one's
    assert position_notes(second["events"]) == dict(open_note="", exit_note="", latest_note="")
    # automatic trims never count as the latest note
    assert position_notes(first["events"][:2])["latest_note"] == "why I shorted"


def test_pair_trade_counts_once_with_dollar_weighted_return_and_alpha():
    # Short S 2:1 against long L. S falls 30% (short +30%), L falls 10% (long -10%), market flat, rf 0.
    m = make_market({"S": [100.0, 70.0], "L": [100.0, 90.0], "SPY": [100.0, 100.0]})
    tr = trades_df([[DATES[0], "S", "OPEN", "SHORT", 100.0, 20, ""],
                    [DATES[0], "L", "OPEN", "LONG", 100.0, 10, ""],
                    [DATES[1], "S", "CLOSE", "", 70.0, 0, ""],
                    [DATES[1], "L", "CLOSE", "", 90.0, 0, ""]])
    sim = engine.simulate(tr, m)
    legs = [engine.trade_metrics(p, m, m.adj, sim, 1.0, DATES[1]) for p in engine.lifecycles(tr)]
    pair = engine.combine_pair(legs, "S / L", "test pair")
    # $200 short made $60, $100 long lost $10: $50 on $300 of gross capital
    assert pair["ret"] == pytest.approx(50 / 300)
    assert pair["alpha"] == pytest.approx(50 / 300)  # flat market: alpha = return
    assert pair["contribution"] == pytest.approx(sum(l["contribution"] for l in legs))
    assert pair["direction"] == "PAIR" and pair["status"] == "CLOSED" and pair["win"]
    stats = analytics.hit_rates([pair])
    assert stats["closed_count"] == 1 and stats["win_rate"] == 1.0


def test_gap_bridged_by_weekly_closes_is_not_flagged_but_a_long_gap_is():
    idx = pd.bdate_range("2026-01-05", periods=30)
    px = pd.Series(np.linspace(100, 130, 30), index=idx)
    feed = px.copy(); feed.iloc[1:-1] = np.nan  # the feed only has the first and last day
    mk = lambda s: Market(adj=pd.DataFrame({"X": s, "SPY": 100.0}), close=pd.DataFrame({"X": s, "SPY": 100.0}),
                          splits=pd.DataFrame(0.0, index=idx, columns=["X", "SPY"]),
                          rf_daily=pd.Series(0.0, index=idx), rf_source="test")
    tr = trades_df([[idx[0], "X", "OPEN", "LONG", 100.0, 10, ""], [idx[-1], "X", "CLOSE", "", 130.0, 0, ""]])
    weekly = pd.DataFrame({"date": idx[::5], "ticker": "X", "close": px.iloc[::5].values, "source": "weekly"})
    m, _ = engine.add_manual_points(mk(feed), weekly)
    _, warns, flagged = engine.prepare_market(m, tr, weekly)
    assert "X" not in flagged and any("weekly closes" in w for w in warns)
    _, warns, flagged = engine.prepare_market(mk(feed), tr, None)  # only the two endpoints: six weeks apart
    assert flagged["X"] and any("interpolated" in w for w in warns)
