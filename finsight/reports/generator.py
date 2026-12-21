from finsight.models.schemas import ResearchReport, Scorecard
from finsight.tools.calculations import FORMULAS
from finsight.tools.capital import cash_rows, percent
from finsight.tools.market_labels import describe


def render_scorecard(card: Scorecard) -> list[str]:
    lines = ["", "## Business quality scorecard", ""]
    if card.unavailable_reason:
        return lines + [card.unavailable_reason]
    lines += [
        f"Fixed rules applied to annual figures, {card.first_period} to {card.last_period}. "
        "Not a recommendation.",
        "",
        "| Area | Area rating | Check | Result | Outcome |",
        "|---|---|---|---|---|",
    ]
    for area in card.areas:
        for check in area.checks:
            lines.append(
                f"| {area.name} | {area.rating} | {check.name} | {check.detail} | {check.status} |"
            )
    lines += ["", "### Red flags", ""]
    lines += [f"- **{f.name}**: {f.detail}" for f in card.red_flags] or ["- None found."]
    if card.unchecked_flags:
        lines.append(f"- Not checked, data missing: {', '.join(card.unchecked_flags)}")
    return lines


def render_report(report: ResearchReport) -> str:
    lines = [
        f"# {report.company.ticker} — FinSight research",
        "",
        f"**{report.company.name}** · {report.created_at:%Y-%m-%d %H:%M UTC}",
        "",
        "**SYNTHETIC DEMO — NOT ACTUAL COMPANY DATA**" if report.demo else "**Live research**",
        "",
        "## Executive summary",
        report.executive_summary,
        "",
        "## Research plan",
    ]
    lines.extend(f"- {step}" for step in report.plan)
    if report.scorecard:
        lines += render_scorecard(report.scorecard)
    if report.fundamental:
        f = report.fundamental
        mark = " (estimated)" if "operating_margin" in f.estimated_metrics else ""
        lines += [
            "",
            "## Financial performance / profitability / cash flow / balance sheet",
            "",
            "USD amounts; ratios shown as fractions. Periods are annual year-end dates.",
            "",
            f"| Period | Revenue | Operating margin{mark} | Free cash flow | Borrowings |",
            "|---|---:|---:|---:|---:|",
        ]

        def fmt(value):
            return "Unavailable" if value is None else f"{value:,.4f}"

        for period, metrics in f.metrics.items():
            lines.append(
                "| "
                + " | ".join(
                    [period]
                    + [
                        fmt(metrics.get(k))
                        for k in ("revenue", "operating_margin", "free_cash_flow", "debt")
                    ]
                )
                + " |"
            )
        lines += [
            f"\nRevenue CAGR (observed period): {fmt(f.revenue_cagr)}",
            "Every financial input retains its SEC tag, unit, period and filing in Sources / exported JSON.",
        ]
        if f.capital:
            c = f.capital
            lines += [
                "",
                "## Return on capital and capital allocation",
                "",
                f"- ROIC, latest year: {percent(c.latest_roic)}; average: {percent(c.average_roic)}",
                f"- Return on new capital ({c.new_capital_years or 'not available'}): "
                f"{percent(c.new_capital_return)}",
                f"- Change in diluted shares ({c.share_change_years or 'not available'}): "
                f"{percent(c.share_change)}",
                "",
                f"Where the cash went, {c.years[0]} to {c.years[-1]}:" if c.years else "",
                "",
                "| Use | Total | Share of operating cash flow | Years reported |",
                "|---|---:|---:|---:|",
            ]
            lines += ["| " + " | ".join(row.values()) + " |" for row in cash_rows(c)]
            lines += [""] + [f"- {note}" for note in c.notes]
    if report.market:
        lines += ["", "## Market performance and valuation"]
        for key, value in {
            **report.market.return_metrics,
            **report.market.risk_metrics,
            **report.market.valuation_metrics,
        }.items():
            name, shown, _ = describe(key, value)
            lines.append(f"- {name}: {shown}")
        if report.market.valuation_period:
            lines.append(
                f"Valuation uses the price on {str(report.market.valuation_as_of)[:10]} and the company's "
                f"figures for the fiscal year ended {report.market.valuation_period}, "
                "not the last twelve months."
            )
        if not report.market.valuation_metrics:
            lines.append(
                "Valuation multiples unavailable: time-aligned capitalization inputs are not supplied."
            )
    lines += ["", "## Cited findings"]
    findings = list(report.findings)
    if report.risk:
        lines += [f"\n### Filing risks · {report.risk.filing_type} · {report.risk.filing_date}"]
        findings += (
            report.risk.major_risks
            + report.risk.management_commentary
            + report.risk.liquidity_observations
            + report.risk.legal_or_regulatory_points
        )
    for finding in findings:
        lines.append(f"- **{finding.kind}**: {finding.text} [{'; '.join(finding.source_ids)}]")
    if report.risk and report.risk.changes:
        changes = report.risk.changes
        lines += [
            "",
            "## What changed since last year's 10-K",
            f"Fiscal {changes.current.fiscal_year or '?'} (filed {changes.current.filed}) compared "
            f"with fiscal {changes.previous.fiscal_year or '?'} (filed {changes.previous.filed}); "
            "found by comparing wording in Python.",
            "",
        ]
        for section in changes.sections:
            lines.append(
                f"- {section.name}: {len(section.new)} new, {len(section.removed)} removed, "
                f"{len(section.reworded)} reworded, {section.unchanged} unchanged paragraphs"
            )
        for finding in report.risk.change_findings:
            lines.append(f"- **{finding.kind}**: {finding.text} [{'; '.join(finding.source_ids)}]")
        lines.extend(f"- {warning}" for warning in changes.warnings)
    if report.macro:
        lines += ["", "## Macro context"]
        for name, series in report.macro.items():
            lines.append(f"- {name}: {series}")
    lines += ["", "## Limitations and missing evidence"]
    lines.extend(f"- {item}" for item in report.limitations)
    lines += ["", "## Sources"]
    for source in report.sources:
        lines.append(
            f"- `{source.id}` — [{source.label}]({source.url}); period={source.period or 'n/a'}; "
            f"tag={source.tag or 'n/a'}; unit={source.unit or 'n/a'}; filing={source.filing_date or 'n/a'}"
        )
    lines += ["", "## Calculation notes"]
    lines.extend(f"- **{name}**: {formula}" for name, formula in FORMULAS.items())
    lines += [
        "",
        "Research and education only. No trade execution or guaranteed investment advice.",
        "",
    ]
    return "\n".join(lines)
