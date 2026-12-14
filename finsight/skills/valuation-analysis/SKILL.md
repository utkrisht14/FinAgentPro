---
name: valuation-analysis
description: Domain guidance for valuation-analysis in evidence-backed financial research.
---

# valuation-analysis

Use get_market_analysis for adjusted-close returns, volatility and drawdown. Ratios are fractions. Confirm window coverage. Do not invent multiples: P/E, P/S, P/B and price/FCF require reliable, time-aligned market cap and accounting inputs. Missing valuation evidence is a limitation. Distinguish market observations from forward-looking interpretation; never imply past returns guarantee future returns.


Implemented valuation tools return market_cap, pe_fy, ps_fy, pb_fy and price_fcf_fy. Preserve valuation_period and valuation_as_of. These use latest annual reported denominators, not TTM. Never label them trailing multiples. Check currency, denominator and filing-date warnings.
