"""Return on invested capital (ROIC) and where the cash went, from SEC figures only.

ROIC = operating income after tax / average (equity + debt - cash). The tax rate is the
company's own (income tax / pre-tax income); when that is missing or outside 0-50%, 21% is used
and said so. Banks and insurers are skipped: their debt is raw material, not invested capital.
"""

from finsight.models.schemas import CapitalAllocation, CashUse
from finsight.tools.calculations import growth, ratio

DEFAULT_TAX = 0.21
NEW_CAPITAL_YEARS = 3
USES = (
    ("Capex", "capex"),
    ("Acquisitions", "acquisitions"),
    ("Dividends", "dividends"),
    ("Buybacks", "share_repurchases"),
)


def tax_rate(values: dict) -> tuple[float, bool]:
    """The company's tax rate, or 21% when it is unusable; the flag says it was assumed."""
    rate = ratio(values.get("income_tax"), values.get("pretax_income"))
    if rate is None or not 0 <= rate <= 0.5:
        return DEFAULT_TAX, True
    return rate, False


def invested_capital(values: dict) -> float | None:
    """Equity + debt - cash. Current debt that is not reported counts as none, as long as
    long-term debt is reported (some companies, such as Meta, have no current portion)."""
    equity, cash = values.get("equity"), values.get("cash")
    short, long = values.get("short_term_debt"), values.get("long_term_debt")
    if equity is None or cash is None or long is None:
        return None
    return equity + long + (short or 0) - cash


def add_yearly(metrics: dict[str, dict], ends: list, supported: bool) -> None:
    """Add tax rate, after-tax operating profit, invested capital, ROIC and stock-pay ratios."""
    prior = None
    for end, m in zip(ends, metrics.values(), strict=True):
        consecutive = prior is not None and 330 <= (end - prior[0]).days <= 380
        rate, _ = tax_rate(m)
        income = m.get("operating_income")
        m["tax_rate"] = rate if income is not None else None
        m["nopat"] = income * (1 - rate) if supported and income is not None else None
        m["invested_capital"] = invested_capital(m) if supported else None
        a, b = (prior[1].get("invested_capital") if consecutive else None), m["invested_capital"]
        average = (a + b) / 2 if a is not None and b is not None else None
        m["roic"] = ratio(m["nopat"], average)
        pay = m.get("stock_compensation")
        m["stock_comp_to_revenue"] = ratio(pay, m.get("revenue"))
        m["stock_comp_to_fcf"] = ratio(pay, m.get("free_cash_flow"))
        buybacks = m.get("share_repurchases")
        m["net_buybacks"] = buybacks - pay if buybacks is not None and pay is not None else None
        prior = (end, m)


def capital_allocation(metrics: dict[str, dict], ends: list, supported: bool) -> CapitalAllocation:
    years = list(metrics)
    rows = list(metrics.values())
    notes = []
    result = CapitalAllocation(years=years)
    if not rows:
        return result
    if supported:
        roic = [m["roic"] for m in rows if m.get("roic") is not None]
        result.latest_roic = rows[-1].get("roic")
        result.average_roic = sum(roic) / len(roic) if roic else None
        assumed = [
            y
            for y, m in zip(years, rows, strict=True)
            if tax_rate(m)[1] and m.get("nopat") is not None
        ]
        if assumed:
            notes.append(
                f"The tax rate is missing or unusual for {', '.join(assumed)}, so 21% is used there."
            )
        _new_capital(result, rows, ends, notes)
        if any(m.get("invested_capital") is not None and m["invested_capital"] <= 0 for m in rows):
            notes.append(
                "Invested capital is zero or negative in some years (cash exceeds equity plus "
                "debt), so ROIC is not meaningful there."
            )
    else:
        notes.append(
            "ROIC and shares of operating cash flow are not meaningful for banks, insurers and "
            "similar companies, whose borrowing and cash flows are part of the business."
        )
    cash = [m.get("operating_cash_flow") for m in rows]
    if all(c is not None for c in cash):
        result.operating_cash_flow = sum(cash)
    for name, field in USES:
        found = [m.get(field) for m in rows if m.get(field) is not None]
        total = sum(found) if found else None
        share = ratio(total, result.operating_cash_flow) if supported else None
        result.uses.append(
            CashUse(
                name=name, total=total, share_of_operating_cash=share, years_reported=len(found)
            )
        )
    pay = [m.get("stock_compensation") for m in rows]
    if all(p is not None for p in pay):
        result.stock_compensation = sum(pay)
    net = [m.get("net_buybacks") for m in rows]
    if all(n is not None for n in net):
        result.net_buybacks = sum(net)
    counted = [
        (y, m["diluted_shares"])
        for y, m in zip(years, rows, strict=True)
        if m.get("diluted_shares")
    ]
    if len(counted) > 1:
        result.share_change = growth(counted[-1][1], counted[0][1])
        result.share_change_years = f"{counted[0][0]} to {counted[-1][0]}"
    if supported and any(
        m.get("short_term_debt") is None and m.get("long_term_debt") is not None for m in rows
    ):
        notes.append("Current debt is not reported for some years, so it counts as none in ROIC.")
    partial = [u.name.lower() for u in result.uses if 0 < u.years_reported < len(rows)]
    if partial:
        notes.append(
            f"Totals for {', '.join(partial)} cover only the years they were reported; a missing "
            "year may mean none was paid or that the company used its own SEC tag."
        )
    notes.append(
        "Debt excludes leases and commercial paper. Years of buybacks shrink equity, which can "
        "make ROIC look very high."
    )
    result.notes = notes
    return result


def _new_capital(result: CapitalAllocation, rows: list[dict], ends: list, notes: list[str]):
    """Extra after-tax operating profit per extra dollar invested over the last three years."""
    if len(rows) <= NEW_CAPITAL_YEARS:
        return
    first, last = rows[-1 - NEW_CAPITAL_YEARS], rows[-1]
    days = (ends[-1] - ends[-1 - NEW_CAPITAL_YEARS]).days
    if not 330 * NEW_CAPITAL_YEARS <= days <= 380 * NEW_CAPITAL_YEARS:
        return
    values = [first.get("nopat"), last.get("nopat")]
    capital = [first.get("invested_capital"), last.get("invested_capital")]
    if None in values or None in capital:
        return
    result.new_capital_years = f"{ends[-1 - NEW_CAPITAL_YEARS]} to {ends[-1]}"
    added = capital[1] - capital[0]
    if added <= 0:
        notes.append(
            "Invested capital did not grow over the last three years, so the return on new "
            "capital is not meaningful."
        )
        return
    result.new_capital_return = (values[1] - values[0]) / added


def usd(value: float | None) -> str:
    if value is None:
        return "Not reported"
    sign, value = ("-" if value < 0 else ""), abs(value)
    if value >= 1e9:
        return f"{sign}${value / 1e9:,.1f}bn"
    return f"{sign}${value / 1e6:,.0f}m"


def percent(value: float | None) -> str:
    return "Not available" if value is None else f"{value:.0%}"


def cash_rows(capital: CapitalAllocation) -> list[dict]:
    """Where the cash went, as table rows."""
    count = len(capital.years)
    rows = [
        {
            "Use": "Operating cash flow (source)",
            "Total": usd(capital.operating_cash_flow),
            "Share of operating cash flow": "100%"
            if capital.operating_cash_flow
            else "Not available",
            "Years reported": "",
        }
    ]
    for use in capital.uses:
        rows.append(
            {
                "Use": use.name,
                "Total": usd(use.total),
                "Share of operating cash flow": percent(use.share_of_operating_cash),
                "Years reported": f"{use.years_reported} of {count}",
            }
        )
    rows.append(
        {
            "Use": "Stock-based pay (not cash)",
            "Total": usd(capital.stock_compensation),
            "Share of operating cash flow": "",
            "Years reported": "",
        }
    )
    rows.append(
        {
            "Use": "Net buybacks (buybacks − stock-based pay)",
            "Total": usd(capital.net_buybacks),
            "Share of operating cash flow": "",
            "Years reported": "",
        }
    )
    return rows
