"""Deterministic analytics; absent/invalid denominators produce None, never guesses."""

import math
import statistics
from datetime import timedelta

from finsight.models.schemas import (
    FinancialDataset,
    FundamentalAnalysis,
    MarketAnalysis,
    PriceHistory,
)

# Figures that are estimates whenever operating income is.
OPERATING_INCOME_METRICS = [
    "operating_income",
    "operating_margin",
    "interest_coverage",
    "nopat",
    "roic",
]


def ratio(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or denominator is None or denominator <= 0:
        return None
    return numerator / denominator


def growth(current: float | None, previous: float | None) -> float | None:
    value = ratio(current, previous)
    return None if value is None else value - 1


def cagr(start: float | None, end: float | None, years: float) -> float | None:
    if start is None or end is None or start <= 0 or end < 0 or years <= 0:
        return None
    return (end / start) ** (1 / years) - 1


def free_cash_flow(ocf: float | None, capex: float | None) -> float | None:
    # SEC PaymentsToAcquirePropertyPlantAndEquipment uses positive cash outflows.
    if ocf is None or capex is None or capex < 0:
        return None
    return ocf - capex


def fundamental_metrics(data: FinancialDataset) -> FundamentalAnalysis:
    # Imported here: the scorecard module imports this one.
    from finsight.tools.capital import add_yearly, capital_allocation
    from finsight.tools.scorecard import is_supported

    metrics, sources = {}, {}
    previous = None
    for period in data.periods:
        v = period.values
        fcf = free_cash_flow(v.get("operating_cash_flow"), v.get("capex"))
        short, long = v.get("short_term_debt"), v.get("long_term_debt")
        debt = short + long if short is not None and long is not None else None
        consecutive = (
            not metrics or 330 <= (period.end - data.periods[len(metrics) - 1].end).days <= 380
        )
        m = {
            **v,
            "free_cash_flow": fcf,
            "debt": debt,
            "revenue_growth": growth(v.get("revenue"), previous) if consecutive else None,
        }
        for name, numerator in (
            ("gross_margin", v.get("gross_profit")),
            ("operating_margin", v.get("operating_income")),
            ("net_margin", v.get("net_income")),
            ("fcf_margin", fcf),
        ):
            m[name] = ratio(numerator, v.get("revenue"))
        m["current_ratio"] = ratio(v.get("current_assets"), v.get("current_liabilities"))
        m["debt_to_equity"] = ratio(debt, v.get("equity"))
        # ROA/ROE use average beginning/end balances; unavailable for first period.
        prior = data.periods[len(metrics) - 1].values if metrics and consecutive else {}
        for name, balance in (("roe", "equity"), ("roa", "assets")):
            a, b = prior.get(balance), v.get(balance)
            m[name] = ratio(
                v.get("net_income"), (a + b) / 2 if a is not None and b is not None else None
            )
        m["interest_coverage"] = ratio(v.get("operating_income"), v.get("interest_expense"))
        m["cash_conversion"] = ratio(v.get("operating_cash_flow"), v.get("net_income"))
        m["share_change"] = growth(v.get("diluted_shares"), prior.get("diluted_shares"))
        metrics[period.end.isoformat()] = m
        previous = v.get("revenue")
        sources.update({s.id: s for s in period.sources.values()})
    ends = [period.end for period in data.periods]
    supported = is_supported(data.company)
    add_yearly(metrics, ends, supported)
    annual_cagr = None
    if len(data.periods) > 1:
        first, last = data.periods[0], data.periods[-1]
        annual_cagr = cagr(
            first.values.get("revenue"),
            last.values.get("revenue"),
            (last.end - first.end).days / 365.25,
        )
    return FundamentalAnalysis(
        ticker=data.company.ticker,
        periods=list(metrics),
        metrics=metrics,
        revenue_cagr=annual_cagr,
        sources=list(sources.values()),
        warnings=data.warnings,
        capital=capital_allocation(metrics, ends, supported),
        estimated_metrics=(
            OPERATING_INCOME_METRICS
            if any("operating_income" in p.estimated for p in data.periods)
            else []
        ),
    )


def market_metrics(data: PriceHistory) -> MarketAnalysis:
    prices = data.prices
    returns = {"one_year_return": None, "three_year_cagr": None, "five_year_cagr": None}
    risk = {
        "annualized_volatility": None,
        "max_drawdown": None,
        "52_week_high": None,
        "52_week_low": None,
    }
    warnings = []
    if len(prices) >= 2:
        last = prices[-1]
        for years, key in ((1, "one_year_return"), (3, "three_year_cagr"), (5, "five_year_cagr")):
            target = last.date - timedelta(days=round(365.25 * years))
            candidates = [p for p in prices if p.date <= target]
            if candidates and (target - candidates[-1].date).days <= 7:
                first = candidates[-1]
                returns[key] = (
                    growth(last.close, first.close)
                    if years == 1
                    else cagr(first.close, last.close, (last.date - first.date).days / 365.25)
                )
        peak, drawdown = prices[0].close, 0.0
        for point in prices:
            peak = max(peak, point.close)
            drawdown = min(drawdown, point.close / peak - 1)
        risk["max_drawdown"] = drawdown
        logs = [math.log(b.close / a.close) for a, b in zip(prices, prices[1:], strict=False)]
        if len(logs) >= 2:
            risk["annualized_volatility"] = statistics.stdev(logs) * math.sqrt(252)
        recent = [p.close for p in prices if p.date >= last.date - timedelta(days=365)]
        risk.update({"52_week_high": max(recent), "52_week_low": min(recent)})
    else:
        warnings.append("At least two valid prices are required for market analytics.")
    return MarketAnalysis(
        ticker=data.ticker,
        return_metrics=returns,
        risk_metrics=risk,
        sources=[data.source],
        warnings=warnings,
    )


FORMULAS = {
    "growth": "current / prior - 1; prior must be positive",
    "cagr": "(end / start) ** (1 / elapsed years) - 1",
    "margins": "gross profit, operating income, net income or FCF / revenue",
    "free_cash_flow": "operating cash flow - positive capital expenditure",
    "debt": "short-term debt + long-term debt; both must be available",
    "roe_roa": "net income / average beginning and ending equity or assets",
    "interest_coverage": "operating income / interest expense",
    "operating_income": "as reported; if never reported, estimated as pre-tax income + interest expense and marked",
    "cash_conversion": "operating cash flow / net income; net income must be positive",
    "share_change": "diluted weighted-average shares versus prior year, adjusted for splits",
    "volatility": "sample standard deviation of daily log returns × sqrt(252)",
    "drawdown": "minimum(price / running peak - 1)",
    "returns": "adjusted close; nearest prior trading date within seven days of anniversary",
    "valuation": "provider USD market cap / latest reported annual net income, revenue, equity or FCF; not TTM",
}


def add_valuation(analysis: MarketAnalysis, snapshot, data: FinancialDataset) -> MarketAnalysis:
    """Current provider capitalization / latest available annual SEC denominator, not TTM."""
    analysis.valuation_metrics = {
        "market_cap": snapshot.market_cap,
        "pe_fy": None,
        "ps_fy": None,
        "pb_fy": None,
        "price_fcf_fy": None,
    }
    analysis.sources.append(snapshot.source)
    analysis.valuation_as_of = snapshot.quote_time.isoformat() if snapshot.quote_time else None
    if snapshot.currency != "USD" or snapshot.quote_time is None or snapshot.market_cap is None:
        analysis.warnings.append(
            "Valuation requires USD market capitalization and an identified quote timestamp."
        )
        return analysis
    eligible = [p for p in data.periods if p.end <= snapshot.quote_time.date()]
    if not eligible:
        analysis.warnings.append("No annual period precedes the quote date; valuation skipped.")
        return analysis
    period = eligible[-1]
    analysis.valuation_period = period.end.isoformat()
    v = period.values

    def available(*fields):
        return all(
            v.get(field) is not None
            and (
                period.sources.get(field) is None
                or period.sources[field].filing_date is None
                or period.sources[field].filing_date <= snapshot.quote_time.date()
            )
            for field in fields
        )

    denominators = {
        "pe_fy": ("net_income",),
        "ps_fy": ("revenue",),
        "pb_fy": ("equity",),
        "price_fcf_fy": ("operating_cash_flow", "capex"),
    }
    for metric, fields in denominators.items():
        if not available(*fields):
            continue
        value = free_cash_flow(v[fields[0]], v[fields[1]]) if len(fields) == 2 else v[fields[0]]
        analysis.valuation_metrics[metric] = ratio(snapshot.market_cap, value)
        analysis.sources.extend(period.sources[f] for f in fields if f in period.sources)
    analysis.sources = list({s.id: s for s in analysis.sources}.values())
    analysis.warnings.append(
        f"Valuation uses provider-reported capitalization at quote time and annual SEC inputs ended {period.end}; "
        "these are fiscal-year multiples, not trailing-twelve-month or historical point-in-time multiples. "
        "The provider's share-count timing is not independently verified. Nonpositive denominators are skipped."
    )
    return analysis
