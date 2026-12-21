"""Plain-English names for market figures, shared by the dashboard and the Markdown export."""

from __future__ import annotations

# Internal key -> (name, how to show the value, what it means).
MARKET_LABELS = {
    "one_year_return": ("1-year return", "percent", "Change in share price over the last year"),
    "three_year_cagr": (
        "3-year return, per year",
        "percent",
        "Average yearly growth of the share price over 3 years",
    ),
    "five_year_cagr": (
        "5-year return, per year",
        "percent",
        "Average yearly growth of the share price over 5 years",
    ),
    "annualized_volatility": (
        "Volatility, per year",
        "percent",
        "How much the price swings; higher means a bumpier ride",
    ),
    "max_drawdown": (
        "Largest fall from a peak",
        "percent",
        "The biggest drop from a high to a later low in the period",
    ),
    "52_week_high": ("52-week high", "price", "Highest closing price in the last year"),
    "52_week_low": ("52-week low", "price", "Lowest closing price in the last year"),
    "market_cap": ("Market value", "money", "Share price × shares outstanding"),
    "pe_fy": ("Price / earnings (P/E)", "multiple", "Market value ÷ net income"),
    "ps_fy": ("Price / sales (P/S)", "multiple", "Market value ÷ revenue"),
    "pb_fy": ("Price / book value (P/B)", "multiple", "Market value ÷ shareholders' equity"),
    "price_fcf_fy": (
        "Price / free cash flow (P/FCF)",
        "multiple",
        "Market value ÷ free cash flow",
    ),
}


def market_value(value, kind: str) -> str:
    if value is None:
        return "Not available"
    if kind == "percent":
        return f"{value:.1%}"
    if kind == "price":
        return f"${value:,.2f}"
    if kind == "money":
        for size, unit in ((1e12, "trillion"), (1e9, "billion"), (1e6, "million")):
            if abs(value) >= size:
                return f"${value / size:,.2f} {unit}"
        return f"${value:,.0f}"
    if kind == "multiple":
        return f"{value:,.1f}x"
    return f"{value:,.4g}"


def describe(key: str, value) -> tuple[str, str, str]:
    """(plain name, formatted value, meaning) for one market figure."""
    name, kind, meaning = MARKET_LABELS.get(key, (key.replace("_", " ").capitalize(), "number", ""))
    return name, market_value(value, kind), meaning
