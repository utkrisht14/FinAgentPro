# FinAgentPro

FinAgentPro is a Python toolkit for researching US public companies. Its finance tools connect a stock ticker to SEC filings, annual financial statements and historical market prices. A Model Context Protocol (MCP) server exposes the calculations to research clients.

## Research tools

| Tool | What it provides |
| --- | --- |
| `get_company_info` | Company metadata and the SEC identifier (CIK) for a US ticker |
| `get_fundamentals` | Three to five annual periods of financial metrics, including revenue growth and free cash flow, with source references |
| `get_market_analysis` | Historical returns, volatility and drawdown, plus valuation metrics when the inputs are available |

For example, a research client can call `get_company_info` with `{"ticker": "MSFT"}` to identify the company, then call `get_fundamentals` with `{"ticker": "MSFT", "years": 5}` to examine its annual results.

## Set up the Python environment

Install [uv](https://docs.astral.sh/uv/) and run the following commands. The project requires Python 3.13 or newer.

```sh
git clone https://github.com/utkrisht14/FinAgentPro.git
cd FinAgentPro
uv sync --locked --python 3.13
```

## Source guide

- [Data providers](finsight/data/) retrieve SEC filings, Yahoo Finance market data and FRED economic series.
- [Financial calculations](finsight/tools/calculations.py) define how the project computes growth, cash flow, ratios and market metrics.
- [Data models](finsight/models/schemas.py) define the structures used for company records, financial data and research outputs.
- [MCP tools](finsight/mcp/finance_server.py) define the calls available to a research client.
