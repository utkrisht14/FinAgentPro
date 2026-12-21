"""Checkpointed deterministic evidence pipeline followed by Deep Agent interpretation."""

import asyncio
import logging
import time
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from finsight.agents.changes import summarize_changes
from finsight.agents.evidence import evidence_briefs
from finsight.agents.models import make_model
from finsight.agents.progress import AgentProgress
from finsight.agents.research_manager import build_manager, interpret_evidence
from finsight.data.artifacts import artifact_folder
from finsight.models.schemas import (
    Company,
    Filing,
    FilingChanges,
    Finding,
    FundamentalAnalysis,
    MarketAnalysis,
    ResearchReport,
    ResearchRequest,
    RiskAnalysis,
    Source,
)
from finsight.tools.scorecard import build_scorecard

log = logging.getLogger(__name__)


class ResearchState(TypedDict, total=False):
    run_id: str
    mode: str
    request: dict
    company: dict
    plan: list[str]
    fundamental: dict | None
    market: dict | None
    filing: dict | None
    changes: dict | None  # What changed since the previous 10-K.
    macro: dict
    artifacts: dict
    activity: list[dict]
    errors: list[str]
    report: dict


def route_question(question: str) -> list[str]:
    q = question.lower()
    selected = []
    if any(k in q for k in ("revenue", "margin", "debt", "fcf", "cash", "growth", "fundamental")):
        selected.append("fundamentals")
    if any(k in q for k in ("price", "return", "volatility", "drawdown", "valuation", "market")):
        selected.append("market")
    if any(k in q for k in ("risk", "filing", "10-k", "10-q", "regulatory")):
        selected.append("risk")
    return selected or ["fundamentals", "market", "risk"]


def build_research_graph(
    settings,
    mcp,
    checkpointer,
    store=None,
    agent_checkpointer=None,
    on_event=None,
    interrupt_after=None,
):
    def event(state, agent, status, detail, duration=0):
        item = {"agent": agent, "status": status, "detail": detail, "seconds": round(duration, 2)}
        log.info(
            "run=%s agent=%s status=%s duration=%.2f", state["run_id"], agent, status, duration
        )
        if on_event:
            on_event(item)
        return state.get("activity", []) + [item]

    async def plan(state):
        request = ResearchRequest.model_validate(state["request"])
        company = await mcp.call("get_company_info", ticker=request.ticker)
        plan = [
            f"Retrieve and validate {focus} evidence for {request.ticker}"
            for focus in request.focus
        ]
        plan.append("Synthesize source-cited findings; surface missing evidence")
        return {
            "company": company,
            "plan": plan,
            "artifacts": {},
            "errors": [],
            "activity": event(
                state, "Research Manager", "complete", "Evidence collection plan created"
            ),
        }

    def collector(focus, tool_name, key):
        async def collect(state):
            request = ResearchRequest.model_validate(state["request"])
            if focus not in request.focus:
                return {key: None}
            started = time.monotonic()
            if on_event:
                on_event({"agent": tool_name, "status": "running", "detail": ""})
            args = {"ticker": request.ticker}
            if focus != "risk":
                args["years"] = request.years
            elif "10-q" in request.question.lower():
                args["form"] = "10-Q"
            try:
                result = await mcp.call(tool_name, **args)
                output = result if key == "filing" else result["analysis"]
                # Revalidate tool boundaries before committing checkpoint state.
                schema = {
                    "fundamental": FundamentalAnalysis,
                    "market": MarketAnalysis,
                    "filing": Filing,
                }[key]
                output = schema.model_validate(output).model_dump(mode="json")
                return {
                    key: output,
                    "artifacts": {**state["artifacts"], key: result["artifact"]},
                    "activity": event(
                        state,
                        tool_name,
                        "complete",
                        "MCP evidence validated",
                        time.monotonic() - started,
                    ),
                }
            except Exception as exc:
                return {
                    key: None,
                    "errors": state["errors"] + [f"{focus}: {str(exc)[:400]}"],
                    "activity": event(
                        state, tool_name, "failed", str(exc)[:300], time.monotonic() - started
                    ),
                }

        return collect

    async def changes(state):
        request = ResearchRequest.model_validate(state["request"])
        if "risk" not in request.focus or "10-q" in request.question.lower():
            return {"changes": None}
        started = time.monotonic()
        if on_event:
            on_event({"agent": "get_filing_changes", "status": "running", "detail": ""})
        try:
            found = await mcp.call("get_filing_changes", ticker=request.ticker)
            found = FilingChanges.model_validate(found).model_dump(mode="json")
            status, detail = "complete", "MCP evidence validated"
        except Exception as exc:  # The rest of the research does not depend on it.
            found = {"problem": f"Comparison with last year's 10-K unavailable: {str(exc)[:300]}"}
            status, detail = "failed", str(exc)[:300]
        return {
            "changes": found,
            "activity": event(
                state, "get_filing_changes", status, detail, time.monotonic() - started
            ),
        }

    async def macro(state):
        if "macro" not in state["request"]["focus"]:
            return {"macro": {}}
        result, errors = {}, list(state["errors"])
        for name in ("federal_funds", "treasury_10y", "cpi"):
            try:
                result[name] = await mcp.call("get_macro_series", name=name)
            except Exception as exc:
                errors.append(f"macro/{name}: {str(exc)[:300]}")
        return {"macro": result, "errors": errors}

    async def synthesize(state):
        ai_started = time.monotonic()
        request = ResearchRequest.model_validate(state["request"])
        fundamental = (
            FundamentalAnalysis.model_validate(state["fundamental"])
            if state.get("fundamental")
            else None
        )
        market = MarketAnalysis.model_validate(state["market"]) if state.get("market") else None
        risk = None
        sources = {}
        for analysis in (fundamental, market):
            if analysis:
                sources.update({s.id: s for s in analysis.sources})
        filing = Filing.model_validate(state["filing"]) if state.get("filing") else None
        found = state.get("changes") or {}
        compared = FilingChanges.model_validate(found) if "ticker" in found else None
        if filing:
            filing_sources = [
                Source(
                    id=f"filing:{filing.ticker}:{filing.accession}:{name}",
                    url=filing.url,
                    label=name,
                    filing_date=filing.filed,
                    form=filing.form,
                )
                for name in filing.sections
            ]
            sources.update({s.id: s for s in filing_sources})
            risk = RiskAnalysis(
                ticker=request.ticker,
                filing_type=filing.form,
                filing_date=filing.filed.isoformat(),
                source_sections=list(filing.sections),
                sources=filing_sources,
                warnings=filing.warnings,
            )
            if compared:
                risk.changes = compared
                risk.warnings += compared.warnings
                for side, label in ((compared.current, "latest"), (compared.previous, "previous")):
                    for section in compared.sections:
                        source = Source(
                            id=f"filing:{filing.ticker}:{side.accession}:{section.name}",
                            url=side.url,
                            label=f"{section.name} · {label} 10-K, fiscal {side.fiscal_year}",
                            filing_date=side.filed,
                            form=side.form,
                            accession=side.accession,
                        )
                        sources.setdefault(source.id, source)
                        if side is compared.previous:
                            risk.sources.append(source)
            elif "problem" in found:
                risk.warnings.append(found["problem"])
        for name, series in state.get("macro", {}).items():
            if series.get("source"):
                source = Source(
                    id=f"fred:{name}",
                    url=series["source"],
                    label=series["series"],
                    unit=series.get("unit"),
                )
                sources[source.id] = source
        activity = list(state["activity"])
        limitations = list(state["errors"])
        for analysis in (fundamental, market, risk):
            if analysis:
                limitations.extend(analysis.warnings)
        findings = []
        in_short = None
        if settings.mode == "demo":
            summary = (
                "Synthetic demonstration of the research workflow. The example data illustrates "
                "financial trends and market risk calculations; it does not describe actual company performance."
            )
            if risk and risk.sources:
                risk.major_risks = [
                    Finding(
                        text=filing.sections.get("Risk Factors", "Synthetic filing."),
                        kind="source_fact",
                        source_ids=[risk.sources[0].id],
                    )
                ]
            limitations.append(
                "Demo uses deterministic templates, not LLM planning, interpretation or summarization."
            )
            activity = event(state, "Synthesis", "complete", "Deterministic demo template (no LLM)")
        else:
            progress = AgentProgress(on_event)
            progress.start("delegation")
            # Runs alongside the specialists; a failure only loses the short summary.
            in_short = (
                asyncio.create_task(summarize_changes(make_model(settings), compared))
                if compared
                else None
            )
            try:
                tools = await mcp.agent_tools(settings.mode, request.ticker)
                manager = build_manager(
                    make_model(settings),
                    tools,
                    settings.data_dir,
                    store,
                    artifact_folder(settings.mode, request.ticker),
                    agent_checkpointer,
                    evidence_briefs(fundamental, market, filing, compared),
                    progress,
                )
                evidence = {
                    "request": request.model_dump(),
                    "company": state["company"],
                    "artifacts": {k: f"/artifacts/{v}" for k, v in state["artifacts"].items()},
                    "evidence_index": {
                        "fundamental_periods": fundamental.periods if fundamental else [],
                        "filing_sections": risk.source_sections if risk else [],
                        "instruction": "Specialists already hold this evidence; delegate with a short task.",
                    },
                    "sources": [{"id": s.id, "label": s.label} for s in sources.values()],
                    "macro": state.get("macro"),
                    "limitations": limitations,
                }
                narrative, agent_activity = await interpret_evidence(
                    manager, evidence, state["run_id"], progress
                )
                progress.finish_open("complete", "Report ready")
                steps = progress.items
                activity.extend(steps[name] for name in ("delegation",) if name in steps)
                activity.extend(agent_activity)
                activity.extend(steps[name] for name in ("Synthesis",) if name in steps)
                summary = narrative.executive_summary
                findings = narrative.fundamental_findings + narrative.market_findings
                findings += narrative.strengths + narrative.concerns
                if fundamental:
                    fundamental.strengths, fundamental.concerns = (
                        narrative.strengths,
                        narrative.concerns,
                    )
                if market:
                    market.observations = narrative.market_findings
                if risk:
                    risk.major_risks = narrative.risk_findings
                    risk.management_commentary = narrative.management_commentary
                    risk.liquidity_observations = narrative.liquidity_observations
                    risk.legal_or_regulatory_points = narrative.legal_or_regulatory_points
                limitations.extend(narrative.limitations)
            except Exception as exc:
                log.exception("run=%s agent synthesis failed", state["run_id"])
                summary = "Evidence collected. AI interpretation could not be completed; review the validated data and limitations."
                limitations.append(f"AI interpretation failed: {str(exc)[:400]}")
                progress.finish_open("failed", "AI interpretation unavailable")
                activity = list(state["activity"]) + list(progress.items.values())
                if not any(item["status"] == "failed" for item in activity):
                    activity += event(
                        {**state, "activity": []},
                        "Synthesis",
                        "failed",
                        "AI interpretation unavailable",
                    )
        if in_short:
            try:
                risk.change_findings = await in_short
            except Exception as exc:
                log.warning("run=%s change summary failed: %s", state["run_id"], exc)
                limitations.append(
                    f"The short summary of changes since last year failed: {str(exc)[:200]}"
                )
        company = Company.model_validate(state["company"])
        report = ResearchReport(
            run_id=state["run_id"],
            request=request,
            company=company,
            demo=settings.mode == "demo",
            executive_summary=summary,
            fundamental=fundamental,
            market=market,
            risk=risk,
            findings=findings,
            sources=list(sources.values()),
            limitations=list(dict.fromkeys(limitations)),
            artifacts=state["artifacts"],
            activity=activity,
            duration_seconds=round(
                sum(item.get("seconds") or 0 for item in state["activity"])
                + time.monotonic()
                - ai_started,
                1,
            ),
            plan=state["plan"],
            macro=state.get("macro", {}),
            scorecard=build_scorecard(company, fundamental) if fundamental else None,
        )
        return {"report": report.model_dump(mode="json"), "activity": activity}

    graph = StateGraph(ResearchState)
    nodes = [
        ("plan", plan),
        ("fundamentals", collector("fundamentals", "get_fundamentals", "fundamental")),
        ("market", collector("market", "get_market_analysis", "market")),
        ("filing", collector("risk", "get_filing_evidence", "filing")),
        ("changes", changes),
        ("macro", macro),
        ("synthesize", synthesize),
    ]
    previous = START
    for name, function in nodes:
        graph.add_node(name, function)
        graph.add_edge(previous, name)
        previous = name
    graph.add_edge(previous, END)
    return graph.compile(checkpointer=checkpointer, interrupt_after=interrupt_after)
