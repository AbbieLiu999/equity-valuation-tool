"""Unit tests for dcf.py, using small hand-made inputs with known answers."""
import math
from dataclasses import replace

import pandas as pd
import pytest

from dcf import (DCFInputs, build_forecast, calculate_wacc, growth_path, implied_growth,
                 sanity_checks, sensitivity, validate_assumptions, value)


def make_inputs(**changes):
    """A simple, valid set of inputs; pass keyword arguments to change any of them."""
    inputs = DCFInputs(
        base_revenue=100.0, base_margin=0.20, base_year_end=pd.Timestamp("2025-12-31"),
        growth_rates=[0.10, 0.08, 0.06], ebit_margin_target=0.20, tax_rate=0.25,
        d_and_a_pct=0.05, capex_pct=0.06, nwc_pct=0.10, wacc=0.09, terminal_growth=0.03,
        terminal_roic=0.15, valuation_date=pd.Timestamp("2026-06-30"), net_claims=-20.0, shares=10.0,
    )
    return replace(inputs, **changes)


def make_assumptions(**operations):
    return {
        "horizon_years": 5,
        "growth": {"near_term": [0.10, 0.08], "terminal": 0.03, "terminal_roic": 0.15},
        "operations": {
            "ebit_margin_target": 0.30, "tax_rate": 0.18, "d_and_a_pct_revenue": 0.03,
            "capex_pct_revenue": 0.04, "nwc_pct_revenue_change": 0.10, **operations,
        },
        "discount_rate": {"equity_risk_premium": 0.05, "credit_rating": "AA"},
    }


def test_growth_fades_to_terminal():
    path = growth_path([0.30, 0.20], 0.03, 5)
    expected = [0.30, 0.20, 0.20 - 0.17 / 3, 0.20 - 0.34 / 3, 0.03]
    assert all(math.isclose(a, b) for a, b in zip(path, expected))


def test_growth_without_near_term_is_terminal_throughout():
    assert growth_path([], 0.03, 3) == [0.03, 0.03, 0.03]


def test_forecast_cash_flow_by_hand():
    inputs = make_inputs(growth_rates=[0.10], base_margin=0.20, ebit_margin_target=0.30,
                         capex_pct=0.08)
    year = build_forecast(inputs).iloc[0]
    # Revenue 110, EBIT 33 (30% margin reached in the only year), NOPAT 24.75,
    # D&A 5.5, capex 8.8, working capital 10% of the 10 increase = 1.0
    assert math.isclose(year["revenue"], 110)
    assert math.isclose(year["fcff"], 24.75 + 5.5 - 8.8 - 1.0)


def test_forecast_years_are_labelled_by_fiscal_year_end():
    assert list(build_forecast(make_inputs()).index) == ["FY2026", "FY2027", "FY2028"]


def test_terminal_value_and_value_per_share():
    result = value(make_inputs())
    final_nopat = result["forecast"]["nopat"].iloc[-1]
    # Growing 3% with a 15% return on new capital means reinvesting 3/15 = 20% of NOPAT.
    assert math.isclose(result["terminal_reinvestment_rate"], 0.20)
    expected = final_nopat * 1.03 * (1 - 0.20) / (0.09 - 0.03)
    assert math.isclose(result["terminal_value"], expected)
    # Net claims of -20 means net cash of 20, which adds to equity value.
    assert math.isclose(result["equity_value"], result["enterprise_value"] + 20)
    assert math.isclose(result["per_share"], result["equity_value"] / 10)


def test_terminal_growth_must_be_below_wacc():
    with pytest.raises(ValueError):
        value(make_inputs(terminal_growth=0.09))


def test_first_forecast_year_already_over():
    with pytest.raises(ValueError):
        value(make_inputs(valuation_date=pd.Timestamp("2027-01-15")))


def test_sensitivity_centre_matches_base_case_and_skips_impossible_cells():
    inputs = make_inputs(wacc=0.05, terminal_growth=0.04)
    grid = sensitivity(inputs)
    assert math.isclose(grid.iloc[2, 2], value(inputs)["per_share"])  # centre cell
    assert math.isnan(grid.iloc[0, 4])  # lowest WACC (4%) with highest growth (5%)


def test_reverse_dcf_recovers_the_growth_rate():
    inputs = make_inputs(growth_rates=[0.12] * 3)
    price = value(inputs)["per_share"]
    assert math.isclose(implied_growth(inputs, price), 0.12, abs_tol=1e-6)


def test_wacc_by_hand():
    w = calculate_wacc(risk_free_rate=0.04, beta=1.2, equity_risk_premium=0.05,
                       pretax_cost_of_debt=0.05, tax_rate=0.20, equity_value=900, debt=100)
    assert math.isclose(w["cost_of_equity"], 0.10)
    assert math.isclose(w["wacc"], 0.9 * 0.10 + 0.1 * 0.04)


def test_valid_assumptions_pass():
    validate_assumptions(make_assumptions())


def test_percent_typed_instead_of_decimal_is_caught():
    with pytest.raises(ValueError, match="decimals"):
        validate_assumptions(make_assumptions(tax_rate=18))


def test_missing_assumption_is_caught():
    a = make_assumptions()
    del a["operations"]["nwc_pct_revenue_change"]
    with pytest.raises(ValueError, match="nwc_pct_revenue_change"):
        validate_assumptions(a)


def test_ratios_with_a_historical_fallback_are_optional():
    a = make_assumptions()
    for key in ("tax_rate", "d_and_a_pct_revenue", "capex_pct_revenue"):
        del a["operations"][key]
    validate_assumptions(a)  # no error: run_dcf.py uses the 3-year historical averages


def test_sanity_checks_flag_capex_below_d_and_a():
    inputs = make_inputs(capex_pct=0.02, d_and_a_pct=0.05)
    warnings = sanity_checks(inputs, value(inputs), risk_free_rate=0.04)
    assert any("Reinvestment may be too low" in w for w in warnings)


def test_capex_below_d_and_a_is_fine_when_revenue_shrinks():
    inputs = make_inputs(capex_pct=0.02, d_and_a_pct=0.05, growth_rates=[-0.05, -0.03, -0.02])
    warnings = sanity_checks(inputs, value(inputs), risk_free_rate=0.04)
    assert not any("Reinvestment may be too low" in w for w in warnings)


def test_implausible_historical_tax_rate_falls_back_to_marginal_rate():
    from dcf import MARGINAL_TAX_RATE, fallback_tax_rate
    assert fallback_tax_rate(0.18) == 0.18
    assert fallback_tax_rate(-0.05) == MARGINAL_TAX_RATE
    assert fallback_tax_rate(0.55) == MARGINAL_TAX_RATE
    inputs = make_inputs()
    result = value(inputs)
    warnings = sanity_checks(inputs, result, risk_free_rate=0.04, historical_tax_rate=0.55)
    assert any("marginal" in w for w in warnings)
    # No warning when the tax rate was set in the file, or the history is plausible.
    for historical in (None, 0.18):
        warnings = sanity_checks(inputs, result, risk_free_rate=0.04, historical_tax_rate=historical)
        assert not any("marginal" in w for w in warnings)


def test_higher_return_on_new_capital_means_less_reinvestment_and_more_value():
    low = value(make_inputs(terminal_roic=0.10))
    high = value(make_inputs(terminal_roic=0.30))
    assert high["terminal_reinvestment_rate"] < low["terminal_reinvestment_rate"]
    assert high["per_share"] > low["per_share"]


def test_return_on_new_capital_must_be_above_terminal_growth():
    with pytest.raises(ValueError):
        value(make_inputs(terminal_roic=0.03))


def test_return_on_new_capital_typed_as_percent_is_caught():
    a = make_assumptions()
    a["growth"]["terminal_roic"] = 30
    with pytest.raises(ValueError, match="decimal"):
        validate_assumptions(a)


# ---------- R&D capitalized (Damodaran's approach) ----------

def with_rnd(**changes):
    return make_inputs(rnd_pct=0.10, rnd_life=3, rnd_history=(6.0, 7.0, 8.0), **changes)


def test_rnd_amortization_uses_the_previous_years():
    from dcf import rnd_amortization
    # Year 1: (30 + 60 + 90) / 3. Year 2: (60 + 90 + 120) / 3.
    assert rnd_amortization([30, 60, 90], [120, 150], life=3) == [60, 90]


def test_capitalizing_rnd_leaves_free_cash_flow_unchanged():
    expensed = build_forecast(make_inputs())
    capitalized = build_forecast(with_rnd())
    assert all(math.isclose(a, b) for a, b in zip(expensed["fcff"], capitalized["fcff"]))
    # Net R&D is added to both NOPAT and reinvestment, so they still net to FCFF.
    net = capitalized["nopat_adjusted"] - capitalized["reinvestment"]
    assert all(math.isclose(a, b) for a, b in zip(net, capitalized["fcff"]))


def test_terminal_value_uses_capitalized_nopat():
    result = value(with_rnd())
    final_nopat = result["forecast"]["nopat_adjusted"].iloc[-1]
    expected = final_nopat * 1.03 * (1 - 0.03 / 0.15) / (0.09 - 0.03)
    assert math.isclose(result["terminal_value"], expected)


def test_capitalizing_rnd_needs_enough_history():
    with pytest.raises(ValueError, match="R&D history"):
        build_forecast(make_inputs(rnd_pct=0.10, rnd_life=5, rnd_history=(6.0, 7.0)))


def test_implied_return_on_new_capital():
    f = build_forecast(make_inputs())
    expected = (f["nopat_adjusted"].iloc[1] - f["nopat_adjusted"].iloc[0]) / f["reinvestment"].iloc[0]
    assert math.isclose(f["implied_roic"].iloc[1], expected)
    assert pd.isna(f["implied_roic"].iloc[0])  # no prior forecast year


def test_rnd_assumptions_are_checked():
    a = make_assumptions(rnd_pct_revenue=9)
    with pytest.raises(ValueError, match="rnd_pct_revenue"):
        validate_assumptions(a)
    a = make_assumptions(rnd_pct_revenue=0.09, rnd_life=0)
    with pytest.raises(ValueError, match="rnd_life"):
        validate_assumptions(a)


# ---------- Reinvestment linked to growth (sales-to-capital) ----------

def test_sales_to_capital_reinvestment_and_cash_flow():
    f = build_forecast(make_inputs(growth_rates=[0.10, 0.05], sales_to_capital=2.0))
    # Revenue 100 -> 110 -> 115.5: extra revenue 10 then 5.5, so reinvestment 5 then 2.75.
    assert list(f["reinvestment"].round(6)) == [5.0, 2.75]
    assert all(math.isclose(a, b) for a, b in zip(f["fcff"], f["nopat_adjusted"] - f["reinvestment"]))


def test_sales_to_capital_with_rnd_splits_reinvestment():
    f = build_forecast(with_rnd(sales_to_capital=2.0))
    net_rnd = f["rnd"] - f["rnd_amortization"]
    assert all(math.isclose(a, b) for a, b in zip(f["net_capex_and_wc"], f["reinvestment"] - net_rnd))


def test_falling_revenue_does_not_release_capital():
    f = build_forecast(make_inputs(growth_rates=[-0.10], sales_to_capital=2.0))
    assert f["reinvestment"].iloc[0] == 0


def test_reverse_dcf_works_with_sales_to_capital():
    inputs = make_inputs(growth_rates=[0.12] * 3, sales_to_capital=2.0)
    price = value(inputs)["per_share"]
    assert math.isclose(implied_growth(inputs, price), 0.12, abs_tol=1e-6)


def test_sales_to_capital_replaces_capex_and_working_capital():
    a = make_assumptions(sales_to_capital=1.5)
    del a["operations"]["capex_pct_revenue"]
    del a["operations"]["nwc_pct_revenue_change"]
    validate_assumptions(a)  # no error
    a["operations"]["sales_to_capital"] = 0
    with pytest.raises(ValueError, match="sales_to_capital"):
        validate_assumptions(a)


def test_warns_when_reinvestment_is_below_net_rnd():
    inputs = with_rnd(sales_to_capital=40.0)  # almost no reinvestment for the growth assumed
    warnings = sanity_checks(inputs, value(inputs), risk_free_rate=0.04)
    assert any("less reinvestment than net R&D" in w for w in warnings)

# ---------- Defaults for terminal assumptions and the credit rating ----------

def test_terminal_growth_and_return_on_new_capital_are_optional():
    a = make_assumptions()
    del a["growth"]["terminal"]
    del a["growth"]["terminal_roic"]
    validate_assumptions(a)  # no error: run_dcf.py uses the risk-free rate and WACC


def test_terminal_return_still_checked_when_set():
    a = make_assumptions()
    del a["growth"]["terminal"]
    a["growth"]["terminal_roic"] = 15  # typed as a percent
    with pytest.raises(ValueError, match="terminal_roic"):
        validate_assumptions(a)


def test_credit_rating_is_optional():
    a = make_assumptions()
    a["discount_rate"].pop("credit_rating", None)
    a["discount_rate"].pop("pretax_cost_of_debt", None)
    validate_assumptions(a)  # no error: run_dcf.py derives a synthetic rating


def test_synthetic_rating_follows_damodaran_table():
    from dcf import synthetic_rating
    assert synthetic_rating(100, 10) == ("AAA", 10.0)
    assert synthetic_rating(100, 100 / 7)[0] == "AA"
    assert synthetic_rating(100, 100 / 6)[0] == "A+"
    assert synthetic_rating(100, 20)[0] == "A"        # 5.0x
    assert synthetic_rating(100, 25)[0] == "A-"       # 4.0x
    assert synthetic_rating(100, 100 / 3)[0] == "BBB"  # exactly 3.0x is not above A-'s floor
    assert synthetic_rating(100, 100 / 2.1)[0] == "BB"  # 2.1x
    assert synthetic_rating(100, 50)[0] == "B+"       # exactly 2.0x is not above BB's floor
    assert synthetic_rating(-10, 5)[0] == "D"         # operating loss


def test_zero_interest_expense_is_rated_aaa_without_dividing_by_zero():
    from dcf import synthetic_rating
    rating, coverage = synthetic_rating(100, 0.0)
    assert rating == "AAA" and math.isinf(coverage)
    assert synthetic_rating(100, 1e-9)[0] == "AAA"  # nearly no debt


def test_missing_interest_expense_is_not_treated_as_zero():
    from dcf import synthetic_rating
    with pytest.raises(ValueError, match="no interest expense"):
        synthetic_rating(100, math.nan)  # may have debt but not tag its interest
    with pytest.raises(ValueError, match="negative"):
        synthetic_rating(100, -1.0)


def test_synthetic_ratings_map_to_fred_buckets():
    from market_data import rating_bucket
    assert [rating_bucket(r) for r in ("A+", "A", "A-")] == ["A", "A", "A"]
    with pytest.raises(ValueError):
        rating_bucket("BB+")  # below investment grade: no FRED series here


# ---------- Capex fading to a terminal level ----------

def test_capex_moves_in_a_straight_line_to_its_terminal_level():
    f = build_forecast(make_inputs(capex_pct=0.09, capex_pct_terminal=0.06))
    assert list((f["capex"] / f["revenue"]).round(6)) == [0.08, 0.07, 0.06]


def test_capex_stays_flat_without_a_terminal_level():
    f = build_forecast(make_inputs(capex_pct=0.09))
    assert all(math.isclose(x, 0.09) for x in f["capex"] / f["revenue"])


def test_capex_fading_below_d_and_a_is_flagged_for_the_right_years():
    inputs = make_inputs(capex_pct=0.08, capex_pct_terminal=0.02, d_and_a_pct=0.05)
    warnings = sanity_checks(inputs, value(inputs), risk_free_rate=0.04)
    message = next(w for w in warnings if "Reinvestment may be too low" in w)
    assert "FY2027-FY2028" in message  # 6% in FY2026 is still above D&A


def test_capex_terminal_with_sales_to_capital_is_rejected():
    a = make_assumptions(sales_to_capital=1.5, capex_pct_revenue_terminal=0.03)
    with pytest.raises(ValueError, match="capex_pct_revenue_terminal"):
        validate_assumptions(a)


# ---------- Sensitivity when the return on new capital follows WACC ----------

def test_sensitivity_keeps_return_on_new_capital_fixed_by_default():
    inputs = make_inputs(terminal_roic=0.12)
    grid = sensitivity(inputs)
    for wacc in grid.index:
        expected = value(replace(inputs, wacc=wacc))["per_share"]
        assert math.isclose(grid.loc[wacc, inputs.terminal_growth], expected)


def test_sensitivity_return_on_new_capital_can_follow_each_rows_wacc():
    inputs = make_inputs(terminal_roic=0.09)  # equal to the base WACC
    grid = sensitivity(inputs, roic_follows_wacc=True)
    for wacc in grid.index:
        expected = value(replace(inputs, wacc=wacc, terminal_roic=wacc))["per_share"]
        assert math.isclose(grid.loc[wacc, inputs.terminal_growth], expected)
    # With return on new capital equal to WACC, growth adds no value: the terminal value is
    # next year's NOPAT / WACC, and terminal growth only enters through that NOPAT.
    for growth in grid.columns:
        result = value(replace(inputs, terminal_growth=growth))
        final_nopat = result["forecast"]["nopat_adjusted"].iloc[-1]
        assert math.isclose(result["terminal_value"], final_nopat * (1 + growth) / inputs.wacc)


# ---------- Non-operating investments ----------

def test_non_operating_investments_value_is_optional_and_checked():
    validate_assumptions(make_assumptions())  # no [balance_sheet] section: nothing added
    a = make_assumptions()
    a["balance_sheet"] = {"non_operating_investments_value": 37.8}
    validate_assumptions(a)
    for bad in (-1, "37.8", 37_800_000_000):  # negative, text, raw dollars instead of billions
        a["balance_sheet"]["non_operating_investments_value"] = bad
        with pytest.raises(ValueError, match="non_operating_investments_value"):
            validate_assumptions(a)


def test_non_operating_investments_add_to_equity_value_one_for_one():
    base = value(make_inputs())
    added = value(make_inputs(net_claims=-20.0 - 15.0))  # what run_dcf.py does with 15 added
    assert math.isclose(added["equity_value"] - base["equity_value"], 15.0)
    assert math.isclose(added["enterprise_value"], base["enterprise_value"])


# ---------- Reverse DCF on margin, return on new capital and WACC ----------

def test_solver_works_whether_value_rises_or_falls():
    from dcf import solve_for_price
    assert math.isclose(solve_for_price(lambda x: 2 * x - 1, 0, 1), 0.5, abs_tol=1e-9)
    assert math.isclose(solve_for_price(lambda x: 1 - 2 * x, 0, 1), 0.5, abs_tol=1e-9)
    assert solve_for_price(lambda x: x + 5, 0, 1) is None  # never reaches zero in the range


def test_implied_margin_recovers_the_margin_behind_a_price():
    from dcf import implied_margin
    price = value(make_inputs(ebit_margin_target=0.27))["per_share"]
    assert math.isclose(implied_margin(make_inputs(), price), 0.27, abs_tol=1e-6)


def test_implied_terminal_roic_recovers_the_return_behind_a_price():
    from dcf import implied_terminal_roic
    price = value(make_inputs(terminal_roic=0.25))["per_share"]
    assert math.isclose(implied_terminal_roic(make_inputs(), price), 0.25, abs_tol=1e-6)


def test_implied_wacc_recovers_the_discount_rate_behind_a_price():
    from dcf import implied_wacc
    price = value(make_inputs(wacc=0.08))["per_share"]
    assert math.isclose(implied_wacc(make_inputs(), price), 0.08, abs_tol=1e-6)
    # With the return on new capital following WACC, both move together.
    price = value(make_inputs(wacc=0.08, terminal_roic=0.08))["per_share"]
    assert math.isclose(implied_wacc(make_inputs(terminal_roic=0.09), price, roic_follows_wacc=True),
                        0.08, abs_tol=1e-6)


def test_reverse_dcf_says_which_way_an_unreachable_price_misses():
    from dcf import IMPLIED_ROIC_MAX, reverse_dcf
    inputs = make_inputs()
    result = reverse_dcf(inputs, price=1e6, variable="roic")
    assert result["implied"] is None
    assert result["high"] == IMPLIED_ROIC_MAX
    assert max(result["value_at_low"], result["value_at_high"]) < 1e6  # price above every value
    # When ROIC follows WACC, growth adds no value, so even a WACC just above terminal growth
    # gives a finite value and a high enough price can't be reached.
    result = reverse_dcf(inputs, price=1e6, variable="wacc", roic_follows_wacc=True)
    assert result["implied"] is None and result["value_at_low"] < 1e6
    with pytest.raises(ValueError, match="unknown"):
        reverse_dcf(inputs, price=10, variable="tax_rate")


def test_growth_margin_grid_matches_single_runs_and_rises_on_both_axes():
    from dcf import growth_margin_grid
    inputs = make_inputs()
    grid = growth_margin_grid(inputs, [0.0, 0.05, 0.10], [0.15, 0.20, 0.25])
    expected = value(replace(inputs, growth_rates=[0.05] * 3, ebit_margin_target=0.20))["per_share"]
    assert math.isclose(grid.loc[0.20, 0.05], expected)
    assert (grid.diff(axis=1).iloc[:, 1:] > 0).all().all()  # higher growth, higher value
    assert (grid.diff(axis=0).iloc[1:] > 0).all().all()     # higher margin, higher value


# ---------- Reverse DCF on beta ----------

CAPITAL = {"risk_free_rate": 0.04, "equity_risk_premium": 0.05,
           "after_tax_cost_of_debt": 0.04, "debt_weight": 0.10}


def test_beta_for_wacc_inverts_calculate_wacc():
    from dcf import beta_for_wacc
    w = calculate_wacc(risk_free_rate=0.04, beta=1.2, equity_risk_premium=0.05,
                       pretax_cost_of_debt=0.05, tax_rate=0.20, equity_value=900, debt=100)
    assert math.isclose(beta_for_wacc(w["wacc"], 0.04, 0.05, w["after_tax_cost_of_debt"],
                                      w["debt_weight"]), 1.2)


def test_implied_beta_gives_back_the_price():
    from dcf import beta_for_wacc, reverse_dcf
    # Build inputs whose WACC comes from a beta of 0.8, value them, then solve from another WACC.
    wacc_at = lambda b: 0.9 * (0.04 + b * 0.05) + 0.1 * 0.04
    price = value(make_inputs(wacc=wacc_at(0.8)))["per_share"]
    result = reverse_dcf(make_inputs(wacc=wacc_at(1.2)), price, "beta", capital=CAPITAL)
    assert math.isclose(result["implied"], 0.8, abs_tol=1e-6)
    assert result["low"] < result["high"]  # beta range runs the same way as the WACC range
    assert math.isclose(result["high"], beta_for_wacc(0.30, **CAPITAL))


def test_beta_reverse_dcf_needs_the_other_wacc_inputs():
    from dcf import reverse_dcf
    with pytest.raises(ValueError, match="capital"):
        reverse_dcf(make_inputs(), price=10, variable="beta")
