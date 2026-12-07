"""Unit tests for the return on invested capital calculations in metrics.py."""
import math

import pandas as pd

from metrics import (add_return_metrics, capitalized_rnd, incremental_roic, invested_capital,
                     rnd_coverage)
from sec_data import METRIC_TAGS


def make_df(periods, **columns):
    """Build a table shaped like load_financials() output, with every metric column."""
    df = pd.DataFrame(columns, index=pd.to_datetime(periods))
    return df.reindex(columns=list(METRIC_TAGS))


def test_invested_capital_leaves_out_cash_and_debt():
    df = make_df(
        ["2025-12-31"],
        current_assets=[150.0], cash=[30.0], short_term_investments=[20.0],
        current_liabilities=[120.0], short_term_debt=[10.0], long_term_debt_current=[5.0],
        ppe_net=[40.0], goodwill=[8.0],
    )
    # Operating assets 100, operating liabilities 105: working capital -5.
    # -5 + PP&E 40 + goodwill 8 + intangibles 0 (not reported) = 43
    assert invested_capital(df).iloc[0] == 43.0


def test_capitalized_rnd_with_three_year_life():
    rnd = pd.Series([30.0, 60.0, 90.0])
    asset, amortization = capitalized_rnd(rnd, life=3)
    # Latest year: all of 90, 2/3 of 60, 1/3 of 30 is still on the books.
    assert math.isclose(asset.iloc[2], 90 + 40 + 10)
    assert pd.isna(asset.iloc[1])           # not enough history yet
    assert pd.isna(amortization.iloc[2])    # amortization needs 3 earlier years


def test_roic_uses_average_capital_and_skips_non_positive_capital():
    df = make_df(
        ["2024-12-31", "2025-12-31"],
        operating_income=[20.0, 30.0], income_tax=[5.0, 5.0], pretax_income=[20.0, 25.0],
        current_assets=[50.0, 50.0], current_liabilities=[40.0, 80.0], ppe_net=[90.0, 70.0],
    )
    result = add_return_metrics(df)
    # 2025: NOPAT 30 x (1 - 20%) = 24; capital 100 then 40, average 70.
    assert math.isclose(result["roic"].iloc[1], 24 / 70)
    assert pd.isna(result["roic"].iloc[0])  # no prior year to average with


def test_incremental_roic():
    df = pd.DataFrame({"nopat": [10.0, 12.0, 15.0], "capital": [100.0, 110.0, 125.0]})
    assert math.isclose(incremental_roic(df, "nopat", "capital", 2), 5 / 25)
    shrinking = pd.DataFrame({"nopat": [10.0, 15.0], "capital": [100.0, 90.0]})
    assert math.isnan(incremental_roic(shrinking, "nopat", "capital", 1))


def test_rnd_adjusted_nopat_adds_back_rnd_without_tax():
    df = make_df(
        ["2024-12-31", "2025-12-31"],
        operating_income=[20.0, 30.0], income_tax=[5.0, 5.0], pretax_income=[20.0, 25.0],
        rnd=[10.0, 14.0],
    )
    result = add_return_metrics(df, rnd_life=1)
    # NOPAT 24, plus this year's R&D 14, minus amortization 10 (last year's R&D, 1-year life).
    assert math.isclose(result["nopat_adjusted"].iloc[1], 28.0)


def test_incremental_sales_to_capital():
    from metrics import incremental_sales_to_capital
    df = pd.DataFrame({"revenue": [100.0, 130.0], "capital": [50.0, 70.0]})
    assert math.isclose(incremental_sales_to_capital(df, "capital", 1), 30 / 20)

def test_rnd_coverage_counts_earlier_years():
    rnd = pd.Series([1.0] * 7, index=pd.to_datetime([f"{y}-12-31" for y in range(2019, 2026)]))
    result = rnd_coverage(rnd, pd.Timestamp("2024-12-31"), life=5)
    assert result["years_before"] == 5 and result["gaps"] == 0 and result["enough"]
    assert not rnd_coverage(rnd, pd.Timestamp("2023-12-31"), life=5)["enough"]  # only 4 earlier


def test_rnd_coverage_flags_a_missing_year():
    years = [2017, 2018, 2019, 2021, 2022, 2023, 2024]  # 2020 missing
    rnd = pd.Series([1.0] * len(years), index=pd.to_datetime([f"{y}-12-31" for y in years]))
    result = rnd_coverage(rnd, pd.Timestamp("2024-12-31"), life=5)
    assert result["gaps"] == 1 and not result["enough"]


# ---------- Financing-side invested capital ----------

def make_balance_sheet(**changes):
    columns = dict(
        long_term_debt=[50.0], short_term_debt=[5.0], finance_lease_liabilities=[10.0],
        total_equity=[100.0], minority_interest=[2.0],
        cash=[20.0], short_term_investments=[15.0], long_term_investments=[25.0],
    )
    columns.update(changes)
    return make_df(["2025-12-31"], **columns)


def test_financing_invested_capital_is_debt_plus_equity_minus_cash():
    from metrics import financing_invested_capital
    result = financing_invested_capital(make_balance_sheet()).iloc[0]
    assert result["debt"] == 65.0                  # 50 + 5 + 10
    assert result["equity"] == 102.0               # 100 + 2 minority interest
    assert result["cash_and_securities"] == 60.0   # 20 + 15 + 25
    assert result["invested_capital"] == 107.0


def test_financing_view_uses_the_same_debt_and_cash_as_the_ev_bridge():
    from metrics import balance_sheet_bridge, financing_invested_capital
    df = make_balance_sheet(long_term_debt=[math.nan], long_term_debt_noncurrent=[40.0],
                            long_term_debt_current=[8.0])
    financing = financing_invested_capital(df).iloc[0]
    items, _ = balance_sheet_bridge(df.iloc[0])
    bridge_debt = items["long_term_debt"] + items["short_term_debt"] + items["finance_lease_liabilities"]
    assert financing["debt"] == bridge_debt == 63.0
    assert financing["cash_and_securities"] == -(items["cash"] + items["investments"])


def test_financing_roic_uses_average_capital_and_needs_equity():
    df = make_df(
        ["2024-12-31", "2025-12-31", "2026-12-31"],
        operating_income=[20.0, 30.0, 30.0], income_tax=[5.0, 5.0, 5.0], pretax_income=[20.0, 25.0, 25.0],
        long_term_debt=[40.0, 60.0, 60.0], total_equity=[100.0, 140.0, math.nan], cash=[40.0, 50.0, 50.0],
    )
    result = add_return_metrics(df)
    # 2025: NOPAT 30 x (1 - 0.2) = 24, on the average of 100 and 150.
    assert math.isclose(result["roic_financing"].iloc[1], 24 / 125)
    assert pd.isna(result["roic_financing"].iloc[0])  # no prior year
    assert pd.isna(result["roic_financing"].iloc[2])  # equity not reported


def test_financing_roic_is_empty_when_average_capital_is_not_positive():
    df = make_df(
        ["2024-12-31", "2025-12-31"],
        operating_income=[20.0, 30.0], income_tax=[5.0, 5.0], pretax_income=[20.0, 25.0],
        total_equity=[10.0, 10.0], cash=[50.0, 50.0],
    )
    assert pd.isna(add_return_metrics(df)["roic_financing"].iloc[1])
