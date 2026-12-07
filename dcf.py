"""Discounted cash flow model.

Pure calculations: nothing here reads files or uses the internet,
so every function can be tested with small hand-made inputs.
"""
import math
from dataclasses import dataclass, replace

import pandas as pd

from metrics import (add_return_metrics, balance_sheet_bridge, incremental_roic,
                     incremental_sales_to_capital)

REQUIRED_KEYS = {
    # terminal and terminal_roic are optional: when left out, run_dcf.py sets terminal growth
    # to the risk-free rate and the return on new capital to WACC.
    "growth": ["near_term"],
    # tax_rate, d_and_a_pct_revenue and capex_pct_revenue are optional:
    # when left out, run_dcf.py uses the 3-year historical averages.
    "operations": ["ebit_margin_target"],
    "discount_rate": ["equity_risk_premium"],
}

# Used instead of the historical average tax rate when that average is implausible
# (e.g. distorted by a loss year or a one-off tax charge).
MARGINAL_TAX_RATE = 0.25
PLAUSIBLE_TAX_RANGE = (0.0, 0.40)


def tax_rate_is_plausible(rate):
    low, high = PLAUSIBLE_TAX_RANGE
    return low <= rate <= high


def fallback_tax_rate(historical):
    """The historical average tax rate, or the marginal rate if the average is outside 0%-40%."""
    return historical if tax_rate_is_plausible(historical) else MARGINAL_TAX_RATE


# Synthetic credit rating from the interest coverage ratio (EBIT / interest expense), for
# large non-financial companies (market cap above $5 billion). Each entry is
# (coverage must be above this, rating), checked from the top.
# Source: Aswath Damodaran, "Ratings, Interest Coverage Ratios and Default Spread",
# https://pages.stern.nyu.edu/~adamodar/New_Home_Page/datafile/ratings.html
# The thresholds have been stable for years, but check them against his latest January update.
SYNTHETIC_RATINGS = [
    (8.5, "AAA"),
    (6.5, "AA"),
    (5.5, "A+"),
    (4.25, "A"),
    (3.0, "A-"),
    (2.5, "BBB"),
    (2.25, "BB+"),
    (2.0, "BB"),
    (1.75, "B+"),
    (1.5, "B"),
    (1.25, "B-"),
    (0.8, "CCC"),
    (0.65, "CC"),
    (0.2, "C"),
]


def synthetic_rating(ebit, interest_expense):
    """Return (rating, interest coverage) from Damodaran's coverage table.

    Interest expense of exactly zero means effectively unlimited coverage, so it is rated AAA
    rather than dividing by zero. Missing interest expense (NaN) is not the same as zero:
    the company may have debt but not tag its interest, so it raises ValueError instead.
    """
    if math.isnan(ebit):
        raise ValueError("no operating income to calculate interest coverage from")
    if math.isnan(interest_expense):
        raise ValueError("no interest expense reported for the latest fiscal year")
    if interest_expense < 0:
        raise ValueError(f"interest expense is negative ({interest_expense:,.0f}); check the data")
    if interest_expense == 0:
        return "AAA", math.inf
    coverage = ebit / interest_expense
    for floor, rating in SYNTHETIC_RATINGS:
        if coverage > floor:
            return rating, coverage
    return "D", coverage


@dataclass
class DCFInputs:
    """Everything the model needs, in one place. Rates are decimals (0.05 = 5%)."""

    base_revenue: float          # revenue in the latest fiscal year (year 0)
    base_margin: float           # EBIT margin in the latest fiscal year
    base_year_end: pd.Timestamp  # end of the latest fiscal year
    growth_rates: list           # revenue growth for each forecast year
    ebit_margin_target: float    # EBIT margin reached by the final forecast year
    tax_rate: float
    d_and_a_pct: float           # D&A as a share of revenue
    capex_pct: float             # capex as a share of revenue (at the start of the forecast)
    nwc_pct: float               # working capital investment as a share of the revenue increase
    wacc: float
    terminal_growth: float
    terminal_roic: float         # return on new invested capital after the forecast
    valuation_date: pd.Timestamp
    net_claims: float            # debt + leases + minority interest - cash - securities
    shares: float
    # Optional: capitalize R&D (Damodaran's approach). Leave rnd_pct as None to expense R&D.
    rnd_pct: float = None        # R&D as a share of revenue in the forecast
    rnd_life: int = 5            # years over which each year's R&D is written off
    rnd_history: tuple = ()      # actual R&D in past years, oldest first (at least rnd_life years)
    # Optional: link reinvestment to growth (Damodaran's approach). When set,
    # reinvestment = extra revenue / sales_to_capital, and capex_pct and nwc_pct are not used.
    sales_to_capital: float = None
    # Optional: capex as a share of revenue in the final forecast year. When set, capex moves in a
    # straight line from capex_pct to this value; when None, it stays at capex_pct.
    capex_pct_terminal: float = None


def validate_assumptions(a):
    """Check an assumptions file is complete and sensible. Raise ValueError if not."""
    problems = []
    if not isinstance(a.get("horizon_years"), int) or a["horizon_years"] < 1:
        problems.append("horizon_years must be a whole number of at least 1")
    for section, keys in REQUIRED_KEYS.items():
        for key in keys:
            if key not in a.get(section, {}):
                problems.append(f"missing {key} in [{section}]")
    # Reinvestment comes either from sales-to-capital, or from capex and working capital
    # (capex falls back to its historical average, working capital has no fallback).
    operations = a.get("operations", {})
    if "sales_to_capital" not in operations and "nwc_pct_revenue_change" not in operations:
        problems.append("missing nwc_pct_revenue_change in [operations] "
                        "(or set sales_to_capital instead)")
    if "sales_to_capital" in operations and "capex_pct_revenue_terminal" in operations:
        problems.append("capex_pct_revenue_terminal isn't used when sales_to_capital is set; "
                        "remove one of them")
    # credit_rating and pretax_cost_of_debt are optional: with neither, run_dcf.py derives
    # a synthetic rating from interest coverage.
    discount_rate = a.get("discount_rate", {})

    if not problems:
        growth = a["growth"]
        if len(growth["near_term"]) > a["horizon_years"]:
            problems.append("there are more near-term growth rates than forecast years")
        # Catch "5" typed for 5%: every rate in the file should be a decimal.
        rate_keys = ["ebit_margin_target", "tax_rate", "d_and_a_pct_revenue",
                     "capex_pct_revenue", "capex_pct_revenue_terminal", "nwc_pct_revenue_change"]
        rates = {
            "equity_risk_premium": discount_rate["equity_risk_premium"],
            **{key: a["operations"][key] for key in rate_keys if key in a["operations"]},
        }
        if "terminal" in growth:
            rates["terminal growth"] = growth["terminal"]
        for name, rate in rates.items():
            if not -1 < rate < 1:
                problems.append(f"{name} is {rate}; rates must be decimals, e.g. 0.05 for 5%")
        operations = a["operations"]
        if "sales_to_capital" in operations and not 0 < operations["sales_to_capital"] < 50:
            problems.append("sales_to_capital must be positive, e.g. 1.5 for $1.50 of extra revenue "
                            "per $1 of extra capital")
        if "rnd_pct_revenue" in operations:
            if not 0 <= operations["rnd_pct_revenue"] < 1:
                problems.append(f"rnd_pct_revenue is {operations['rnd_pct_revenue']}; "
                                "use a decimal, e.g. 0.08 for 8%")
            life = operations.get("rnd_life", 5)
            if not isinstance(life, int) or not 1 <= life <= 15:
                problems.append("rnd_life must be a whole number of years from 1 to 15")
        roic = growth.get("terminal_roic")
        if roic is None:
            pass  # defaults to WACC in run_dcf.py; value() checks it is above terminal growth
        elif not 0 < roic < 5:
            problems.append(f"terminal_roic is {roic}; use a decimal, e.g. 0.30 for 30%")
        elif "terminal" in growth and roic <= growth["terminal"]:
            problems.append("terminal_roic must be above terminal growth, "
                            "otherwise growth would need all cash flow or more to be reinvested")

    # Optional: value of non-operating investments to add to equity value, in USD billions.
    value_ = a.get("balance_sheet", {}).get("non_operating_investments_value")
    if value_ is not None:
        if isinstance(value_, bool) or not isinstance(value_, (int, float)) or value_ < 0:
            problems.append("non_operating_investments_value must be a number of USD billions, 0 or more")
        elif value_ >= 10_000:
            problems.append(f"non_operating_investments_value is {value_}; it is in USD billions, "
                            "e.g. 37.8 for $37.8 billion")

    if problems:
        raise ValueError("Problems in the assumptions file:\n  - " + "\n  - ".join(problems))


def growth_path(near_term, terminal, years):
    """Near-term growth rates first, then a straight-line fade down to the terminal rate."""
    path = list(near_term)
    last = path[-1] if path else terminal
    remaining = years - len(path)
    for step in range(1, remaining + 1):
        path.append(last + (terminal - last) * step / remaining)
    return path


def rnd_amortization(history, forecast, life):
    """Amortization of capitalized R&D in each forecast year.

    Each year's R&D is written off evenly over the following `life` years, so a
    year's amortization is 1/life of each of the previous `life` years' R&D.
    """
    if len(history) < life:
        raise ValueError(
            f"Capitalizing R&D over {life} years needs at least {life} years of R&D history, "
            f"but only {len(history)} were found."
        )
    spending = list(history) + list(forecast)
    start = len(history)
    return [sum(spending[i - life:i]) / life for i in range(start, start + len(forecast))]


def build_forecast(inputs):
    """Project revenue and free cash flow to the firm (FCFF) for each forecast year."""
    years = len(inputs.growth_rates)
    revenue = inputs.base_revenue
    rows = []
    for i, growth in enumerate(inputs.growth_rates, start=1):
        prior_revenue = revenue
        revenue = prior_revenue * (1 + growth)
        # The EBIT margin moves in a straight line from today's level to the target.
        margin = inputs.base_margin + (inputs.ebit_margin_target - inputs.base_margin) * i / years
        ebit = revenue * margin
        nopat = ebit * (1 - inputs.tax_rate)
        d_and_a = revenue * inputs.d_and_a_pct
        # Capex stays at capex_pct, or moves in a straight line to capex_pct_terminal.
        capex_pct = inputs.capex_pct
        if inputs.capex_pct_terminal is not None:
            capex_pct += (inputs.capex_pct_terminal - inputs.capex_pct) * i / years
        capex = revenue * capex_pct
        nwc_change = (revenue - prior_revenue) * inputs.nwc_pct
        rows.append({
            "year_end": inputs.base_year_end + pd.DateOffset(years=i),
            "revenue": revenue,
            "growth": growth,
            "ebit_margin": margin,
            "ebit": ebit,
            "nopat": nopat,
            "d_and_a": d_and_a,
            "capex": capex,
            "nwc_change": nwc_change,
            "fcff": nopat + d_and_a - capex - nwc_change,
        })
    forecast = pd.DataFrame(rows)
    forecast.index = [f"FY{end.year}" for end in forecast["year_end"]]

    # The NOPAT that reinvestment earns a return on. When R&D is capitalized
    # (Damodaran's approach), net R&D (spending minus amortization) is added to it.
    forecast["nopat_adjusted"] = forecast["nopat"]
    net_rnd = 0.0
    if inputs.rnd_pct is not None:
        forecast["rnd"] = forecast["revenue"] * inputs.rnd_pct
        amortization = rnd_amortization(inputs.rnd_history, forecast["rnd"], inputs.rnd_life)
        forecast["rnd_amortization"] = pd.Series(amortization, index=forecast.index)
        net_rnd = forecast["rnd"] - forecast["rnd_amortization"]
        forecast["nopat_adjusted"] = forecast["nopat"] + net_rnd  # R&D stays tax-deductible

    if inputs.sales_to_capital is None:
        # Reinvestment from the capex, D&A and working capital assumptions, plus net R&D.
        # Adding net R&D to both NOPAT and reinvestment leaves free cash flow unchanged.
        forecast["reinvestment"] = (forecast["capex"] - forecast["d_and_a"]
                                    + forecast["nwc_change"] + net_rnd)
    else:
        # Reinvestment follows growth: each $1 of extra revenue needs 1 / sales_to_capital
        # of extra capital. Falling revenue doesn't release capital (floored at 0).
        prior_revenue = forecast["revenue"].shift(fill_value=inputs.base_revenue)
        added_revenue = forecast["revenue"] - prior_revenue
        forecast["reinvestment"] = (added_revenue / inputs.sales_to_capital).clip(lower=0)
        forecast["fcff"] = forecast["nopat_adjusted"] - forecast["reinvestment"]
        # What's left for capex beyond D&A and for working capital, after net R&D
        forecast["net_capex_and_wc"] = forecast["reinvestment"] - net_rnd
        forecast[["capex", "nwc_change"]] = math.nan  # not used in this mode

    # The return on new capital that the assumptions imply each year:
    # extra NOPAT this year / what was reinvested the year before.
    prior = forecast["reinvestment"].shift()
    forecast["implied_roic"] = (forecast["nopat_adjusted"].diff() / prior).where(prior > 0)
    return forecast


def value(inputs):
    """Run the DCF and return the forecast, enterprise value and value per share."""
    if inputs.terminal_growth >= inputs.wacc:
        raise ValueError(
            f"Terminal growth ({inputs.terminal_growth:.1%}) must be below WACC ({inputs.wacc:.1%}), "
            "otherwise the terminal value is infinite."
        )
    forecast = build_forecast(inputs)

    # Discount each year from the valuation date to that fiscal year's end.
    years_away = (forecast["year_end"] - inputs.valuation_date).dt.days / 365.25
    if years_away.iloc[0] <= 0:
        raise ValueError(
            "The first forecast year has already ended. Run update_data.py to load the latest 10-K."
        )
    forecast["discount_factor"] = 1 / (1 + inputs.wacc) ** years_away
    forecast["pv_fcff"] = forecast["fcff"] * forecast["discount_factor"]

    final = forecast.iloc[-1]
    g = inputs.terminal_growth
    if inputs.terminal_roic <= g:
        raise ValueError(
            f"Return on new capital ({inputs.terminal_roic:.1%}) must be above terminal growth ({g:.1%})."
        )
    # Growth has to be paid for. To grow at g when new capital earns a return of R,
    # a company must reinvest g / R of its NOPAT every year (Damodaran's approach).
    # So terminal free cash flow is next year's NOPAT minus that reinvestment.
    # With R&D capitalized, NOPAT and the return on new capital are both measured
    # with R&D treated as investment, so terminal_roic must be on that basis too.
    terminal_reinvestment_rate = g / inputs.terminal_roic
    terminal_fcff = final["nopat_adjusted"] * (1 + g) * (1 - terminal_reinvestment_rate)
    terminal_value = terminal_fcff / (inputs.wacc - g)
    pv_terminal = terminal_value * final["discount_factor"]
    pv_forecast = forecast["pv_fcff"].sum()
    enterprise_value = pv_forecast + pv_terminal
    equity_value = enterprise_value - inputs.net_claims

    return {
        "forecast": forecast,
        "pv_forecast": pv_forecast,
        "terminal_value": terminal_value,
        "pv_terminal": pv_terminal,
        "enterprise_value": enterprise_value,
        "terminal_share": pv_terminal / enterprise_value,
        "terminal_reinvestment_rate": terminal_reinvestment_rate,
        # For comparison: share of NOPAT reinvested in the final forecast year
        "final_year_reinvestment_rate": final["reinvestment"] / final["nopat_adjusted"],
        # Cross-check with the exit multiple method: what EV/EBITDA does the terminal value imply?
        "implied_exit_multiple": terminal_value / (final["ebit"] + final["d_and_a"]),
        "equity_value": equity_value,
        "per_share": equity_value / inputs.shares,
    }


def sensitivity(inputs, steps=(-0.01, -0.005, 0.0, 0.005, 0.01), roic_follows_wacc=False):
    """Value per share for a grid of WACC (rows) and terminal growth (columns).

    roic_follows_wacc: set the return on new capital equal to each row's WACC, for when
    terminal_roic defaulted to WACC; otherwise it stays fixed at inputs.terminal_roic.
    Cells where terminal growth isn't below WACC (or the return on new capital) are left empty.
    """
    table = {}
    for wacc_step in steps:
        wacc = inputs.wacc + wacc_step
        roic = wacc if roic_follows_wacc else inputs.terminal_roic
        row = {}
        for growth_step in steps:
            growth = inputs.terminal_growth + growth_step
            if growth >= wacc or growth >= roic:
                row[growth] = math.nan
            else:
                row[growth] = value(replace(inputs, wacc=wacc, terminal_growth=growth,
                                            terminal_roic=roic))["per_share"]
        table[wacc] = row
    return pd.DataFrame.from_dict(table, orient="index")


def solve_for_price(gap, low, high, iterations=100):
    """Find where gap(x) = 0 between low and high by bisection, or None if it doesn't cross zero.

    gap must move one way only (up or down) over the range, which holds for each of the
    reverse DCF variables below. Works whether value rises or falls with x.
    """
    gap_low, gap_high = gap(low), gap(high)
    if gap_low == 0:
        return low
    if gap_high == 0:
        return high
    if (gap_low > 0) == (gap_high > 0):
        return None  # the price is outside what this range can produce
    for _ in range(iterations):
        middle = (low + high) / 2
        gap_middle = gap(middle)
        if (gap_middle > 0) == (gap_low > 0):
            low, gap_low = middle, gap_middle
        else:
            high = middle
    return (low + high) / 2


# Search ranges for the reverse DCF. The return on new capital and WACC must stay above
# terminal growth, so their searches start just above it.
IMPLIED_GROWTH_RANGE = (-0.5, 1.0)
IMPLIED_MARGIN_RANGE = (-0.5, 0.95)
IMPLIED_ROIC_MAX = 10.0   # 1,000%: close to the limit where growth needs no reinvestment
IMPLIED_WACC_MAX = 0.30
ABOVE_GROWTH = 1e-4


def beta_for_wacc(wacc, risk_free_rate, equity_risk_premium, after_tax_cost_of_debt, debt_weight):
    """Invert calculate_wacc(): the beta that gives this WACC, with the other inputs fixed.

    The weights stay at market values, since the share price (and so the equity value) is given.
    """
    cost_of_equity = (wacc - debt_weight * after_tax_cost_of_debt) / (1 - debt_weight)
    return (cost_of_equity - risk_free_rate) / equity_risk_premium


def reverse_dcf(inputs, price, variable, roic_follows_wacc=False, capital=None):
    """Reverse DCF for one variable, with every other assumption as given.

    variable: "growth" (constant yearly revenue growth over the forecast), "margin" (target
    EBIT margin), "roic" (return on new capital after the forecast), "wacc" or "beta".
    roic_follows_wacc: for "wacc" and "beta", move the return on new capital with WACC, for
    when terminal_roic defaulted to WACC (as in the sensitivity table).
    capital: for "beta", the other WACC inputs as keyword arguments of beta_for_wacc()
    (risk_free_rate, equity_risk_premium, after_tax_cost_of_debt, debt_weight). Beta only
    moves WACC, so it is solved as a WACC and converted; the range is the WACC range in beta.
    Returns a dict: implied (None if the price can't be reached in the range searched), low and
    high (the range), and value_at_low / value_at_high (value per share at each end), which
    show which way the price falls outside the range.
    """
    if variable == "beta":
        if capital is None:
            raise ValueError("the beta reverse DCF needs the other WACC inputs (capital)")
        result = reverse_dcf(inputs, price, "wacc", roic_follows_wacc)
        to_beta = lambda wacc: beta_for_wacc(wacc, **capital)
        return {
            **result,
            "implied": None if result["implied"] is None else to_beta(result["implied"]),
            "low": to_beta(result["low"]),
            "high": to_beta(result["high"]),
        }

    years = len(inputs.growth_rates)
    floor = inputs.terminal_growth + ABOVE_GROWTH
    if variable == "growth":
        (low, high), change = IMPLIED_GROWTH_RANGE, lambda x: {"growth_rates": [x] * years}
    elif variable == "margin":
        (low, high), change = IMPLIED_MARGIN_RANGE, lambda x: {"ebit_margin_target": x}
    elif variable == "roic":
        low, high = max(inputs.terminal_growth, 0.0) + ABOVE_GROWTH, IMPLIED_ROIC_MAX
        change = lambda x: {"terminal_roic": x}
    elif variable == "wacc":
        low, high = floor, IMPLIED_WACC_MAX
        change = ((lambda x: {"wacc": x, "terminal_roic": x}) if roic_follows_wacc
                  else (lambda x: {"wacc": x}))
    else:
        raise ValueError(f"unknown reverse DCF variable: {variable}")

    def per_share(x):
        return value(replace(inputs, **change(x)))["per_share"]

    return {
        "implied": solve_for_price(lambda x: per_share(x) - price, low, high),
        "low": low,
        "high": high,
        "value_at_low": per_share(low),
        "value_at_high": per_share(high),
    }


def implied_growth(inputs, price):
    """Reverse DCF: the constant yearly revenue growth that makes value per share equal the price.

    Margins, reinvestment and the terminal value keep their assumed values.
    Returns None if the answer is outside IMPLIED_GROWTH_RANGE.
    """
    return reverse_dcf(inputs, price, "growth")["implied"]


def implied_margin(inputs, price):
    """Reverse DCF: the target EBIT margin (reached in the final forecast year) that justifies the price."""
    return reverse_dcf(inputs, price, "margin")["implied"]


def implied_terminal_roic(inputs, price):
    """Reverse DCF: the return on new capital after the forecast that justifies the price."""
    return reverse_dcf(inputs, price, "roic")["implied"]


def implied_wacc(inputs, price, roic_follows_wacc=False):
    """Reverse DCF: the discount rate that makes value per share equal the price."""
    return reverse_dcf(inputs, price, "wacc", roic_follows_wacc)["implied"]


def growth_margin_grid(inputs, growth_rates, margins):
    """Value per share for constant yearly revenue growth (columns) and target EBIT margin (rows).

    Growth is constant over the forecast, as in implied_growth(); everything else is as assumed.
    """
    years = len(inputs.growth_rates)
    table = {
        margin: {
            growth: value(replace(inputs, growth_rates=[growth] * years,
                                  ebit_margin_target=margin))["per_share"]
            for growth in growth_rates
        }
        for margin in margins
    }
    return pd.DataFrame.from_dict(table, orient="index")


def calculate_wacc(risk_free_rate, beta, equity_risk_premium, pretax_cost_of_debt,
                   tax_rate, equity_value, debt):
    """Weighted average cost of capital, using market values for the weights."""
    cost_of_equity = risk_free_rate + beta * equity_risk_premium  # CAPM
    after_tax_cost_of_debt = pretax_cost_of_debt * (1 - tax_rate)
    debt_weight = debt / (equity_value + debt)
    return {
        "cost_of_equity": cost_of_equity,
        "after_tax_cost_of_debt": after_tax_cost_of_debt,
        "debt_weight": debt_weight,
        "wacc": (1 - debt_weight) * cost_of_equity + debt_weight * after_tax_cost_of_debt,
    }


def historical_references(history, years=3):
    """Averages over the last few fiscal years, shown next to the assumptions as a guide."""
    recent = history.tail(years)
    revenue = recent["revenue"]
    latest = history.iloc[-1]
    returns = add_return_metrics(history)
    items, _ = balance_sheet_bridge(latest)
    debt = items["long_term_debt"] + items["short_term_debt"] + items["finance_lease_liabilities"]
    return {
        "ebit_margin": (recent["operating_income"] / revenue).mean(),
        "d_and_a_pct": (recent["d_and_a"] / revenue).mean(),
        "capex_pct": (recent["capex"] / revenue).mean(),
        "tax_rate": (recent["income_tax"] / recent["pretax_income"]).mean(),
        "rnd_pct": (recent["rnd"] / revenue).mean(),
        "roic": returns["roic"].iloc[-1],
        "roic_adjusted": returns["roic_adjusted"].iloc[-1],
        "roic_new": incremental_roic(returns, "nopat", "invested_capital", 5),
        "roic_new_adjusted": incremental_roic(
            returns, "nopat_adjusted", "invested_capital_adjusted", 5),
        "sales_to_capital_new": incremental_sales_to_capital(returns, "invested_capital", 5),
        "sales_to_capital_new_adjusted": incremental_sales_to_capital(
            returns, "invested_capital_adjusted", 5),
        # Backward-looking: reflects rates locked in when the debt was issued.
        "interest_rate": latest["interest_expense"] / debt if debt > 0 else math.nan,
    }


def sanity_checks(inputs, result, risk_free_rate, historical_tax_rate=None):
    """Warnings about assumptions that are allowed but worth a second look.

    historical_tax_rate: the 3-year average tax rate, passed only when the assumptions file
    left tax_rate out, so the model fell back on history.
    """
    warnings = []
    forecast = result["forecast"]
    if historical_tax_rate is not None and not tax_rate_is_plausible(historical_tax_rate):
        low, high = PLAUSIBLE_TAX_RANGE
        warnings.append(
            f"The 3-year historical tax rate ({historical_tax_rate:.1%}) is outside {low:.0%}-{high:.0%}, "
            f"probably distorted by losses or one-off items, so the {MARGINAL_TAX_RATE:.0%} marginal "
            "tax rate was used instead. Set tax_rate in the assumptions file to override."
        )
    if inputs.sales_to_capital is not None:
        if "net_capex_and_wc" in forecast and (forecast["net_capex_and_wc"] < 0).any():
            warnings.append(
                "Sales-to-capital implies less reinvestment than net R&D alone in some years, "
                "so capex would have to fall below D&A. Consider a lower sales_to_capital."
            )
    else:
        # Checked year by year, since capex can fade toward capex_pct_terminal.
        short = forecast[(forecast["capex"] < forecast["d_and_a"]) & (forecast["growth"] > 0)]
        if not short.empty:
            years = short.index[0] if len(short) == 1 else f"{short.index[0]}-{short.index[-1]}"
            lowest = (short["capex"] / short["revenue"]).min()
            warnings.append(
                f"In {years} revenue grows but capex (as low as {lowest:.1%} of revenue) is below "
                f"D&A ({inputs.d_and_a_pct:.1%}), so the asset base shrinks while revenue grows. "
                "Reinvestment may be too low to support the growth."
            )
    if inputs.terminal_roic > inputs.wacc:
        warnings.append(
            f"Return on new capital ({inputs.terminal_roic:.0%}) stays above WACC ({inputs.wacc:.1%}) "
            "forever, which assumes a lasting competitive advantage. Many valuations let it fade "
            "toward WACC; make sure the source explains why it doesn't here."
        )
    if inputs.terminal_growth > risk_free_rate:
        warnings.append(
            f"Terminal growth ({inputs.terminal_growth:.2%}) is above the risk-free rate "
            f"({risk_free_rate:.2%}). Few companies can outgrow the economy forever."
        )
    if result["terminal_share"] > 0.85:
        warnings.append(
            f"The terminal value is {result['terminal_share']:.0%} of enterprise value, "
            "so the result depends heavily on the terminal assumptions."
        )
    return warnings
