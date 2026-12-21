"""Synthetic fixtures only. These numbers and excerpts are NOT company facts."""

import math
from datetime import date, timedelta

from finsight.data.http import DataUnavailable
from finsight.models.schemas import (
    AnnualPeriod,
    Company,
    Filing,
    FilingChanges,
    FilingRef,
    FinancialDataset,
    Price,
    PriceHistory,
    Rewording,
    SectionChanges,
    Source,
)

COMPANIES = {
    "MSFT": ("Microsoft", "0000789019"),
    "AAPL": ("Apple", "0000320193"),
    "GOOGL": ("Alphabet", "0001652044"),
    "AMZN": ("Amazon", "0001018724"),
    "META": ("Meta Platforms", "0001326801"),
    "NVDA": ("NVIDIA", "0001045810"),
    "JPM": ("JPMorgan Chase", "0000019617"),
    "KO": ("Coca-Cola", "0000021344"),
}


def company(ticker: str) -> Company:
    if ticker not in COMPANIES:
        raise DataUnavailable("Demo supports MSFT, AAPL, GOOGL, AMZN, META, NVDA, JPM and KO.")
    name, cik = COMPANIES[ticker]
    return Company(
        ticker=ticker,
        name=f"{name} · synthetic demo",
        cik=cik,
        industry="Synthetic example",
        fiscal_year_end="1231",
    )


def financials(ticker: str, years: int) -> FinancialDataset:
    entity = company(ticker)
    scale = 1 + list(COMPANIES).index(ticker) * 0.11
    periods = []
    for year in range(2016, 2026):
        i = year - 2021
        # Earlier years follow gentler curves so every synthetic balance stays positive.
        revenue = (120 + i * 19 if i >= 0 else 120 * 1.12**i) * 1e9 * scale
        equity = (110 + i * (22 if i >= 0 else 8)) * 1e9
        values = {
            "eps_diluted": 4.0 + i * 0.6,
            "diluted_shares": (7.6 - i * 0.05) * 1e9,
            "interest_expense": 2e9,
            "revenue": revenue,
            "cost_of_revenue": revenue * 0.36,
            "gross_profit": revenue * 0.64,
            "operating_income": revenue * (0.32 + i * 0.01),
            "net_income": revenue * 0.27,
            "cash": (45 + i * 3) * 1e9,
            "current_assets": 110e9,
            "assets": equity + 150e9,
            "current_liabilities": 65e9,
            "liabilities": 150e9,
            "equity": equity,
            "short_term_debt": 5e9,
            "long_term_debt": (48 - i * 2) * 1e9,
            "operating_cash_flow": revenue * 0.38,
            "capex": revenue * (0.08 + i * 0.01),
            "investing_cash_flow": -30e9,
            "financing_cash_flow": -20e9,
            "dividends": 10e9,
            "share_repurchases": 15e9,
            "pretax_income": revenue * 0.33,
            "income_tax": revenue * 0.06,
            "stock_compensation": revenue * 0.04,
            "acquisitions": 3e9 if year % 2 else 0.0,
        }
        sources = {
            k: Source(
                id=f"demo:{ticker}:{year}:{k}",
                url="demo://synthetic/financials",
                label=f"SYNTHETIC {k}",
                period=str(year),
                unit={"eps_diluted": "USD/shares", "diluted_shares": "shares"}.get(k, "USD"),
                tag=k,
            )
            for k in values
        }
        periods.append(
            AnnualPeriod(
                start=date(year, 1, 1), end=date(year, 12, 31), values=values, sources=sources
            )
        )
    return FinancialDataset(
        company=entity,
        periods=periods[-years:],
        demo=True,
        warnings=["All demo financial values are synthetic; do not use for investment research."],
    )


def prices(ticker: str, years: int) -> PriceHistory:
    company(ticker)
    last = date(2025, 12, 31)
    start = last - timedelta(days=round(years * 365.25) + 10)
    rows = []
    for i in range((last - start).days + 1):
        day = start + timedelta(days=i)
        if day.weekday() < 5:
            close = 100 * math.exp(0.0003 * i + 0.13 * math.sin(i / 90) + 0.018 * math.sin(i / 4))
            rows.append(Price(date=day, close=round(close, 2), volume=20_000_000))
    return PriceHistory(
        ticker=ticker,
        prices=rows,
        demo=True,
        source=Source(
            id=f"demo:{ticker}:prices",
            url="demo://synthetic/prices",
            label="SYNTHETIC adjusted prices",
            unit="USD",
        ),
    )


def filing(ticker: str, form: str = "10-K") -> tuple[Filing, str]:
    sections = {
        "Risk Factors": "SYNTHETIC EXCERPT: The example company faces competition, cybersecurity threats, "
        "regulatory scrutiny and uncertainty about recovering infrastructure investments.",
        "MD&A": "SYNTHETIC EXCERPT: Management describes higher infrastructure investment and "
        "recurring customer demand. These statements are fabricated for software demonstration.",
        "Liquidity": "SYNTHETIC EXCERPT: The example company funds operations with cash generation.",
    }
    return Filing(
        ticker=ticker,
        form=form,
        filed=date(2026, 2, 1),
        accession="DEMO",
        url="demo://synthetic/filing",
        sections=sections,
        demo=True,
        warnings=["Synthetic filing text; not an SEC document."],
    ), "\n\n".join(sections.values())


def filing_changes(ticker: str) -> FilingChanges:
    """A made-up comparison, so the demo shows what a live one looks like."""
    url = "demo://synthetic/filing"
    return FilingChanges(
        ticker=ticker,
        current=FilingRef(form="10-K", filed=date(2026, 2, 1), accession="DEMO", url=url),
        previous=FilingRef(form="10-K", filed=date(2025, 2, 1), accession="DEMO-PRIOR", url=url),
        sections=[
            SectionChanges(
                name="Risk Factors",
                new=[
                    "SYNTHETIC EXCERPT: The example company now relies on a small number of "
                    "suppliers for the chips used in its data centers."
                ],
                removed=[
                    "SYNTHETIC EXCERPT: A pending merger could distract management and may not "
                    "be completed on the expected terms."
                ],
                reworded=[
                    Rewording(
                        before="SYNTHETIC EXCERPT: The example company faces competition and "
                        "cybersecurity threats.",
                        after="SYNTHETIC EXCERPT: The example company faces competition, "
                        "cybersecurity threats, regulatory scrutiny and uncertainty about "
                        "recovering infrastructure investments.",
                    )
                ],
                unchanged=4,
            )
        ],
        warnings=["Synthetic comparison; not from SEC filings."],
    )
