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
    pos, _ = engine.lifecycles(tr)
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
    sim = engine.simulate(tr, m, start_nav=1000.0)
    assert sim.cash.iloc[-1] == pytest.approx(-200.0)
    assert any("Cash went negative" in w for w in sim.warnings)


# ------------------------------------------------------------------ alpha signs

def _one_day_trade(direction, stock_ret, mkt_ret, rf, beta):
    m = make_market({"XYZ": [100.0, 100 * (1 + stock_ret)], "SPY": [100.0, 100 * (1 + mkt_ret)]}, rf_daily=rf)
    tr = trades_df([[DATES[0], "XYZ", "OPEN", direction, 100.0, 10, ""],
                    [DATES[1], "XYZ", "CLOSE", "", 100 * (1 + stock_ret), 0, ""]])
    sim = engine.simulate(tr, m)
    pos, _ = engine.lifecycles(tr)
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
    pos, _ = engine.lifecycles(tr)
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
    pos, _ = engine.lifecycles(tr)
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
