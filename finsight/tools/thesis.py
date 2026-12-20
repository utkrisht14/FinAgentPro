"""Check thesis conditions against researched figures; no model is involved."""

from datetime import datetime

from finsight.models.schemas import (
    FundamentalAnalysis,
    MarketAnalysis,
    ResearchReport,
    Scorecard,
)
from finsight.models.thesis import (
    CONDITION_METRICS,
    Condition,
    ConditionCheck,
    Evidence,
    ScoreSnapshot,
    Thesis,
)

VALUATION_METRICS = ("pe_fy", "ps_fy", "price_fcf_fy")


def fundamental_evidence(
    analysis: FundamentalAnalysis, researched_at: datetime
) -> dict[str, Evidence]:
    """Latest annual values; a missing figure is kept as None."""
    if not analysis.periods:
        return {}
    first, last = analysis.periods[0], analysis.periods[-1]
    found = {
        name: Evidence(
            value=analysis.metrics[last].get(name),
            period=last,
            researched_at=researched_at,
            estimated=name in analysis.estimated_metrics,
        )
        for name in CONDITION_METRICS
        if name not in VALUATION_METRICS
    }
    found["revenue_cagr"] = Evidence(
        value=analysis.revenue_cagr, period=f"{first} to {last}", researched_at=researched_at
    )
    return found


def valuation_evidence(market: MarketAnalysis, researched_at: datetime) -> dict[str, Evidence]:
    return {
        name: Evidence(
            value=market.valuation_metrics.get(name),
            period=market.valuation_period,
            researched_at=researched_at,
        )
        for name in VALUATION_METRICS
    }


def evidence_from(report: ResearchReport) -> dict[str, Evidence]:
    """Values for the analyses this report contains."""
    found = {}
    if report.fundamental:
        found.update(fundamental_evidence(report.fundamental, report.created_at))
    if report.market:
        found.update(valuation_evidence(report.market, report.created_at))
    return found


def check_condition(condition: Condition, evidence: dict[str, Evidence]) -> ConditionCheck:
    if condition.metric is None:
        status = condition.manual_status
        return ConditionCheck(
            condition=condition, status="can't tell" if status == "not checked" else status
        )
    item = evidence.get(condition.metric)
    if item is None or item.value is None:
        return ConditionCheck(condition=condition, status="can't tell", evidence=item)
    holds = (
        item.value >= condition.threshold
        if condition.operator == "at least"
        else item.value <= condition.threshold
    )
    return ConditionCheck(
        condition=condition, status="holding" if holds else "broken", evidence=item
    )


def check_thesis(thesis: Thesis, evidence: dict[str, Evidence]) -> list[ConditionCheck]:
    return [check_condition(c, evidence) for c in thesis.conditions]


def snapshot(run_id: str, card: Scorecard | None) -> ScoreSnapshot | None:
    if card is None or card.unavailable_reason:
        return None
    return ScoreSnapshot(
        run_id=run_id,
        last_period=card.last_period,
        ratings={a.name: a.rating for a in card.areas},
        red_flags=[f.name for f in card.red_flags],
        estimated_areas=[a.name for a in card.areas if a.estimated],
    )
