"""Run a DCF for one company using its assumptions file.

Usage: python run_dcf.py AAPL
       python run_dcf.py AAPL assumptions/aapl_bull.toml

Reads assumptions/aapl.toml (the name is matched regardless of case) unless another file
is given. Needs internet for the risk-free rate,
credit spread and beta, unless they are set in the assumptions file.
"""
import math
import sys
import textwrap
import tomllib
from pathlib import Path

import pandas as pd

import db
import market_data
from assumption_files import ASSUMPTIONS_DIR, find_assumptions, template_path

from dcf import (IMPLIED_GROWTH_RANGE, IMPLIED_MARGIN_RANGE, MARGINAL_TAX_RATE, DCFInputs,
                 calculate_wacc, fallback_tax_rate, growth_margin_grid, growth_path,
                 historical_references, reverse_dcf, sanity_checks, sensitivity, synthetic_rating,
                 validate_assumptions, value)
from metrics import (NON_OPERATING_LABELS, add_derived_metrics, balance_sheet_bridge, is_financial,
                     non_operating_investments)
from sec_data import METRIC_TAGS


def pct(rate):
    return "n/a" if math.isnan(rate) else f"{rate:.1%}"


def num(value):
    return "n/a" if math.isnan(value) else f"{value:.2f}"


def print_note(text, indent=15):
    """Print a source note indented under its label, wrapping long lines.

    Notes can be one line or several (written with triple quotes in the TOML file).
    """
    for line in text.strip().splitlines():
        print(textwrap.fill(line, width=110, initial_indent=" " * indent,
                            subsequent_indent=" " * indent))


def use_or_fetch(assumed, fetch, label, path):
    """Use the value set in the assumptions file, or fetch it. Stop with a clear message on failure."""
    if assumed is not None:
        return assumed, "set in assumptions file"
    try:
        return fetch()
    except Exception as error:
        sys.exit(f"Could not fetch {label} ({error}). Set it in {path} instead.")


def use_or_history(assumed, historical, key, path):
    """Use the value set in the assumptions file, or the 3-year historical average."""
    if assumed is not None:
        return assumed, "set in assumptions file"
    if math.isnan(historical):
        sys.exit(f"Not enough history to estimate {key}. Set it in {path} instead.")
    return historical, "3-year historical average"


def grid_axis(center, others, pad, steps, max_count=9):
    """Points center + k x step covering the other values (plus pad), with at most max_count points."""
    points = [center, *[x for x in others if x is not None]]
    for step in steps:
        low = math.floor((min(points) - pad - center) / step)
        high = math.ceil((max(points) + pad - center) / step)
        if high - low + 1 <= max_count:
            break
    return [center + k * step for k in range(low, high + 1)]


# ---------- Load assumptions and data ----------
ticker = sys.argv[1].upper() if len(sys.argv) > 1 else "AAPL"
# An optional second argument picks another assumptions file, e.g. a bull case.
if len(sys.argv) > 2:
    path = Path(sys.argv[2])
    if not path.exists():
        sys.exit(f"No assumptions file at {path}.")
else:
    try:
        path = find_assumptions(ticker)
    except ValueError as error:
        sys.exit(f"Can't choose an assumptions file for {ticker}: {error}")
    if path is None:
        sys.exit(f"No assumptions for {ticker}. Copy {template_path()} to "
                 f"{ASSUMPTIONS_DIR / (ticker.lower() + '.toml')} and fill it in.")
try:
    with open(path, "rb") as file:
        a = tomllib.load(file)
except tomllib.TOMLDecodeError as error:
    sys.exit(f"Could not read {path}: {error}")
try:
    validate_assumptions(a)
except ValueError as error:
    sys.exit(str(error))

history = add_derived_metrics(db.load_financials(ticker))
company = db.load_company(ticker)
if is_financial(company["sic"]):
    sys.exit("A free cash flow DCF doesn't apply to financial companies like banks and insurers.")
price = db.load_latest_price(ticker)
shares = db.load_latest(ticker, "shares_outstanding")
if price is None or shares is None:
    sys.exit("No share price or share count stored yet. Run update_data.py first.")

latest = history.iloc[-1]
growth, ops, rates = a["growth"], a["operations"], a["discount_rate"]
ref = historical_references(history)

# ---------- Operating assumptions left out of the file: use history ----------
tax_rate, tax_source = use_or_history(ops.get("tax_rate"), ref["tax_rate"], "tax_rate", path)
historical_tax_rate = None  # set only when the tax rate comes from history
if "tax_rate" not in ops:
    historical_tax_rate = tax_rate
    tax_rate = fallback_tax_rate(historical_tax_rate)
    if tax_rate != historical_tax_rate:
        tax_source = (f"{MARGINAL_TAX_RATE:.0%} marginal rate, because the 3-year historical "
                      f"average ({historical_tax_rate:.1%}) is outside 0%-40%")
d_and_a_pct, d_and_a_source = use_or_history(
    ops.get("d_and_a_pct_revenue"), ref["d_and_a_pct"], "d_and_a_pct_revenue", path)
if "sales_to_capital" in ops:
    capex_pct = 0.0  # not used: reinvestment comes from sales-to-capital
else:
    capex_pct, capex_source = use_or_history(
        ops.get("capex_pct_revenue"), ref["capex_pct"], "capex_pct_revenue", path)
capex_pct_terminal = ops.get("capex_pct_revenue_terminal")  # None: capex stays at capex_pct

# ---------- Discount rate ----------
risk_free, risk_free_source = use_or_fetch(
    rates.get("risk_free_rate"), market_data.get_risk_free_rate, "the risk-free rate", path)
beta, beta_source = use_or_fetch(
    rates.get("beta"), lambda: market_data.get_beta(ticker), "beta", path)
rating_detail = None  # printed above the cost of debt when a rating is used
if "pretax_cost_of_debt" in rates:
    cost_of_debt, debt_source = rates["pretax_cost_of_debt"], "set in assumptions file"
else:
    if "credit_rating" in rates:
        rating, rating_source = rates["credit_rating"], "set in assumptions file"
    else:
        # Synthetic rating from the latest year's interest coverage (Damodaran's table).
        try:
            rating, coverage = synthetic_rating(latest["operating_income"],
                                                latest.get("interest_expense", math.nan))
        except ValueError as error:
            tags = ", ".join(METRIC_TAGS["interest_expense"])
            sys.exit(f"Can't derive a synthetic credit rating: {error} (tags tried: {tags}). "
                     f"Set credit_rating (or pretax_cost_of_debt) in [discount_rate] in {path}.")
        if math.isinf(coverage):
            rating_source = "synthetic: interest expense is zero, so rated AAA"
        else:
            rating_source = (f"synthetic: interest coverage {coverage:.1f}x "
                             "(EBIT / interest expense, Damodaran's table)")
    try:
        bucket = market_data.rating_bucket(rating)
    except ValueError as error:
        sys.exit(f"Credit rating {rating} ({rating_source}): {error}. "
                 f"Set pretax_cost_of_debt in {path} instead.")
    rating_detail = f"{rating_source}; FRED spread bucket {bucket}"
    spread, spread_source = use_or_fetch(
        None, lambda: market_data.get_credit_spread(rating), "the credit spread", path)
    cost_of_debt = risk_free + spread
    debt_source = f"risk-free rate + {bucket} spread of {spread:.2%} ({spread_source})"

items, missing = balance_sheet_bridge(latest)
# Non-operating investments: shown at book value, added to equity value only if set in the file.
balance = a.get("balance_sheet", {})
non_operating_book = non_operating_investments(latest)
non_operating_value = balance.get("non_operating_investments_value")  # USD billions, or None
non_operating_added = 0.0 if non_operating_value is None else non_operating_value * 1e9
debt = items["long_term_debt"] + items["short_term_debt"] + items["finance_lease_liabilities"]
market_cap = price["close"] * shares["value"]
w = calculate_wacc(risk_free, beta, rates["equity_risk_premium"], cost_of_debt,
                   tax_rate, market_cap, debt)

# ---------- Terminal assumptions left out of the file ----------
if "terminal" in growth:
    terminal_growth, terminal_source = growth["terminal"], "set in assumptions file"
else:
    terminal_growth = risk_free
    terminal_source = "equal to the risk-free rate (long-run growth in line with the economy)"
if "terminal_roic" in growth:
    terminal_roic, roic_source = growth["terminal_roic"], "set in assumptions file"
else:
    terminal_roic = w["wacc"]
    roic_source = "equal to WACC (no lasting excess returns on new capital)"

# ---------- Run the model ----------
rnd_pct = ops.get("rnd_pct_revenue")  # None means R&D is expensed, not capitalized
rnd_life = ops.get("rnd_life", 5)
rnd_history = tuple(history["rnd"].dropna().tail(rnd_life))
if rnd_pct is not None and len(rnd_history) < rnd_life:
    sys.exit(f"Capitalizing R&D over {rnd_life} years needs {rnd_life} years of R&D history, "
             f"but only {len(rnd_history)} were found. Lower rnd_life or remove rnd_pct_revenue.")
basis = "R&D capitalized" if rnd_pct is not None else "R&D expensed"

inputs = DCFInputs(
    base_revenue=latest["revenue"],
    base_margin=latest["operating_margin"],
    base_year_end=history.index[-1],
    growth_rates=growth_path(growth["near_term"], terminal_growth, a["horizon_years"]),
    ebit_margin_target=ops["ebit_margin_target"],
    tax_rate=tax_rate,
    d_and_a_pct=d_and_a_pct,
    capex_pct=capex_pct,
    nwc_pct=ops.get("nwc_pct_revenue_change", 0.0),
    wacc=w["wacc"],
    terminal_growth=terminal_growth,
    terminal_roic=terminal_roic,
    valuation_date=pd.Timestamp(price["date"]),
    net_claims=sum(items.values()) - non_operating_added,
    shares=shares["value"],
    rnd_pct=rnd_pct,
    rnd_life=rnd_life,
    rnd_history=rnd_history,
    sales_to_capital=ops.get("sales_to_capital"),
    capex_pct_terminal=capex_pct_terminal,
)
try:
    result = value(inputs)
except ValueError as error:
    sys.exit(str(error))

# ---------- Print ----------
print(f"{company['name']}: DCF valuation")
print(f"Valuation date {price['date']}, price {price['close']:.2f} USD. Amounts in USD billions.\n")

print(f"Assumptions ({path})")
print(f"  Horizon      {a['horizon_years']} years. {a.get('horizon_source', '')}")
print(f"  Growth       near term {', '.join(pct(g) for g in growth['near_term'])}; "
      f"terminal {pct(terminal_growth)}, return on new capital {pct(terminal_roic)} ({basis})")
print(f"               Terminal growth {pct(terminal_growth)}: {terminal_source}")
print(f"               Return on new capital {pct(terminal_roic)}: {roic_source}")
print_note(growth.get("source", ""))
if "sales_to_capital" in ops:
    reinvestment_text = (f"reinvestment = extra revenue / {ops['sales_to_capital']:.2f} "
                         f"(sales-to-capital, {basis})")
else:
    reinvestment_text = (f"capex {pct(capex_pct)} of revenue, working capital "
                         f"{pct(ops['nwc_pct_revenue_change'])} of revenue increase")
print(f"  Operations   EBIT margin to {pct(ops['ebit_margin_target'])}, tax {pct(tax_rate)}, "
      f"D&A {pct(d_and_a_pct)}, {reinvestment_text}")
print(f"               Tax rate {pct(tax_rate)}: {tax_source}")
print(f"               D&A {pct(d_and_a_pct)} of revenue: {d_and_a_source}")
if "sales_to_capital" not in ops:
    print(f"               Capex {pct(capex_pct)} of revenue: {capex_source}")
    if capex_pct_terminal is None:
        print("               Capex held at that level (set capex_pct_revenue_terminal to fade it)")
    else:
        print(f"               Capex moving in a straight line to {pct(capex_pct_terminal)} of revenue "
              f"by {result['forecast'].index[-1]}: set in assumptions file")
if rnd_pct is not None:
    print(f"               R&D {pct(rnd_pct)} of revenue, capitalized over {rnd_life} years")
else:
    print("               R&D expensed (add rnd_pct_revenue to capitalize it)")
print_note(ops.get("source", ""))
print(f"  Last 3 years EBIT margin {pct(ref['ebit_margin'])}, D&A {pct(ref['d_and_a_pct'])}, "
      f"capex {pct(ref['capex_pct'])}, tax rate {pct(ref['tax_rate'])}, R&D {pct(ref['rnd_pct'])}")
print(f"  ROIC         last year {pct(ref['roic'])} as reported, {pct(ref['roic_adjusted'])} R&D capitalized; "
      f"on new capital over 5 years {pct(ref['roic_new'])} / {pct(ref['roic_new_adjusted'])}")
print(f"  Sales-to-capital on new capital over 5 years {num(ref['sales_to_capital_new'])} as reported, "
      f"{num(ref['sales_to_capital_new_adjusted'])} R&D capitalized\n")

print("Discount rate")
print(f"  Risk-free rate         {pct(risk_free):>6}   {risk_free_source}")
print(f"  Beta                   {beta:>6.2f}   {beta_source}")
print(f"  Equity risk premium    {pct(rates['equity_risk_premium']):>6}")
print_note(rates.get("source", ""), indent=4)
print(f"  Cost of equity         {pct(w['cost_of_equity']):>6}")
if rating_detail is not None:
    print(f"  Credit rating          {rating:>6}   {rating_detail}")
print(f"  Pre-tax cost of debt   {pct(cost_of_debt):>6}   {debt_source}")
print(f"                                  historical interest rate: {pct(ref['interest_rate'])}")
print(f"  Debt weight            {pct(w['debt_weight']):>6}")
print(f"  WACC                   {pct(w['wacc']):>6}\n")

f = result["forecast"]
rows = {
    "revenue": f["revenue"] / 1e9,
    "growth (%)": f["growth"] * 100,
    "EBIT margin (%)": f["ebit_margin"] * 100,
    "NOPAT": f["nopat"] / 1e9,
}
if rnd_pct is not None:
    rows["+ R&D"] = f["rnd"] / 1e9
    rows["- R&D amortization"] = f["rnd_amortization"] / 1e9
    rows["= NOPAT, R&D capitalized"] = f["nopat_adjusted"] / 1e9
if inputs.sales_to_capital is None:
    rows["+ D&A"] = f["d_and_a"] / 1e9
    rows["- capex"] = f["capex"] / 1e9
    rows["- working capital"] = f["nwc_change"] / 1e9
    rows["= FCFF"] = f["fcff"] / 1e9
    rows[f"reinvestment ({basis})"] = f["reinvestment"] / 1e9
else:
    rows[f"- reinvestment ({basis})"] = f["reinvestment"] / 1e9
    rows["= FCFF"] = f["fcff"] / 1e9
    if rnd_pct is not None:
        rows["  of which net R&D"] = (f["rnd"] - f["rnd_amortization"]) / 1e9
        rows["  of which capex beyond D&A and working capital"] = f["net_capex_and_wc"] / 1e9
rows["return on new capital (%)"] = f["implied_roic"] * 100
table = pd.DataFrame(rows).T
# Format as text so each row can have its own number of decimals.
text = table.map(lambda x: "n/a" if pd.isna(x) else f"{x:,.1f}")
text.loc["discount factor"] = [f"{x:.3f}" for x in f["discount_factor"]]
print("Forecast")
print(text.to_string())

debt_like = sum(v for v in items.values() if v > 0)
cash_like = -sum(v for v in items.values() if v < 0)
upside = result["per_share"] / price["close"] - 1
print("\nValuation")
print(f"  PV of forecast cash flows   {result['pv_forecast'] / 1e9:>10,.1f}")
print(f"  PV of terminal value        {result['pv_terminal'] / 1e9:>10,.1f}"
      f"   ({result['terminal_share']:.0%} of enterprise value)")
print(f"  = Enterprise value          {result['enterprise_value'] / 1e9:>10,.1f}")
print(f"  - Debt, leases, minority    {debt_like / 1e9:>10,.1f}")
print(f"  + Cash and securities       {cash_like / 1e9:>10,.1f}")
if non_operating_value is not None:
    print(f"  + Non-operating investments {non_operating_added / 1e9:>10,.1f}   set in assumptions file")
print(f"  = Equity value              {result['equity_value'] / 1e9:>10,.1f}")
if non_operating_value is None:
    print("\n  Non-operating investments (book value, not included in equity value)")
else:
    print("\n  Non-operating investments (book value, for reference)")
for name, book in non_operating_book.items():
    print(f"    {NON_OPERATING_LABELS[name]:<30}{'not reported' if math.isnan(book) else f'{book / 1e9:,.1f}':>12}")
if non_operating_value is None:
    print("    Not added to equity value (set non_operating_investments_value in [balance_sheet] to add them).")
else:
    print(f"    Added instead: {non_operating_value:,.1f}, set in assumptions file.")
    print_note(balance.get("source", ""), indent=4)
print(f"\n  Value per share   {result['per_share']:.2f} USD vs price {price['close']:.2f} USD"
      f"  ({upside:+.1%})")
print(f"  Implied terminal EV/EBITDA   {result['implied_exit_multiple']:.1f}x")
print(f"  Share of NOPAT reinvested     final forecast year {pct(result['final_year_reinvestment_rate'])}, "
      f"terminal {pct(result['terminal_reinvestment_rate'])} ({basis})")

roic_follows_wacc = "terminal_roic" not in growth  # it defaulted to WACC
grid = sensitivity(inputs, roic_follows_wacc=roic_follows_wacc)
grid.index = [f"WACC {w_:.1%}" for w_ in grid.index]
grid.columns = [f"g {g_:.1%}" for g_ in grid.columns]
print("\nSensitivity: value per share (USD), WACC down the side, terminal growth across")
print(grid.map(lambda x: "n/a" if math.isnan(x) else f"{x:,.0f}").to_string())
if roic_follows_wacc:
    print("  Return on new capital equals each row's WACC (terminal_roic not set, so it defaults to WACC).")
else:
    print(f"  Return on new capital fixed at {pct(terminal_roic)} in every row (set in assumptions file).")

# ---------- Reverse DCF: what the price implies, one assumption at a time ----------
target = price["close"]
years = a["horizon_years"]
assumed_growth = sum(inputs.growth_rates) / len(inputs.growth_rates)
reverse = {
    "growth": reverse_dcf(inputs, target, "growth"),
    "margin": reverse_dcf(inputs, target, "margin"),
    "roic": reverse_dcf(inputs, target, "roic"),
    "wacc": reverse_dcf(inputs, target, "wacc", roic_follows_wacc),
    # Beta moves only the cost of equity; the risk-free rate, ERP, cost of debt and market
    # weights stay as used above.
    "beta": reverse_dcf(inputs, target, "beta", roic_follows_wacc, capital={
        "risk_free_rate": risk_free,
        "equity_risk_premium": rates["equity_risk_premium"],
        "after_tax_cost_of_debt": w["after_tax_cost_of_debt"],
        "debt_weight": w["debt_weight"],
    }),
}
implied = {key: r["implied"] for key, r in reverse.items()}
rows = [
    ("growth", f"Revenue growth, constant for {years} years",
     f"assumed path averages {pct(assumed_growth)}"),
    ("margin", "Target EBIT margin", f"assumed {pct(inputs.ebit_margin_target)}"),
    ("roic", "Return on new capital, terminal",
     f"assumed {pct(terminal_roic)} ({basis}), {roic_source}"),
    ("wacc", "WACC", f"assumed {pct(w['wacc'])}"
     + ("; return on new capital moves with it" if roic_follows_wacc else "")),
    ("beta", "Beta", f"assumed {beta:.2f}: {beta_source}"),
]
range_labels = {"roic": "just above terminal growth", "wacc": "just above terminal growth"}
number = {"beta": lambda x: f"{x:.2f}"}  # every other variable is a rate
print(f"\nReverse DCF: what a price of {target:.2f} USD implies, changing one assumption at a time")
print("  (everything else as in the assumptions file)")
for key, label, assumed_text in rows:
    r = reverse[key]
    if r["implied"] is not None:
        print(f"  {label:<38}{number.get(key, pct)(r['implied']):>7}   {assumed_text}")
        continue
    if key == "beta":
        searched = f"{r['low']:.2f} to {r['high']:.2f}"
    else:
        searched = f"{range_labels.get(key, f'{r["low"]:.0%}')} to {r['high']:,.0%}"
    side = "above" if max(r["value_at_low"], r["value_at_high"]) < target else "below"
    print(f"  {label:<38}{'none':>7}   the price is {side} every value from {searched}; {assumed_text}")

# Growth columns on whole percents, margin rows centred on the assumed target.
growth_axis = [g for g in grid_axis(round(assumed_growth, 2), [implied["growth"]], 0.03,
                                    (0.01, 0.02, 0.025, 0.05, 0.10))
               if IMPLIED_GROWTH_RANGE[0] <= g <= IMPLIED_GROWTH_RANGE[1]]
margin_axis = [m for m in grid_axis(inputs.ebit_margin_target, [implied["margin"]], 0.05,
                                    (0.025, 0.05, 0.10))
               if IMPLIED_MARGIN_RANGE[0] <= m <= IMPLIED_MARGIN_RANGE[1]]
grid = growth_margin_grid(inputs, growth_axis, margin_axis)
cells = grid.map(lambda x: "n/a" if math.isnan(x) else f"{x:,.0f}" + ("*" if x >= target else " "))
cells.index = [f"margin {m:.1%}" + (" (file)" if math.isclose(m, inputs.ebit_margin_target) else "")
               for m in grid.index]
cells.columns = [f"g {g:.0%}" if math.isclose(g * 100, round(g * 100)) else f"g {g:.1%}"
                 for g in grid.columns]
print("\nValue per share (USD): constant revenue growth across, target EBIT margin down the side")
print(cells.to_string())
print(f"  * at or above the price of {target:.2f} USD. Growth is constant over the forecast, as in the")
print(f"    reverse DCF (the assumed path averages {pct(assumed_growth)}); everything else as in the file.")

warnings = sanity_checks(inputs, result, risk_free, historical_tax_rate)
if missing:
    warnings.append(f"No balance sheet data found, counted as 0: {', '.join(missing)}")
if warnings:
    print("\nChecks")
    for warning in warnings:
        print(f"  - {warning}")