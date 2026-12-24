# Equity Valuation Tool

A DCF valuation tool for US-listed companies, built on financial statements pulled directly from SEC EDGAR. Every assumption that can be taken from data or market consensus (risk-free rate, beta, credit spread, historical tax and capex ratios, a synthetic credit rating) is filled in automatically, and the output says where each value came from. Only the judgment calls, such as revenue growth, target margin and the equity risk premium, are left for you to set.

I built this after working in equity investment, to automate the parts of company analysis I used to do by hand: pulling numbers out of 10-Ks, reconciling definitions across companies, building EV bridges and filling in the mechanical inputs of a DCF.

## Highlights

- **Assumptions with sources.** Each company has a small `assumptions/<ticker>.toml` file for judgment calls. Anything left out is fetched (FRED, Yahoo Finance) or derived by a stated rule, and every value is printed with its source. A value that can't be derived reliably stops the run instead of being guessed.
- **DCF with consistent reinvestment.** Growth fades to a terminal rate, the margin moves to a target, and the terminal value uses the value driver formula NOPAT × (1 + g) × (1 − g / ROIC) / (WACC − g), so growth is always tied to the return on new capital.
- **Reverse DCF.** Solves for what the current price implies for growth, margin, terminal ROIC, WACC and beta, one at a time, plus a growth × margin table.
- **R&D capitalization and ROIC history.** Optional Damodaran-style R&D capitalization; ROIC year by year on both operating and financing views of invested capital.
- **Sanity checks.** Warnings for allowed but questionable inputs, such as ROIC above WACC forever, terminal growth above the risk-free rate, or a terminal value above 85% of EV.
- **Clean, traceable data.** Handles XBRL tag changes, restated comparatives and mixed annual/quarterly filings; every stored value records its tag, accession number and filing date.

## Case study: what Apple's price implies

With the assumptions in `assumptions/aapl.toml`, the model values Apple at about $207 a share against a price of about $347 (7 December 2026). Rather than concluding the stock is 40% overvalued, the reverse DCF asks what the market must believe:

| Implied by the price | Value | Model assumption | Plausible on its own? |
|---|---:|---:|---|
| Revenue growth, 5 years | 17.4% a year | averages 5.5% | No: Apple has never done this five years running since FY2008 |
| Target EBIT margin | 58.3% | 33.0% | No: a services mix shift adds roughly 3.5 points |
| WACC | 7.8% | 9.6% | Yes: equivalent to a beta of 0.63 vs. 1.05 measured |

The equity risk premium used (4.4%) is in line with Damodaran's implied ERP for 2026, so the gap is specific to Apple, not the market. The reading: the market appears to price Apple as a low-risk asset, paying for the predictability of its installed base and services revenue. That's an interpretation, not a conclusion, since a mix of higher growth, margin and a lower discount rate could also explain the price. `assumptions/aapl_low_risk.toml` changes only the beta to 0.63 and reproduces the price.

```
$ python run_dcf.py AAPL                                  # value per share 207.28 USD (-40.2%)
$ python run_dcf.py AAPL assumptions/aapl_low_risk.toml   # value per share 346.68 USD (-0.0%)
```

## Quick start

Needs Python 3.11 or later.

```bash
git clone https://github.com/AbbieLiu999/equity-valuation-tool.git
cd equity-valuation-tool
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

The SEC requires contact information with every request. Set it once as an environment variable:

```bash
export SEC_USER_AGENT="Your Name your.email@example.com"   # Windows: setx SEC_USER_AGENT "..."
```

Add the `export` line to `~/.zshrc` or `~/.bashrc` to keep it across sessions.

```bash
python update_data.py AAPL MSFT NVDA   # download data from SEC and Yahoo
python show.py MSFT                    # metrics, EV bridge and multiples (offline)
python roic.py MSFT --history          # ROIC year by year, operating and financing views
python run_dcf.py MSFT                 # DCF, sensitivity and reverse DCF
python -m pytest                       # run the tests
```

To value a new company, copy `assumptions/template.toml` to `assumptions/<ticker>.toml`, fill in the judgment calls, and delete any line you want filled in automatically. The template's comments explain each key.

## How it works

```
update_data.py -> sec_data.py (SEC EDGAR) + market_data.py (Yahoo) -> db.py -> valuation.db
show.py, roic.py -> db.py -> metrics.py -> terminal output
run_dcf.py -> assumptions file + db.py + market_data.py (FRED, Yahoo) -> dcf.py -> terminal output
```

Downloading and analyzing are separate: analysis reads only from a local SQLite database, so it runs instantly and offline. The database stores raw filing figures in long format (one row per company, period and metric); anything derived is computed in Python, so a change in methodology never requires downloading again. `dcf.py` is pure calculation with no files or network access, which keeps it fully testable.

**Cleaning XBRL data** was most of the work:

- Companies use different tags for the same item and switch over time (Apple's revenue history spans three tags), so each metric maps to a priority-ordered tag list.
- Every 10-K repeats prior years, sometimes restated, so the most recently filed value wins.
- Income and cash flow items must come from 10-Ks covering 340 to 390 days; balance sheet items are also accepted from 10-Qs (NVIDIA's year-end securities appear only there).
- SEC's `fy` field refers to the filing, not the number, so periods are identified by end date.

## Key methodology choices

| Item | Approach |
|---|---|
| EBITDA | No add-back for stock-based compensation, which is a real cost to shareholders |
| Leases | Finance leases count as debt; operating leases don't, to stay consistent with EBITDA under ASC 842 |
| Cash | Includes long-term marketable securities |
| Invested capital | Operating view includes goodwill, so ROIC reflects what was paid for acquisitions |
| Financial companies | Excluded from EV metrics and the DCF; banks need P/B and ROE instead |
| Timing | Current price with latest fiscal-year financials (trailing twelve months planned) |

Figures were validated against Apple's reported FY2026 results, and every difference from Yahoo Finance's multiples is explained by price date or definition (for example, Yahoo excludes long-term securities from cash).

Full details, including every assumption rule, data cleaning, validation and more case studies, are in [docs/METHODOLOGY.md](docs/METHODOLOGY.md).

## Roadmap

- Trailing twelve-month earnings and latest-quarter balance sheet
- Streamlit dashboard where each figure links to its source filing
- Fully diluted share counts, adjustments for one-off items, and a bank valuation module

## Tech stack

Python, pandas, SQLite, requests, yfinance, FRED and pytest.

## Disclaimer

For education and research only, not investment advice. Data comes from SEC EDGAR, FRED and Yahoo Finance (via the unofficial yfinance library) and may contain errors.

## Author

Dan Liu. MS in Computer Science student at Northeastern University, previously worked in equity investment. [LinkedIn](https://www.linkedin.com/in/dan-liu-70b32458/)

## License

MIT
