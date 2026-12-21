"""Factual peer comparison with explicit fiscal calendars and evidence references."""

from datetime import date

from pydantic import Field

from finsight.models.schemas import Company, Model, ResearchReport, ResearchRequest, Source
from finsight.tools.labels import describe


class ComparisonRow(Model):
    metric: str
    unit: str
    left_value: float | None
    right_value: float | None
    left_period: str
    right_period: str
    left_sources: list[str] = Field(default_factory=list)
    right_sources: list[str] = Field(default_factory=list)
    left_estimated: bool = False
    right_estimated: bool = False


class ComparisonReport(Model):
    left_ticker: str
    right_ticker: str
    left_run_id: str
    right_run_id: str
    demo: bool
    rows: list[ComparisonRow]
    warnings: list[str]
    sources: list[Source]
    # ticker -> metric -> fiscal year end -> value, for the comparison charts.
    history: dict[str, dict[str, dict[str, float | None]]] = Field(default_factory=dict)


METRICS = {
    "revenue": ("USD", ["revenue"]),
    "revenue_growth": ("fraction", ["revenue"]),
    "operating_margin": ("fraction", ["operating_income", "revenue"]),
    "net_margin": ("fraction", ["net_income", "revenue"]),
    "free_cash_flow": ("USD", ["operating_cash_flow", "capex"]),
    "fcf_margin": ("fraction", ["operating_cash_flow", "capex", "revenue"]),
    "cash": ("USD", ["cash"]),
    "debt": ("USD", ["short_term_debt", "long_term_debt"]),
    "debt_to_equity": ("multiple", ["short_term_debt", "long_term_debt", "equity"]),
}


HISTORY = ("revenue", "operating_margin", "fcf_margin", "roic")


def yearly(report: ResearchReport) -> dict[str, dict[str, float | None]]:
    if not report.fundamental:
        return {}
    return {
        metric: {
            period: values.get(metric) for period, values in report.fundamental.metrics.items()
        }
        for metric in HISTORY
    }


def compare_reports(left: ResearchReport, right: ResearchReport) -> ComparisonReport:
    if left.company.ticker == right.company.ticker:
        raise ValueError("Choose two different companies.")
    if left.demo != right.demo:
        raise ValueError("Synthetic and live research cannot be compared.")
    warnings, rows = [], []
    periods = []
    for report in (left, right):
        periods.append(
            {
                date.fromisoformat(end).year: end
                for end in (report.fundamental.periods if report.fundamental else [])
            }
        )
    common = sorted(set(periods[0]) & set(periods[1]))
    if not common:
        warnings.append(
            "No common annual reporting year is available. Financial comparison is unavailable."
        )
    else:
        year = common[-1]
        lp, rp = periods[0][year], periods[1][year]
        gap = abs((date.fromisoformat(lp) - date.fromisoformat(rp)).days)
        if gap > 184:
            warnings.append(
                "Fiscal year ends differ by more than six months; financial comparison skipped."
            )
        else:
            if lp != rp:
                warnings.append(
                    f"Different fiscal calendars: {left.company.ticker} ended {lp}; "
                    f"{right.company.ticker} ended {rp}. These are not coterminous periods."
                )
            for metric, (unit, fields) in METRICS.items():
                values = [
                    report.fundamental.metrics[p].get(metric)
                    for report, p in ((left, lp), (right, rp))
                ]
                citations = []
                for report, period in ((left, lp), (right, rp)):
                    ends = [period]
                    if metric == "revenue_growth":
                        index = report.fundamental.periods.index(period)
                        if index:
                            ends.append(report.fundamental.periods[index - 1])
                    citations.append(
                        [
                            s.id
                            for s in report.fundamental.sources
                            if any(f":{end}:" in s.id for end in ends)
                            and any(s.id.endswith(":" + field) for field in fields)
                        ]
                    )
                    # Synthetic source IDs use year labels, but still cite exact fixture IDs.
                    if report.demo:
                        citations[-1] = [
                            s.id
                            for s in report.fundamental.sources
                            if s.period in {str(date.fromisoformat(e).year) for e in ends}
                            and any(s.id.endswith(":" + field) for field in fields)
                        ]
                rows.append(
                    ComparisonRow(
                        metric=metric,
                        unit=unit,
                        left_value=values[0],
                        right_value=values[1],
                        left_period=lp,
                        right_period=rp,
                        left_sources=citations[0],
                        right_sources=citations[1],
                        left_estimated=metric in left.fundamental.estimated_metrics,
                        right_estimated=metric in right.fundamental.estimated_metrics,
                    )
                )
            for report in (left, right):
                if report.fundamental.estimated_metrics:
                    warnings.append(
                        f"{report.company.ticker} does not report operating income. Its operating "
                        "margin is estimated from pre-tax income + interest expense, so compare "
                        "it with care."
                    )
    for metric in ("pe_fy", "ps_fy", "pb_fy", "price_fcf_fy"):
        if left.market and right.market:
            rows.append(
                ComparisonRow(
                    metric=metric,
                    unit="multiple",
                    left_value=left.market.valuation_metrics.get(metric),
                    right_value=right.market.valuation_metrics.get(metric),
                    left_period=f"{left.market.valuation_period} / quote {left.market.valuation_as_of}",
                    right_period=f"{right.market.valuation_period} / quote {right.market.valuation_as_of}",
                    left_sources=[s.id for s in left.market.sources],
                    right_sources=[s.id for s in right.market.sources],
                )
            )
    warnings.extend(
        [
            "Financial metrics are side-by-side evidence, not an overall ranking or investment recommendation.",
            "Valuation rows use each report's disclosed fiscal denominator and quote timestamp; check dates before interpreting differences.",
        ]
    )
    return ComparisonReport(
        left_ticker=left.company.ticker,
        right_ticker=right.company.ticker,
        left_run_id=left.run_id,
        right_run_id=right.run_id,
        demo=left.demo,
        rows=rows,
        warnings=warnings,
        sources=list({s.id: s for s in left.sources + right.sources}.values()),
        history={left.company.ticker: yearly(left), right.company.ticker: yearly(right)},
    )


def render_comparison(report: ComparisonReport) -> str:
    lines = [
        f"# {report.left_ticker} vs {report.right_ticker}",
        "",
        "SYNTHETIC DEMO" if report.demo else "Evidence-based financial comparison",
        "",
        f"| Measure | {report.left_ticker} | {report.right_ticker} | Periods (left / right) |",
        "|---|---:|---:|---|",
    ]
    for row in report.rows:
        name, left, _ = describe(row.metric, row.left_value)
        right = describe(row.metric, row.right_value)[1]
        left += " (estimated)" if row.left_estimated else ""
        right += " (estimated)" if row.right_estimated else ""
        lines.append(f"| {name} | {left} | {right} | {row.left_period} / {row.right_period} |")
    lines += ["", "## Coverage notes"] + [f"- {w}" for w in report.warnings]
    lines += ["", "## Row evidence"]
    lines += [
        f"- {describe(r.metric, None)[0]}: left [{', '.join(r.left_sources)}]; right [{', '.join(r.right_sources)}]"
        for r in report.rows
    ]
    lines += ["", "## Sources"] + [f"- {s.id}: [{s.label}]({s.url})" for s in report.sources]
    return "\n".join(lines)


async def create_comparison(settings, report: ResearchReport, peer: str):
    from finsight.runtime import research

    mode = "demo" if report.demo else "live"
    settings = settings.model_copy(update={"mode": mode})
    peer = Company.valid_ticker(peer)
    if peer == report.company.ticker:
        raise ValueError("Choose a different peer ticker.")
    if report.fundamental is None:
        report = await research(
            settings,
            ResearchRequest(
                ticker=report.company.ticker,
                years=report.request.years,
                focus=["fundamentals", "market"],
                question="Retrieve fundamentals and market evidence for a peer comparison.",
            ),
        )
    other = await research(
        settings,
        ResearchRequest(
            ticker=peer,
            years=report.request.years,
            focus=["fundamentals", "market"],
            question=f"Compare financial performance and valuation with {report.company.ticker}.",
        ),
    )
    return compare_reports(report, other)
