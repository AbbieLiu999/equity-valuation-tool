# Equity Valuation Tool

A DCF valuation tool for US-listed companies, built on financial statements pulled directly from SEC EDGAR. Its core design: every assumption that can be taken from data or market consensus (the risk-free rate, beta, credit spreads, historical tax and capex ratios, a synthetic credit rating) is filled in automatically, and the output says where each value came from. Only the judgment calls, such as revenue growth, the target margin and the equity risk premium, are left for you to set, in a small assumptions file for each company.

I built this after working in equity investment, to automate the parts of company analysis I used to do by hand: pulling numbers out of 10-Ks, reconciling definitions across companies, building EV bridges and filling in the mechanical inputs of a DCF. Most of the interesting work turned out to be in the details: XBRL tags that change over the years, companies that report the same line item in different ways, and valuation definitions that have to stay consistent between the numerator and the denominator.

## Where each assumption comes from

Assumptions live in `assumptions/<ticker>.toml`. Anything you set in the file always wins; anything you leave out is filled in by one of the rules below, and `run_dcf.py` prints the source next to every value.

| Source type | Assumption | How it is set when left out |
|---|---|---|
| **Fetched (market data)** | Risk-free rate | 10-year Treasury yield from FRED |
| | Beta | Yahoo Finance 5-year monthly beta, Blume-adjusted (0.67 × raw + 0.33) |
| | Credit spread | ICE BofA corporate bond spread for the rating's bucket (AAA, AA, A, BBB) from FRED |
| | Share price, share count, balance sheet | Yahoo Finance; SEC filings (latest cover page and fiscal year-end balance sheet) |
| **Historical default** | `tax_rate` | 3-year average effective tax rate; a 25% marginal rate if that average is outside 0% to 40% |
| | `d_and_a_pct_revenue`, `capex_pct_revenue` | 3-year averages as a share of revenue |
| **Rule-derived** | `credit_rating` | Synthetic rating from interest coverage (EBIT / interest expense) using Damodaran's table for large non-financial companies. Zero interest expense gives AAA; missing interest expense stops the run and asks for a rating |
| | `terminal` (perpetual growth) | Equal to the risk-free rate |
| | `terminal_roic` (return on new capital after the forecast) | Equal to WACC, so growth after the forecast adds no value |
| | `capex_pct_revenue_terminal` | Not set: capex stays at its starting share of revenue. Set: capex moves in a straight line to it |
| **Your judgment** | `horizon_years`, `near_term` growth, `ebit_margin_target`, `equity_risk_premium` | Required |
| | Reinvestment: `sales_to_capital`, or `nwc_pct_revenue_change` | Required (one of the two). `roic.py` shows the historical figures to anchor on |
| | `rnd_pct_revenue`, `rnd_life` | Optional: set them to capitalize R&D, leave them out to expense it |
| | `non_operating_investments_value` | Optional: not set, equity-method and strategic investments add nothing (their book values are shown for reference) |

Every section of the file also has a `source` line for writing down why a number was chosen, and the output prints it under the values.

## Features

- **DCF.** Revenue growth fades in a straight line from near-term rates to terminal growth, and the EBIT margin moves to its target by the final year. Free cash flow to the firm is discounted at a CAPM-based WACC that uses market weights. The terminal value uses the value driver formula, NOPAT × (1 + g) × (1 − g / ROIC) / (WACC − g), so the reinvestment needed for growth is always tied to the return on new capital. Reinvestment can be set directly (capex and working capital) or linked to growth through sales-to-capital.
- **R&D capitalization.** As an option, R&D is treated as an investment amortized over `rnd_life` years (Damodaran's approach). This moves it out of operating costs into reinvestment, leaving free cash flow unchanged but showing the real return on capital for research-heavy companies.
- **ROIC history, operating and financing views.** `roic.py` shows ROIC as reported and with R&D capitalized, plus the return and sales-to-capital on new capital over five years, the reference figures for setting `terminal_roic` and `sales_to_capital`. `roic.py --history` breaks it down year by year and compares operating invested capital (working capital + PP&E + goodwill and intangibles) with the financing view (debt + equity − cash and securities), and shows the gap between them. It also checks that the R&D history is long enough and has no gaps.
- **Sensitivity analysis.** Value per share over a grid of WACC and terminal growth. When `terminal_roic` defaults to WACC, each row's return on new capital follows that row's WACC; when you set it, it stays fixed. A line under the table says which.
- **Reverse DCF.** What the current share price implies for five assumptions, each solved on its own with the others held at the file's values: constant revenue growth over the forecast, the target EBIT margin, the return on new capital after the forecast, WACC, and beta (WACC converted back through CAPM, with the risk-free rate, ERP, cost of debt and market weights unchanged). When no value in the searched range reaches the price, the output says whether the price is above or below every value in that range. A growth × margin table shows value per share for each combination and marks those at or above the price.
- **Sanity checks.** Warnings for assumptions that are allowed but worth a second look: return on new capital above WACC forever, terminal growth above the risk-free rate, a terminal value above 85% of enterprise value, capex below D&A while revenue grows, a historical tax rate outside 0% to 40%, and balance sheet items counted as 0 because they weren't reported.

## Example output

A shortened `run_dcf.py` run for Apple. Growth, margin and reinvestment come from `assumptions/aapl.toml`, with the reasoning for each in its `source` lines; the risk-free rate, beta and credit spread are fetched.

```
$ python run_dcf.py AAPL
Apple Inc.: DCF valuation
Valuation date 2026-12-07, price 346.69 USD. Amounts in USD billions.

Assumptions (assumptions/aapl.toml)
  Growth       near term 7.0%, 5.0%; terminal 5.2%, return on new capital 37.0% (R&D capitalized)
               Terminal growth 5.2%: set in assumptions file
               Return on new capital 37.0%: set in assumptions file
               Near-term growth: Consistent with growth guidance.
               ...
  Operations   EBIT margin to 33.0%, tax 16.0%, D&A 2.8%, reinvestment = extra revenue / 1.26 (sales-to-capital, R&D capitalized)
               R&D 9.5% of revenue, capitalized over 5 years
               Sales-to-capital: 1.26 on new capital over FY2021-26, R&D capitalized (roic.py).
  Last 3 years EBIT margin 32.2%, D&A 2.8%, capex 2.5%, tax rate 18.9%, R&D 8.6%

Discount rate
  Risk-free rate           5.1%   FRED 10-year Treasury yield, 2026-12-03
  Beta                     1.05   Blume-adjusted from raw beta 1.07 (yfinance, 5Y monthly)
  Equity risk premium      4.4%
    ERP: Damodaran implied ERP, November 2026.
  Cost of equity           9.7%
  Credit rating             AA+   set in assumptions file; FRED spread bucket AA
  Pre-tax cost of debt     5.8%   risk-free rate + AA spread of 0.68% (FRED ICE BofA AA spread, 2026-12-04)
  WACC                     9.6%

Valuation
  PV of forecast cash flows        562.6
  PV of terminal value           2,394.2   (81% of enterprise value)
  = Enterprise value             2,956.8
  - Debt, leases, minority          81.6
  + Cash and securities            136.9
  = Equity value                 3,012.2

  Value per share   207.28 USD vs price 346.69 USD  (-40.2%)

Sensitivity: value per share (USD), WACC down the side, terminal growth across
           g 4.2% g 4.7% g 5.2% g 5.7% g 6.2%
WACC 8.6%     219    240    266    301    351
WACC 9.6%     180    192    207    226    251
WACC 10.6%    152    161    170    182    196
  Return on new capital fixed at 37.0% in every row (set in assumptions file).

Reverse DCF: what a price of 346.69 USD implies, changing one assumption at a time    <-- read this first
  (everything else as in the assumptions file)
  Revenue growth, constant for 5 years    17.4%   assumed path averages 5.5%
  Target EBIT margin                      58.3%   assumed 33.0%
  Return on new capital, terminal          none   the price is above every value from just above terminal growth to 1,000%; ...
  WACC                                     7.8%   assumed 9.6%
  Beta                                     0.63   assumed 1.05: Blume-adjusted from raw beta 1.07 (yfinance, 5Y monthly)

Value per share (USD): constant revenue growth across, target EBIT margin down the side
                     g 0%  g 5% g 10% g 15% g 20% g 25%
margin 28.0%         140   176   220   272   334   408*
margin 33.0% (file)  161   203   253   314   385*  470*
margin 38.0%         183   230   287   355*  437*  533*
margin 48.0%         225   284   354*  439*  539*  658*
margin 58.0%         268   337   422*  522*  642*  784*
...
  * at or above the price of 346.69 USD. Growth is constant over the forecast, as in the
    reverse DCF (the assumed path averages 5.5%); everything else as in the file.

Checks
  - Return on new capital (37%) stays above WACC (9.6%) forever, which assumes a lasting
    competitive advantage. ...
  - Terminal growth (5.20%) is above the risk-free rate (5.08%). Few companies can outgrow the economy forever.
```

**The reverse DCF shows what the current price implies.** Instead of asking what Apple is worth under these assumptions, it asks what you would have to believe to pay today's price, one assumption at a time: revenue growth of about 17.4% a year for five years instead of an average of 5.5%, or a 58% EBIT margin instead of 33%, or a WACC of 7.8% instead of 9.6%. No return on new capital closes the gap on its own, even 1,000%. The table combines the two operating levers: at the file's 33% margin the price needs growth between 15% and 20%, and at 10% growth it needs a margin of about 48%. These gaps are usually more useful to argue about than the −40% headline, because they turn the valuation into a few specific questions that can be checked against guidance and history.

## Quick start

Needs Python 3.11 or later (for `tomllib`).

```bash
git clone https://github.com/AbbieLiu999/equity-valuation-tool.git
cd equity-valuation-tool
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

The SEC requires contact information in every request. Open `sec_data.py` and replace the `HEADERS` placeholder with your name and email.

```bash
python update_data.py AAPL MSFT NVDA   # download data (needs internet)
python update_data.py                  # refresh every company already stored
python show.py MSFT                    # metrics, EV bridge and multiples (works offline)
python roic.py MSFT                    # ROIC summary: reference figures for the assumptions
python roic.py MSFT --history          # year by year, operating and financing views
python roic.py MSFT --history --years 5 --rnd-life 3
python -m pytest                       # run the tests
```

To value a company, copy `assumptions/template.toml` to `assumptions/<ticker>.toml`, fill in the judgment calls, and delete any line you want filled in automatically. The template's comments explain each key. The file name is matched regardless of case, so `run_dcf.py MSFT` finds `assumptions/msft.toml` on Linux as well as on macOS and Windows.

```bash
python run_dcf.py MSFT                              # uses the company's assumptions file
python run_dcf.py MSFT assumptions/msft_bull.toml   # or any other file, e.g. a bull case
```

`run_dcf.py` needs internet for the risk-free rate, beta and credit spread, unless they are set in the file.

## Project structure

| File | Responsibility |
|---|---|
| `sec_data.py` | Fetches and cleans data from SEC EDGAR; defines which XBRL tags map to each metric |
| `market_data.py` | Share prices and beta (Yahoo Finance), the risk-free rate and credit spreads (FRED); kept separate so sources are easy to replace |
| `db.py` | Creates the SQLite tables and handles all saving and loading |
| `metrics.py` | Derived metrics, the EV bridge and multiples, invested capital (operating and financing), capitalized R&D and ROIC |
| `dcf.py` | The DCF model: forecast, terminal value, WACC, sensitivity, reverse DCF, synthetic rating, assumption validation and sanity checks. Pure calculations, no files or internet |
| `run_dcf.py` | Command-line entry point for a DCF: loads assumptions, fills in defaults with their sources, prints the result |
| `assumption_files.py` | Finds a company's assumptions file regardless of the case of its name |
| `roic.py` | Command-line entry point for ROIC, as a summary or a year-by-year history |
| `update_data.py` | Command-line entry point to download and store data |
| `show.py` | Command-line entry point to display a company's metrics and valuation multiples |
| `assumptions/` | One assumptions file per company, plus `template.toml` |
| `explore.py` | Helper used to investigate which XBRL tags a company reports |
| `tests/` | Unit tests for the cleaning logic, every calculation and the assumption rules |

## Design

### Pipeline

```
update_data.py -> sec_data.py (SEC EDGAR) ----+
               -> market_data.py (Yahoo) -----+-> db.py -> valuation.db

show.py, roic.py -> db.py -> metrics.py -> terminal output
run_dcf.py -> assumptions/<ticker>.toml + db.py + market_data.py (FRED, Yahoo) -> dcf.py -> terminal output
```

Downloading and analyzing are deliberately separate. `update_data.py` downloads the filings; `show.py` and `roic.py` read only from the local database, so they run instantly and offline and never send unnecessary requests to the SEC. `run_dcf.py` also reads from the database, and only goes online for the market inputs it isn't given.

### Assumptions with sources

The DCF separates two kinds of input. Mechanical inputs, which an analyst would look up rather than decide, are fetched or derived by a stated rule. Judgment calls stay in the assumptions file, where each section has a `source` line and changes are tracked in Git. Defaults never hide: every value is printed with where it came from ("set in assumptions file", "3-year historical average", "FRED 10-year Treasury yield, 2026-12-03"), and a value that can't be derived reliably stops the run with a clear message rather than being guessed. For example, a company that doesn't report interest expense is asked for a credit rating instead of being rated as debt-free.

### Cleaning XBRL data

SEC data is far less tidy than it looks. Four problems shaped the cleaning logic.

**Companies use different tags for the same item, and change them over time.** Apple reported revenue as `SalesRevenueNet` until ASC 606 took effect, then switched to `RevenueFromContractWithCustomerExcludingAssessedTax`. Each metric therefore maps to a priority-ordered list of tags: the highest-priority tag wins for any given year, and lower-priority tags only fill gaps. Apple's 20-year revenue history ends up drawing on three different tags. Interest expense is another example: Microsoft and NVIDIA moved from `InterestExpense` to `InterestExpenseNonoperating` in fiscal 2025, while Apple stopped tagging interest expense after fiscal 2023.

**The same number appears in many filings.** Every 10-K repeats prior years as comparatives, and those comparatives may be restated. For each period, the value from the most recently filed report is kept.

**Annual and quarterly figures are mixed together.** Income statement and cash flow items cover a period, so they must come from a 10-K and span 340 to 390 days (many companies use 52/53-week fiscal years). Balance sheet items are a single date, so the date alone identifies them, and they are accepted from 10-Qs as well. This matters in practice: NVIDIA's fiscal year end marketable securities appear under the standard tag only in later quarterly reports.

**The `fy` field is misleading.** In SEC's data it refers to the fiscal year of the filing, not of the number, so a 2023 comparative inside a 2024 annual report is labelled 2024. Periods are identified by their end date instead.

### Database

Data is stored in long format, one row per company, period and metric, rather than one column per metric. This means new metrics can be added without changing the schema, missing data simply has no row, and each value can carry its own source. Since every value is a USD amount (or a share count), the usual drawback of this design, mixing data types in one column, doesn't apply. pandas `pivot` turns it back into a familiar wide table for analysis.

The composite primary key `(cik, period_end, metric)` makes duplicate values impossible, foreign keys prevent data for companies that don't exist, and each company's refresh runs in a single transaction, so a failed update can never leave the old data deleted with nothing in its place. The database stores only raw figures from filings. Anything calculated, such as EBITDA or free cash flow, is computed in Python when the data is read, so a change in methodology never requires downloading data again.

### Data lineage

Every value records the XBRL tag it came from, the filing's accession number and the filing date, so any number can be traced back to the exact report it was taken from. For example, this query shows which tags each company's revenue history comes from:

```sql
SELECT c.ticker, f.source_tag, COUNT(*) AS years
FROM financials f JOIN companies c ON f.cik = c.cik
WHERE f.metric = 'revenue'
GROUP BY c.ticker, f.source_tag;
```

| ticker | source_tag | years |
|---|---|---|
| AAPL | RevenueFromContractWithCustomerExcludingAssessedTax | 10 |
| AAPL | Revenues | 1 |
| AAPL | SalesRevenueNet | 9 |
| MSFT | RevenueFromContractWithCustomerExcludingAssessedTax | 11 |
| MSFT | Revenues | 3 |
| MSFT | SalesRevenueNet | 5 |
| NVDA | RevenueFromContractWithCustomerExcludingAssessedTax | 6 |
| NVDA | Revenues | 13 |

### Error handling

Expected gaps are handled quietly: a company that doesn't use a particular tag simply has no data for it. Real errors stop the program with a clear message, such as a rejected request, an unknown ticker or an assumptions file with a missing or mistyped value (for example 5 typed instead of 0.05). Two cases sit in between. A failed share price lookup prints a warning but keeps the SEC data that was already saved, because the price source is unofficial and occasionally unavailable. Items missing from the EV bridge are counted as zero, since many companies simply don't have them (Apple has no minority interest), but they are always listed in the output so that a real gap is never hidden.

## Methodology and data notes

| Item | Approach | Reasoning |
|---|---|---|
| EBITDA | Operating income plus D&A, with no add-back for stock-based compensation | Stock-based compensation is a real cost to shareholders, even though many companies' adjusted EBITDA excludes it |
| D&A | Reported total D&A; if not reported, depreciation plus intangible asset amortization | Microsoft reports "depreciation, amortization, and other" under a company-specific tag that the SEC API doesn't provide. Its finance lease assets are included in property and equipment, so their amortization is already part of depreciation and isn't added separately |
| Free cash flow | Historical: operating cash flow minus capital expenditures. DCF: unlevered free cash flow (NOPAT + D&A − capex − working capital) | Microsoft's capex excludes data centers obtained through finance leases, so its historical free cash flow is overstated |
| Capex | Purchases of property and equipment; falls back to purchases of productive assets | NVIDIA's fallback tag also includes intangible asset purchases (small in practice). Its FY2013 to FY2021 capex uses a company-specific tag and is left blank |
| Growth | Calculated only when the prior year in the data is about one year earlier | Prevents a gap in the data from making a multi-year change look like a single year |
| Ratios on losses | FCF conversion and multiples are left blank when the denominator is zero or negative | A ratio on negative earnings is meaningless and easily misread |
| Financial companies | Companies with SIC codes 6000 to 6799 are identified and excluded from EV-based metrics and the DCF | Banks' debt is mostly deposits, their raw material, so EV, EBITDA and free cash flow don't apply. They need P/B and ROE instead |
| Share count | Basic shares outstanding from the latest 10-K or 10-Q cover page | Not fully diluted for options and RSUs |
| Cash | Cash, plus current and non-current marketable securities, at carrying value (fair value for available-for-sale securities) | High-grade securities can be sold at any time |
| Non-operating investments | Equity-method and other long-term (mostly strategic) investments are shown at book value but not added to equity value, unless `non_operating_investments_value` is set | They are illiquid or held for business reasons, and their income sits below operating income, so they are in neither the cash flows nor the bridge. The two tags can overlap, so they aren't added together |
| Debt | Total long-term debt if reported, otherwise current plus non-current portions; plus commercial paper or other short-term borrowings | Short-term debt takes the first tag found, so a company with both commercial paper and other borrowings may be understated |
| Leases | Finance lease liabilities are included in EV and debt; operating lease liabilities are not | Under ASC 842, operating lease costs are deducted before EBITDA, while finance lease costs (amortization and interest) are not, so this keeps EV and EBITDA consistent |
| Invested capital | Operating: working capital (excluding cash, securities and short-term debt) + net PP&E + goodwill and intangibles. Financing: debt + equity (incl. minority interest) − cash and securities | Goodwill is included, so ROIC reflects what was paid for acquisitions. ROIC uses the average of opening and closing capital and is left blank when that average isn't positive |
| Cost of debt | Risk-free rate plus the FRED spread for the rating's broad bucket (A+, A and A− all use A) | Synthetic ratings below BBB− have no spread series here, so the run asks for `pretax_cost_of_debt` instead |
| Timing | Current share price, but balance sheet and earnings from the latest fiscal year | This creates a timing mismatch, largest for NVIDIA, whose fiscal year ended in January 2026 while it grew revenue 65% that year. Trailing twelve-month figures are planned |

## Validation

**Against company results.** Apple's FY2026 revenue ($478.8B), operating income ($158.1B), net income ($132.2B) and operating cash flow ($145.1B) match its reported results, and the calculated EBITDA of $171.5B matches independently reported figures.

**Against Yahoo Finance.** Apple's figures differ noticeably from Yahoo's, and every difference can be explained:

| | This tool (Nov 16) | Yahoo (Nov 13) | Main reason |
|---|---|---|---|
| Market cap | $5.13T | $5.18T | Different price dates |
| Enterprise value | $5.07T | $5.20T | Treatment of long-term marketable securities |
| EV/EBITDA | 29.6x | 30.1x | Follows from EV |
| P/E | 38.8x | 39.7x | Price date and share count method |
| Free cash flow | $136.1B | $105.7B | Different definitions |

About $53B of the EV gap comes from the price date. Roughly $80B comes from a deliberate choice: Yahoo's "total cash" of $56.7B includes only cash and short-term securities, while this tool also treats Apple's long-term marketable securities as cash. For P/E, Yahoo divides by diluted EPS, which uses the year's average diluted share count; because of Apple's buybacks, the current share count used here is lower than that average. Yahoo's "levered free cash flow" uses its own formula, so it isn't comparable to operating cash flow minus capex.

**Regression checks.** After changing how filings are filtered, Apple's and Microsoft's valuations were rechecked and came out unchanged, confirming the change only filled gaps without affecting correct figures.

## Case study: what Apple's price implies

**The question.** With the assumptions in `assumptions/aapl.toml`, the model values Apple at about $207 a share, against a price of about $347 (7 December 2026). Rather than conclude that the stock is 40% overvalued, the reverse DCF asks what the market must be assuming to pay $347, changing one assumption at a time.

**Growth.** *Data:* the price implies revenue growth of 17.4% a year for five years. Apple's revenue grew 2.0%, 6.4% and 15.1% in FY2024, FY2025 and FY2026 (SEC filings, via this tool), FY2026 coinciding with a new iPhone cycle that included the first foldable iPhone. Since FY2013, Apple has grown faster than 17.4% in only two years, FY2015 (27.9%) and FY2021 (33.3%), never two years running, and in the data back to FY2008 it has never done so five years in a row. *Reading:* the price would need five consecutive years of growth Apple hasn't achieved since the early iPhone years, starting from a much larger base. Growth alone is an unlikely explanation.

**Margin.** *Data:* the price implies a 58% EBIT margin, against 33.0% in FY2026. Services gross margin was about 74% to 76% over FY2024 to FY2026 and products about 37% to 39%, with services about 25% to 26% of revenue (Apple's quarterly results, products and services breakdown). *Estimate:* if services rose to 35% of revenue, the blended gross margin would rise by about 3.5 percentage points (for example 0.255 × 75% + 0.745 × 38% = 47.4%, against 0.35 × 75% + 0.65 × 38% = 50.9%). With operating expenses held at the same share of revenue, the EBIT margin would move from 33% to roughly 36.5%. This is a rough estimate, not a forecast. *Reading:* a shift in mix can't come close to 58%, so the margin can't explain the price either.

**Risk.** *Data:* the price implies a WACC of 7.8%, against 9.6% in the model. With the risk-free rate (5.08%, FRED 10-year Treasury yield), the equity risk premium and the cost of debt unchanged, that corresponds to a beta of 0.63, against the 1.05 the model uses (raw 5-year monthly beta of 1.07 from Yahoo Finance, Blume-adjusted). The equity risk premium of 4.4% is in line with Damodaran's monthly implied ERP for the S&P 500, January–July 2026, about 4.2% to 4.8%. *Reading:* the market as a whole isn't priced unusually; the gap is specific to Apple. Of the four assumptions, only the discount rate closes the gap with a value that is in a plausible range on its own.

**Interpretation.** The market appears to be paying a premium for Apple's predictability, pricing it more like a low-risk asset than its measured beta suggests. This is an interpretation, not a conclusion: the reverse DCF changes one assumption at a time, and some mix of somewhat higher growth, margin and a lower discount rate (see the growth × margin table) could also explain the price. The question worth debating is whether low-risk pricing is justified, for example by the durability of the installed base and services revenue, or whether a beta near 0.6 understates the risk in hardware cycles, regulation and China.

**The two scenarios.** `assumptions/aapl_low_risk.toml` is a copy of `aapl.toml` with only the beta changed, to the implied 0.63.

| Scenario | Beta | WACC | Value per share | vs price ($346.69) |
|---|---:|---:|---:|---:|
| Base (`aapl.toml`) | 1.05 (fetched) | 9.6% | $207.28 | −40.2% |
| Market-implied low risk (`aapl_low_risk.toml`) | 0.63 (set) | 7.8% | $346.68 | −0.0% |

```bash
python run_dcf.py AAPL
python run_dcf.py AAPL assumptions/aapl_low_risk.toml
```

## Case studies

These came up while building and checking the tool, and show why the details matter. Multiples use prices from 16 November 2026.

**EBITDA flatters capital-intensive companies.** On EV/EBITDA, Microsoft looks far cheaper than Apple. Microsoft's D&A is 11.8% of revenue against Apple's 2.8%, so the picture reverses on free cash flow:

| | Microsoft | Apple |
|---|---|---|
| EV/EBITDA | 20.0x | 29.6x |
| EV/EBIT | 25.0x | 32.1x |
| P/E | 28.8x | 38.8x |
| EV/FCF | 57.9x | 37.3x |

**Microsoft's finance leases now exceed its traditional debt.** At the end of FY2026, Microsoft had $66.6B of finance lease liabilities against $40.3B of long-term debt, as it increasingly leases data centers rather than borrowing to build them. Leaving finance leases out of EV would significantly understate its leverage.

**Two views of invested capital.** For Microsoft, ROIC is 36.4% on operating invested capital and 30.9% on the financing view in FY2026. The financing side is $68B larger: that gap is what the operating view leaves out, such as operating lease assets, deferred taxes and equity investments. Goodwill and intangibles are about $120B of the $404B operating base. Apple's operating invested capital was negative in FY2024 because its current operating liabilities exceed its current operating assets, so its ROIC on either view is huge and says little on its own.

**Normalizing one-off items.** Microsoft's FY2026 net margin jumped 4.2 percentage points while its operating margin rose only 1.2 points. The 10-K shows net pre-tax gains of $6.5B related to OpenAI's recapitalization in FY2026, after net losses of $4.8B in FY2025. Adjusting both years (assuming a 19% tax rate) brings net income growth down from 31% to about 22%, and raises the P/E from 28.8x to about 30x. EV/EBITDA and EV/EBIT are unaffected, because these items sit below operating income.

**A balance that only appears in quarterly reports.** After adding the right tag for NVIDIA's marketable securities, the number of stored rows didn't change at all, which revealed that the tag still wasn't being picked up. Checking each data point's source showed that NVIDIA's fiscal year end balance appears under that tag only as a comparative in later 10-Qs. The fix was to accept balance sheet values from 10-Qs, while still requiring income and cash flow figures to come from 10-Ks.

## Limitations and roadmap

Next steps are trailing twelve-month earnings and the most recent quarter's balance sheet to remove the timing mismatch, and a Streamlit dashboard where every figure links to the filing it came from.

Further improvements include fully diluted share counts using the treasury stock method, a table of manual adjustments for one-off items like Microsoft's OpenAI gains, high-yield spread series so synthetic ratings below BBB− can be priced, and a separate valuation module for banks based on P/B and ROE. Company-specific extension tags aren't available through the SEC's companyfacts API; filling those gaps would require parsing full XBRL filings.

## Tech stack

Python, requests, pandas, SQLite, yfinance, FRED and pytest.

## Disclaimer

This project is for education and research and is not investment advice. Data comes from SEC EDGAR, FRED, and Yahoo Finance through the unofficial yfinance library, and may contain errors.

## Author

Dan Liu. MS in Computer Science student at Northeastern University, previously worked in equity investment. https://www.linkedin.com/in/dan-liu-70b32458/

## License

MIT
