"""Rule-based business quality scorecard; missing inputs are reported, never scored."""

from datetime import date

from finsight.models.schemas import (
    Company,
    FundamentalAnalysis,
    RedFlag,
    ScoreArea,
    Scorecard,
    ScoreCheck,
)
from finsight.tools.calculations import cagr, ratio

MIN_PERIODS = 3
ESTIMATE_NOTE = " (uses estimated operating income)"
# A yearly jump this large cannot be told apart from a split missing in the filings.
SHARE_JUMP = (0.55, 1.9)
UNSUPPORTED_INDUSTRIES = (
    "bank",
    "insurance",
    "savings institution",
    "credit institution",
    "finance services",
    "security brokers",
    "real estate investment trust",
)
INPUTS = {
    "free_cash_flow": ("operating_cash_flow", "capex"),
    "fcf_margin": ("operating_cash_flow", "capex", "revenue"),
    "operating_margin": ("operating_income", "revenue"),
    "revenue_growth": ("revenue",),
    "roe": ("net_income", "equity"),
    "debt": ("short_term_debt", "long_term_debt"),
    "current_ratio": ("current_assets", "current_liabilities"),
    "interest_coverage": ("operating_income", "interest_expense"),
}


def is_supported(company: Company) -> bool:
    industry = (company.industry or "").lower()
    if "insurance agents" in industry:
        return True
    return not any(name in industry for name in UNSUPPORTED_INDUSTRIES)


def rate(checks: list[ScoreCheck]) -> str:
    counts = {s: sum(c.status == s for c in checks) for s in ("good", "watch", "poor")}
    if sum(counts.values()) < 2:
        return "Not enough data"
    if counts["poor"] > counts["good"]:
        return "Weak"
    if not counts["poor"] and counts["good"] > counts["watch"]:
        return "Strong"
    return "Mixed"


def grade(value: float, good: float, watch: float) -> str:
    """Higher is better; negate the arguments when lower is better."""
    return "good" if value >= good else "watch" if value >= watch else "poor"


class _History:
    """Annual metrics in date order, with the source IDs behind each value."""

    def __init__(self, analysis: FundamentalAnalysis):
        self.periods = analysis.periods
        self.metrics = analysis.metrics
        self.ids = [s.id for s in analysis.sources]
        self.estimated = set(analysis.estimated_metrics)

    def latest(self, name):
        return self.metrics[self.periods[-1]].get(name)

    def available(self, name):
        return [v for p in self.periods if (v := self.metrics[p].get(name)) is not None]

    def recent(self, name):
        """The last three annual values, or None when any of them is missing."""
        values = [self.metrics[p].get(name) for p in self.periods[-3:]]
        return None if None in values else values

    def trend(self, name):
        """First available value, latest value, years between, first period; or None."""
        last = self.latest(name)
        first = next((p for p in self.periods if self.metrics[p].get(name) is not None), None)
        if last is None or first is None:
            return None
        years = (date.fromisoformat(self.periods[-1]) - date.fromisoformat(first)).days / 365.25
        return (self.metrics[first][name], last, years, first) if years > 1.9 else None

    def sources(self, names, periods=None):
        fields = sorted({field for name in names for field in INPUTS.get(name, (name,))})
        found = []
        for period in periods or self.periods:
            for field in fields:
                suffixes = (f":{period}:{field}", f":{period[:4]}:{field}")
                found += [i for i in self.ids if i.endswith(suffixes)]
        return list(dict.fromkeys(found))


def _share_trend(h: _History) -> float | None:
    """Annualized diluted share-count change, or None if a jump makes it unreliable."""
    trend = h.trend("diluted_shares")
    values = h.available("diluted_shares")
    if trend is None or min(values) <= 0:
        return None
    jumps = [b / a for a, b in zip(values, values[1:], strict=False)]
    if any(j <= SHARE_JUMP[0] or j >= SHARE_JUMP[1] for j in jumps):
        return None
    return cagr(*trend[:3])


def _growth(h, check):
    rule = "Good: 5%+ a year. Watch: 0–5%. Poor: shrinking."
    trend = h.trend("revenue")
    value = cagr(*trend[:3]) if trend else None
    result = None
    if value is not None:
        result = (grade(value, 0.05, 0), f"{value:+.1%} a year since {trend[3]}")
    check("Revenue growth", rule, ["revenue"], result)

    trend = h.trend("free_cash_flow")
    result = None
    if trend and trend[1] <= 0:
        result = ("poor", "Latest annual free cash flow is not positive")
    elif trend and trend[0] <= 0:
        result = ("watch", f"Turned positive since {trend[3]}; a growth rate is not meaningful")
    elif trend:
        value = cagr(*trend[:3])
        result = (grade(value, 0.05, 0), f"{value:+.1%} a year since {trend[3]}")
    check("Free cash flow growth", rule, ["free_cash_flow"], result)

    changes = h.available("revenue_growth")
    grew = sum(v > 0 for v in changes)
    result = None
    if len(changes) >= 2:
        result = (
            grade(grew / len(changes), 0.8, 0.6),
            f"Revenue rose in {grew} of {len(changes)} years",
        )
    check(
        "Growth consistency",
        "Share of years with rising revenue. Good: 80%+. Watch: 60–80%. Poor: below 60%.",
        ["revenue_growth"],
        result,
    )


def _profitability(h, check):
    margin = h.latest("operating_margin")
    result = None
    if margin is not None:
        result = (grade(margin, 0.15, 0.05), f"{margin:.1%} in the latest year")
    check(
        "Operating margin",
        "Good: 15%+. Watch: 5–15%. Poor: below 5%. Normal levels vary by industry.",
        ["operating_margin"],
        result,
    )
    trend = h.trend("operating_margin")
    result = None
    if trend:
        change = trend[1] - trend[0]
        result = (grade(change, -0.01, -0.05), f"{change * 100:+.1f} points since {trend[3]}")
    check(
        "Margin trend",
        "Good: no more than 1 point lower. Watch: 1–5 points lower. Poor: over 5 points lower.",
        ["operating_margin"],
        result,
    )
    roe = h.recent("roe")
    result = None
    if roe:
        average = sum(roe) / 3
        result = (grade(average, 0.15, 0.08), f"{average:.1%} three-year average")
    check(
        "Return on equity",
        "Three-year average. Good: 15%+. Watch: 8–15%. Poor: below 8%. High debt can inflate it.",
        ["roe"],
        result,
    )


def _cash_quality(h, check):
    cash, income = h.recent("operating_cash_flow"), h.recent("net_income")
    value = ratio(sum(cash), sum(income)) if cash and income else None
    result = None
    if value is not None:
        result = (grade(value, 1, 0.8), f"{value:.2f}x over three years")
    check(
        "Profit turned into cash",
        "Three-year operating cash flow / net income. Good: 1.0+. Watch: 0.8–1.0. Poor: below 0.8.",
        ["operating_cash_flow", "net_income"],
        result,
    )
    margin = h.latest("fcf_margin")
    result = None
    if margin is not None:
        result = (grade(margin, 0.1, 0), f"{margin:.1%} in the latest year")
    check(
        "Free cash flow margin",
        "Good: 10%+. Watch: 0–10%. Poor: negative.",
        ["fcf_margin"],
        result,
    )
    flows = h.available("free_cash_flow")
    positive = sum(v > 0 for v in flows)
    result = None
    if len(flows) >= MIN_PERIODS:
        result = (
            grade(positive / len(flows), 1, 0.8),
            f"Positive in {positive} of {len(flows)} years",
        )
    check(
        "Cash flow reliability",
        "Years with positive free cash flow. Good: all. Watch: 80%+. Poor: below 80%.",
        ["free_cash_flow"],
        result,
    )


def _financial_strength(h, check):
    debt, fcf = h.latest("debt"), h.latest("free_cash_flow")
    result = None
    if debt == 0:
        result = ("good", "No long-term borrowings reported")
    elif debt is not None and fcf is not None and fcf <= 0:
        result = ("poor", "Has debt but no free cash flow to repay it")
    elif debt is not None and fcf is not None:
        result = (grade(-debt / fcf, -3, -6), f"{debt / fcf:.1f} years of free cash flow")
    check(
        "Debt burden",
        "Debt / latest free cash flow. Good: up to 3 years. Watch: 3–6. Poor: over 6.",
        ["debt", "free_cash_flow"],
        result,
    )
    value = h.latest("current_ratio")
    result = None if value is None else (grade(value, 1.2, 0.8), f"{value:.2f}x")
    check(
        "Short-term liquidity",
        "Current assets / current liabilities. Good: 1.2+. Watch: 0.8–1.2. Poor: below 0.8.",
        ["current_ratio"],
        result,
    )
    value = h.latest("interest_coverage")
    result = None if value is None else (grade(value, 8, 3), f"{value:.1f}x")
    check(
        "Interest cover",
        "Operating income / interest expense. Good: 8x+. Watch: 3–8x. Poor: below 3x.",
        ["interest_coverage"],
        result,
    )


def _shareholders(h, check):
    trend = _share_trend(h)
    result = None if trend is None else (grade(-trend, -0.005, -0.02), f"{trend:+.1%} a year")
    check(
        "Share count",
        "Diluted shares, split-adjusted. Good: up to +0.5% a year. Watch: +0.5–2%. Poor: over +2%.",
        ["diluted_shares"],
        result,
    )
    recent = h.periods[-3:]
    paid, gaps = 0.0, []
    for name, label in (("dividends", "dividends"), ("share_repurchases", "buybacks")):
        values = [h.metrics[p].get(name) for p in recent]
        paid += sum(v for v in values if v is not None)
        if None in values:
            gaps.append(label)
    note = f" ({' and '.join(gaps)} not reported every year; may be understated)" if gaps else ""
    flows = h.recent("free_cash_flow")
    result = None
    if flows and paid > 0:
        if sum(flows) <= 0:
            result = ("poor", "Paid shareholders without free cash flow to fund it" + note)
        else:
            share = paid / sum(flows)
            result = (grade(-share, -1, -1.3), f"{share:.0%} of free cash flow{note}")
    check(
        "Payouts are affordable",
        "Three-year dividends and buybacks / free cash flow. Good: up to 100%. Watch: 100–130%. "
        "Poor: over 130%.",
        ["dividends", "share_repurchases", "free_cash_flow"],
        result,
        recent,
    )
    result = None
    if sum(h.available("share_repurchases")) > 0 and trend is not None:
        result = (
            ("good", "Buybacks came with a falling share count")
            if trend < 0
            else ("watch", "Buybacks only offset newly issued shares")
        )
    check(
        "Buybacks reduce share count",
        "Good: share count fell. Watch: it did not.",
        ["share_repurchases", "diluted_shares"],
        result,
    )


def _red_flags(h: _History) -> tuple[list[RedFlag], list[str]]:
    """Return triggered flags and the names of flags that could not be checked."""
    flags, unchecked = [], []

    def flag(name, fields, ready, test):
        """`test` returns the detail text when the flag applies; it runs only with data."""
        if not ready:
            unchecked.append(name)
        elif detail := test():
            detail += ESTIMATE_NOTE if h.estimated & set(fields) else ""
            flags.append(
                RedFlag(name=name, detail=detail, source_ids=h.sources(fields, h.periods[-3:]))
            )

    margins, sales, debt = h.recent("operating_margin"), h.recent("revenue"), h.recent("debt")
    income, cash = h.latest("net_income"), h.latest("operating_cash_flow")
    fcf, cover, equity = (
        h.latest("free_cash_flow"),
        h.latest("interest_coverage"),
        h.latest("equity"),
    )
    shares = _share_trend(h)

    def falling_margins():
        if margins[0] > margins[1] > margins[2] and margins[0] - margins[2] >= 0.02:
            return f"Operating margin fell two years running, {margins[0]:.1%} to {margins[2]:.1%}."

    def shrinking_sales():
        if sales[0] > sales[1] > sales[2]:
            return f"Revenue fell two years running, {sales[2] / sales[0] - 1:.1%} in total."

    def debt_growth():
        debt_change, sales_change = debt[2] / debt[0] - 1, sales[2] / sales[0] - 1
        if debt_change > sales_change + 0.1:
            return f"Over two years debt changed {debt_change:+.0%}, revenue {sales_change:+.0%}."

    def profit_without_cash():
        if income > 0 and (cash < 0.8 * income or fcf <= 0):
            return (
                f"Latest net income ${income / 1e9:,.2f}B, operating cash flow "
                f"${cash / 1e9:,.2f}B, free cash flow ${fcf / 1e9:,.2f}B."
            )

    flag("Falling margins", ["operating_margin"], margins, falling_margins)
    flag("Shrinking sales", ["revenue"], sales and sales[0] > 0, shrinking_sales)
    flag(
        "Debt outgrowing sales",
        ["debt", "revenue"],
        debt and sales and debt[0] > 0 and sales[0] > 0,
        debt_growth,
    )
    flag(
        "Profit without cash",
        ["net_income", "free_cash_flow"],
        None not in (income, cash, fcf),
        profit_without_cash,
    )
    flag(
        "Thin interest cover",
        ["interest_coverage"],
        cover is not None,
        lambda: cover < 2 and f"Operating income covers interest {cover:.1f} times.",
    )
    flag(
        "Heavy dilution",
        ["diluted_shares"],
        shares is not None,
        lambda: shares > 0.03 and f"Diluted share count grew {shares:.1%} a year.",
    )
    flag(
        "Negative equity",
        ["equity"],
        equity is not None,
        lambda: (
            equity < 0 and "Liabilities exceed assets. Long-running buybacks can also cause this."
        ),
    )
    return flags, unchecked


def build_scorecard(company: Company, analysis: FundamentalAnalysis) -> Scorecard:
    if not is_supported(company):
        return Scorecard(
            unavailable_reason=f"Not supported for this industry ({company.industry}): "
            "these ratios do not suit banks, insurers and similar financial companies."
        )
    if len(analysis.periods) < MIN_PERIODS:
        return Scorecard(unavailable_reason="At least three annual periods are required.")
    h = _History(analysis)
    areas = []
    for name, build in (
        ("Growth", _growth),
        ("Profitability", _profitability),
        ("Cash quality", _cash_quality),
        ("Financial strength", _financial_strength),
        ("Shareholder treatment", _shareholders),
    ):
        checks = []

        def check(title, rule, fields, result, periods=None, checks=checks):
            status, detail = result or ("unavailable", "Required figures are not available")
            estimated = bool(result and h.estimated & set(fields))
            checks.append(
                ScoreCheck(
                    name=title,
                    status=status,
                    detail=detail + (ESTIMATE_NOTE if estimated else ""),
                    rule=rule,
                    estimated=estimated,
                    source_ids=h.sources(fields, periods) if result else [],
                )
            )

        build(h, check)
        areas.append(ScoreArea(name=name, rating=rate(checks), checks=checks))
    flags, unchecked = _red_flags(h)
    return Scorecard(
        first_period=h.periods[0],
        last_period=h.periods[-1],
        areas=areas,
        red_flags=flags,
        unchecked_flags=unchecked,
    )
