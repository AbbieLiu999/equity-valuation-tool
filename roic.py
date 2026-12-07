"""Show a company's return on invested capital, as reported and with R&D treated as investment.

Usage: python roic.py AAPL
       python roic.py MSFT --history              # year-by-year detail for the last 3 fiscal years
       python roic.py MSFT --history --years 5 --rnd-life 3

Useful for setting terminal_roic in the DCF assumptions.
"""
import argparse
import math
import sys

import pandas as pd

import db
from metrics import (add_derived_metrics, add_return_metrics, incremental_roic,
                     incremental_sales_to_capital, is_financial, rnd_coverage)


def pct(rate):
    return "n/a" if math.isnan(rate) else f"{rate:.1%}"


def billions(series):
    return (series / 1e9).map(lambda x: "n/a" if pd.isna(x) else f"{x:,.1f}")


def percents(series):
    return (series * 100).map(lambda x: "n/a" if pd.isna(x) else f"{x:.1f}%")


def print_history(history, years, life):
    """Year-by-year NOPAT, invested capital and ROIC, as reported and with R&D capitalized."""
    recent = history.tail(years)
    table = pd.DataFrame({
        "NOPAT": billions(recent["nopat"]),
        "Invested capital (year end)": billions(recent["invested_capital"]),
        "  of which goodwill and intangibles": billions(
            recent["goodwill"].fillna(0) + recent["intangibles"].fillna(0)),
        "ROIC, as reported": percents(recent["roic"]),
        "R&D": billions(recent["rnd"]),
        "R&D amortization": billions(recent["rnd_amortization"]),
        "Research asset (year end)": billions(recent["research_asset"]),
        "NOPAT, R&D capitalized": billions(recent["nopat_adjusted"]),
        "Invested capital, R&D capitalized (year end)": billions(recent["invested_capital_adjusted"]),
        "ROIC, R&D capitalized": percents(recent["roic_adjusted"]),
        "Debt, incl. finance leases (year end)": billions(recent["financing_debt"]),
        "Equity, incl. minority interest (year end)": billions(recent["financing_equity"]),
        "Cash and marketable securities (year end)": billions(recent["financing_cash_and_securities"]),
        "Invested capital, financing view (year end)": billions(recent["invested_capital_financing"]),
        "  financing minus operating": billions(
            recent["invested_capital_financing"] - recent["invested_capital"]),
        "ROIC, financing view": percents(recent["roic_financing"]),
    }).T
    table.columns = [period.strftime("%Y-%m-%d") for period in recent.index]
    print(table.to_string())

    first = recent.index[0]
    opening = history["invested_capital"].shift().loc[first]
    print("\nNotes")
    print("  Invested capital: operating working capital (excluding cash, securities and short-term")
    print("    debt) + net PP&E + goodwill + other intangibles. Goodwill and intangibles are included,")
    print("    so ROIC reflects what was paid for acquisitions; they count as 0 when not reported.")
    print("  ROIC divides NOPAT by the average of opening and closing invested capital (last year's")
    print("    and this year's year-end), and is n/a when that average isn't positive.")
    print(f"    Year-end invested capital before {first:%Y-%m-%d}: "
          f"{'n/a' if pd.isna(opening) else f'{opening / 1e9:,.1f}'}")
    print("  Financing view: debt (long-term, short-term, finance leases) + equity (incl. minority")
    print("    interest) - cash and marketable securities, the same definitions as the EV bridge.")
    print("    Same NOPAT and averaging as the as-reported ROIC. The gap to operating invested capital")
    print("    is what the operating view leaves out: operating lease assets, deferred taxes, other")
    print("    non-current assets and liabilities, and equity investments.")
    print("  NOPAT uses each year's effective tax rate. The R&D add-back isn't taxed, since R&D stays")
    print("    tax-deductible (Damodaran's approach).")

    coverage = rnd_coverage(history["rnd"], first, life)
    if coverage["first_reported"] is None:
        print("  R&D history: none reported, so the R&D-capitalized figures are n/a.")
        return
    status = "enough" if coverage["enough"] else "NOT enough: the R&D-capitalized figures may be n/a or misaligned"
    print(f"  R&D history ({life}-year life): reported since {coverage['first_reported']:%Y-%m-%d}, "
          f"{coverage['years_before']} years before {first:%Y-%m-%d}, {coverage['gaps']} gaps. "
          f"Amortization needs {life} earlier years and the research asset {life - 1}: {status}.")


parser = argparse.ArgumentParser(description="Return on invested capital, as reported and R&D-adjusted.")
parser.add_argument("ticker", nargs="?", default="AAPL")
parser.add_argument("--history", action="store_true",
                    help="show the year-by-year detail table instead of the summary")
parser.add_argument("--years", type=int, default=3, help="fiscal years in the --history table (default 3)")
parser.add_argument("--rnd-life", type=int, default=5,
                    help="years over which R&D is written off (default 5)")
args = parser.parse_args()
if args.years < 1 or args.rnd_life < 1:
    sys.exit("--years and --rnd-life must be at least 1.")

ticker = args.ticker.upper()
history = add_return_metrics(add_derived_metrics(db.load_financials(ticker)), rnd_life=args.rnd_life)
company = db.load_company(ticker)
if is_financial(company["sic"]):
    sys.exit("ROIC on operating capital doesn't apply to financial companies like banks.")

if args.history:
    print(f"{company['name']}: return on invested capital by fiscal year (USD billions)\n")
    print_history(history, args.years, args.rnd_life)
    sys.exit()

recent = history.tail(5)
amounts = (recent[["nopat", "invested_capital", "rnd", "research_asset",
                   "nopat_adjusted", "invested_capital_adjusted"]] / 1e9).round(1)
ratios = (recent[["roic", "roic_adjusted"]] * 100).round(1)

print(f"{company['name']}: return on invested capital (USD billions)\n")
print(amounts.T.to_string())
print("\nROIC (%), on average invested capital")
print(ratios.T.to_string(na_rep="n/a"))

print("\nReturn on new capital over the last 5 years (extra NOPAT / extra invested capital)")
print(f"  As reported    {pct(incremental_roic(history, 'nopat', 'invested_capital', 5))}")
print(f"  R&D-adjusted   {pct(incremental_roic(history, 'nopat_adjusted', 'invested_capital_adjusted', 5))}")
print("\nSales-to-capital over the last 5 years (extra revenue / extra invested capital)")
for label, column in (("As reported", "invested_capital"), ("R&D-adjusted", "invested_capital_adjusted")):
    ratio = incremental_sales_to_capital(history, column, 5)
    print(f"  {label:<14} {'n/a' if math.isnan(ratio) else f'{ratio:.2f}'}")
print("\n  n/a: not enough history, or invested capital didn't grow (the ratio is then meaningless).")
