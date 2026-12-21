import asyncio

import pandas as pd
import plotly.express as px
import streamlit as st

from finsight.activity import activity_rows, duration, progress_line
from finsight.agents.chat import answer, persistence_intent
from finsight.companies_ui import companies_panel
from finsight.company_search import company_search
from finsight.comparison_ui import comparison_panel, comparison_target, create_comparison
from finsight.config import Settings
from finsight.digest_ui import digest_panel, email_panel
from finsight.errors import error_message
from finsight.memory.manager import MemoryManager
from finsight.models.schemas import PriceHistory, ResearchReport, ResearchRequest
from finsight.reports.generator import render_report
from finsight.runtime import approval, pending_approvals, run_research
from finsight.scorecard_ui import scorecard_panel
from finsight.style import (
    Citations,
    esc,
    figures_table,
    finding_html,
    footer,
    key_figures,
    masthead,
    report_header,
    section,
)
from finsight.thesis_ui import review_note, thesis_panel
from finsight.tools.calculations import FORMULAS
from finsight.tools.capital import cash_rows, percent
from finsight.tools.market_labels import describe

COLORS = ["#1b365d", "#5b7fa6", "#b08d57", "#6b8f71"]


def amount(value, percent=False):
    if value is None:
        return "—"
    if percent:
        return f"{value:.1%}"
    return f"${value / 1e9:,.1f}B" if abs(value) >= 1e9 else f"${value:,.0f}"


def label(column: str) -> str:
    """net_income -> Net income, for chart legends."""
    return column.replace("_", " ").capitalize().replace("Roic", "ROIC").replace("Eps", "EPS")


def chart(frame, columns, title, percent=False):
    names = {c: label(c) for c in columns}
    frame = frame.rename(columns=names)
    figure = px.line(
        frame,
        x="Period",
        y=list(names.values()),
        color_discrete_sequence=COLORS,
        markers=True,
        title=title,
    )
    figure.update_layout(
        height=330,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font_family="Segoe UI, Helvetica Neue, Arial, sans-serif",
        font_color="#1c2127",
        title_font=dict(family="Georgia, serif", size=16),
        margin=dict(l=8, r=8, t=48, b=15),
        legend_title_text="",
        legend=dict(orientation="h", y=-0.2),
        xaxis_title=None,
        yaxis_title=None,
    )
    if len(frame) and isinstance(frame["Period"].iloc[0], str):
        figure.update_xaxes(type="category")
    figure.update_yaxes(tickformat=".0%" if percent else ".3s", gridcolor="#e8e9e6")
    st.plotly_chart(figure, width="stretch")


def market_table(metrics: dict) -> None:
    rows = []
    for key, value in metrics.items():
        name, value, meaning = describe(key, value)
        rows.append({"Measure": name, "Value": value, "What it means": meaning})
    st.dataframe(
        pd.DataFrame(rows),
        hide_index=True,
        width="stretch",
        column_config={
            "Measure": st.column_config.TextColumn(width="medium"),
            "Value": st.column_config.TextColumn(width="small"),
            "What it means": st.column_config.TextColumn(width="large"),
        },
    )


def queue_action(settings, action):
    action_id, _ = approval(settings, action=action)
    st.session_state["pending_action"] = action_id
    st.session_state["review_notice"] = True
    st.rerun()


def approval_panel(settings):
    pending = pending_approvals(settings)
    if not pending:
        return
    st.subheader("Review a persistent change")
    if st.session_state.pop("review_notice", False):
        st.toast("Not saved yet. Approve or reject the change at the top of the page.")
    for action_id, state in pending.items():
        action = state["action"]
        with st.container(border=True):
            st.markdown(f"**{action['kind'].replace('_', ' ').title()}**")
            if action["kind"] == "save_report":
                report = ResearchReport.model_validate(action["report"])
                st.write(f"Save research for {report.company.ticker} · run {report.run_id[:8]}")
                with st.expander("Review full report"):
                    st.markdown(render_report(report))
            elif action["kind"] in ("save_thesis", "add_journal_entry"):
                review_note(action)
            else:
                st.json(action)
            cols = st.columns([1, 1, 5])
            for col, label, decision in ((cols[0], "Approve", True), (cols[1], "Reject", False)):
                if col.button(
                    label, key=f"{label}:{action_id}", type="primary" if decision else "secondary"
                ):
                    _, result = approval(settings, action_id=action_id, decision=decision)
                    st.session_state["flash"] = result.get("result", "Decision recorded")
                    st.rerun()


def main():
    st.set_page_config(page_title="FinSight · Research workspace", page_icon="◈", layout="wide")
    settings = Settings().prepare()
    memory = MemoryManager(settings.data_dir)
    prefs = memory.preferences()
    with st.sidebar:
        st.markdown("### New research")
        mode = st.selectbox(
            "Data mode",
            ["Demo · offline", "Live · SEC + market"],
            index=0 if settings.mode == "demo" else 1,
        )
        settings.mode = "demo" if mode.startswith("Demo") else "live"
        ticker = company_search(settings, "Company", "MSFT", key="company")
        years = st.select_slider("Annual periods", options=list(range(3, 11)), value=prefs.years)
        focus = st.multiselect(
            "Research focus",
            ["fundamentals", "market", "risk", "macro"],
            default=["fundamentals", "market", "risk"],
        )
        question = st.text_area(
            "Research question",
            value="Analyse long-term growth, cash generation and major risks.",
            height=100,
        )
        run = st.button("Run research →", type="primary", width="stretch", disabled=not focus)
        # "Research again" on My companies: same settings, that company.
        again = st.session_state.pop("research_ticker", None)
        if again and focus:
            ticker, run = again, True
        st.caption("Annual USD financials · Adjusted daily prices")
        st.divider()
        st.caption(f"Model: {settings.llm_provider} / {settings.llm_model}")
        with st.expander("Connection setup"):
            st.write(
                "Live mode needs SEC_USER_AGENT and a running Ollama model, or a hosted LLM key. Configure .env; optional macro needs FRED_API_KEY."
            )
    masthead(settings.mode == "demo")
    if settings.mode == "demo":
        st.caption(
            "Demo mode: every figure, price and filing excerpt is synthetic. No AI or API key is used."
        )
    # A fixed slot: notices coming and going must not reset the selected tab below.
    with st.container():
        if "flash" in st.session_state:
            st.success(st.session_state.pop("flash"))
        if run:
            try:
                request = ResearchRequest(
                    ticker=ticker, years=years, focus=focus, question=question
                )
                with st.status("Research in progress", expanded=True) as status:
                    lines = {}

                    def update(item):
                        # One line per step, updated in place when the step finishes.
                        if item["agent"] not in lines:
                            lines[item["agent"]] = st.empty()
                        lines[item["agent"]].markdown(progress_line(item))

                    report = run_research(settings, request, on_event=update)
                    st.session_state["report"] = report.model_dump(mode="json")
                    st.session_state["chat"] = []
                    target = comparison_target(question, report.company.ticker)
                    if target:
                        comparison = asyncio.run(create_comparison(settings, report, target))
                        st.session_state["comparison"] = comparison.model_dump(mode="json")
                        st.session_state["flash"] = "Comparison ready in the Comparison tab."
                    status.update(label="Research ready", state="complete", expanded=False)
            except Exception as exc:
                st.error(
                    f"Research could not finish: {error_message(exc, 450)}. A saved run may be resumed below."
                )
        approval_panel(settings)
    report = (
        ResearchReport.model_validate(st.session_state["report"])
        if "report" in st.session_state
        else None
    )
    estimated = report.fundamental.estimated_metrics if report and report.fundamental else []
    if report:
        report_header(report)
    companies_tab, *tabs = st.tabs(
        [
            "My companies",
            "Overview",
            "Scorecard",
            "My thesis",
            "Digest",
            "Financials",
            "Valuation",
            "Filing risks",
            "Chat",
            "Activity",
            "Sources",
            "Library",
            "Comparison",
        ]
    )
    with companies_tab:
        companies_panel(settings, memory, queue_action)
    with tabs[0]:
        if report:
            research_note(settings, report)
        else:
            st.info(
                "Run research from the sidebar to see a research note here, or open a saved "
                "report from My companies or Library."
            )
    with tabs[1]:
        scorecard_panel(report)
    with tabs[2]:
        thesis_panel(settings, memory, report, queue_action)
    with tabs[3]:
        digest_panel(settings, memory)
        email_panel(settings, memory)
    with tabs[4]:
        if report and report.fundamental:
            frame = (
                pd.DataFrame.from_dict(report.fundamental.metrics, orient="index")
                .astype(float)  # A figure missing in every year must still plot.
                .rename_axis("Period")
                .reset_index()
                .rename(columns={k: f"{k} (estimated)" for k in estimated})
            )
            margin = "operating_margin" + (" (estimated)" if estimated else "")
            left, right = st.columns(2)
            with left:
                chart(frame, ["revenue", "net_income"], "Revenue & net income · USD")
                chart(frame, ["free_cash_flow", "operating_cash_flow"], "Cash generation · USD")
            with right:
                chart(frame, [margin, "net_margin"], "Profitability", True)
                chart(frame, ["debt", "cash"], "Borrowings & cash · USD")
            st.caption(
                "Monetary totals: USD. Diluted EPS: USD/share. Diluted shares: share count. Margins and growth: fractions."
            )
            if estimated:
                st.caption(
                    "This company does not report operating income. Columns marked estimated use "
                    "pre-tax income + interest expense, which can include investment gains and "
                    "other non-operating items."
                )
            if report.fundamental.capital:
                show_capital(report.fundamental.capital, frame, "roic" in estimated)
                st.markdown("#### All yearly figures")
            st.dataframe(frame, width="stretch", hide_index=True)
            st.download_button(
                "Download financial metrics CSV",
                frame.to_csv(index=False),
                file_name="financial_metrics.csv",
                mime="text/csv",
            )
        else:
            st.info("Run research with Fundamentals selected to see annual financials.")
    with tabs[5]:
        if report and report.market:
            reference = report.artifacts.get("market")
            if reference:
                try:
                    root = settings.data_dir / "artifacts"
                    history = PriceHistory.model_validate_json(
                        (root / reference).read_text(encoding="utf-8")
                    )
                    frame = pd.DataFrame([p.model_dump() for p in history.prices]).rename(
                        columns={"date": "Period"}
                    )
                    chart(frame, ["close"], "Share price · adjusted daily close, USD")
                except (OSError, ValueError):
                    st.warning(
                        "The original price artifact is unavailable. Saved metrics remain visible."
                    )
            st.subheader("Returns and risk")
            market_table({**report.market.return_metrics, **report.market.risk_metrics})
            st.caption("Based on adjusted daily closing prices, so dividends are included.")
            st.subheader("Valuation")
            market_table(report.market.valuation_metrics)
            st.caption(
                f"Price on {str(report.market.valuation_as_of or 'an unknown date')[:10]} divided by the "
                f"company's figures for the fiscal year ended "
                f"{report.market.valuation_period or 'on an unknown date'}. They use that full "
                "fiscal year, not the last twelve months."
            )
            for warning in report.market.warnings:
                st.caption(warning)
        else:
            st.info("Run research with Market selected to see price history and risk metrics.")
    with tabs[6]:
        if report and report.risk:
            st.subheader(f"{report.risk.filing_type} · filed {report.risk.filing_date}")
            if report.risk.changes:
                show_changes(report.risk, {source.id: source for source in report.sources})
                st.markdown("#### Risks in the latest filing")
            for finding in (
                report.risk.major_risks
                + report.risk.management_commentary
                + report.risk.liquidity_observations
                + report.risk.legal_or_regulatory_points
            ):
                with st.container(border=True):
                    st.caption(finding.kind.replace("_", " ").upper())
                    st.write(finding.text)
                    st.caption("Sources: " + ", ".join(finding.source_ids))
            if not report.risk.major_risks:
                st.info(
                    "No validated AI risk findings available. See the filing artifact and coverage limitations."
                )
            st.caption("Sections identified: " + ", ".join(report.risk.source_sections))
        else:
            st.info("Run research with Risk selected to inspect filing evidence.")
    with tabs[7]:
        if report:
            st.caption(
                "Follow-ups use this research run. Live conversations are checkpointed and older messages are summarized when needed."
            )
            shown = st.session_state.get("chat", [])
            for message in shown:
                with st.chat_message(message["role"]):
                    st.markdown(message["content"])
            topics = "cash flow, margins or what the 10-Ks say…"
            hint = f"Ask a follow-up, or about {topics}" if shown else f"Ask about {topics}"
            prompt = st.chat_input(hint)
            if prompt:
                target = comparison_target(prompt, report.company.ticker)
                if target:
                    try:
                        with st.spinner("Comparing company evidence…"):
                            result = asyncio.run(create_comparison(settings, report, target))
                        st.session_state["comparison"] = result.model_dump(mode="json")
                        st.session_state.setdefault("chat", []).extend(
                            [
                                {"role": "user", "content": prompt},
                                {
                                    "role": "assistant",
                                    "content": f"Compared {result.left_ticker} with {result.right_ticker}. Open the Comparison tab for the table, fiscal dates and sources.",
                                },
                            ]
                        )
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Comparison unavailable: {error_message(exc, 350)}")
                    return
                proposal = persistence_intent(report, prompt)
                if proposal:
                    st.session_state.setdefault("chat", []).extend(
                        [
                            {"role": "user", "content": prompt},
                            {
                                "role": "assistant",
                                "content": "Review the proposed change above and choose Approve or Reject.",
                            },
                        ]
                    )
                    queue_action(settings, proposal)
                try:
                    with st.status("Reviewing the evidence…") as status:
                        response = asyncio.run(
                            answer(
                                settings,
                                report,
                                prompt,
                                on_status=lambda text, box=status: box.update(label=text),
                            )
                        )
                    st.session_state.setdefault("chat", []).extend(
                        [
                            {"role": "user", "content": prompt},
                            {"role": "assistant", "content": response},
                        ]
                    )
                    st.rerun()
                except Exception as exc:
                    st.error(f"Follow-up unavailable: {error_message(exc, 300)}")
        else:
            st.info("Complete a research run to start an evidence-based conversation.")
    with tabs[8]:
        if report:
            if report.duration_seconds is not None:
                note = (
                    "" if report.demo else " Analysis steps run together, so their times overlap."
                )
                st.caption(f"Total time: {duration(report.duration_seconds)}.{note}")
            st.dataframe(activity_rows(report.activity), hide_index=True, width="stretch")
            with st.expander("Technical details"):
                st.caption(f"Run {report.run_id} · checkpoints stored in SQLite")
                st.json(report.artifacts, expanded=False)
            if report.demo:
                st.info(
                    "Demo runs the same steps on made-up data, without AI. In live mode, AI specialists also analyse the results."
                )
    with tabs[9]:
        if report:
            st.dataframe(
                pd.DataFrame([s.model_dump(mode="json") for s in report.sources]),
                hide_index=True,
                width="stretch",
            )
        st.subheader("Calculation definitions")
        for name, formula in FORMULAS.items():
            st.markdown(f"**{name}** — {formula}")
    with tabs[10]:
        left, right = st.columns(2)
        with left:
            st.subheader("Watchlist & preferences")
            st.write(", ".join(memory.watchlist()) or "Your watchlist is empty.")
            if report and st.button(f"Add {report.company.ticker} to watchlist…"):
                queue_action(settings, {"kind": "add_watchlist", "ticker": report.company.ticker})
            for symbol in memory.watchlist():
                if st.button(f"Remove {symbol}…", key=f"remove:{symbol}"):
                    queue_action(settings, {"kind": "remove_watchlist", "ticker": symbol})
            if st.button("Save current period preference…"):
                queue_action(
                    settings,
                    {"kind": "preferences", "preferences": {**prefs.model_dump(), "years": years}},
                )
            st.subheader("Saved research")
            for saved in memory.reports():
                cols = st.columns([3, 1])
                if cols[0].button(
                    f"Open {saved['ticker']} · {saved['run_id'][:8]}", key="open:" + saved["run_id"]
                ):
                    st.session_state["report"] = memory.load_report(saved["run_id"]).model_dump(
                        mode="json"
                    )
                    st.session_state["chat"] = []
                    st.rerun()
                if cols[1].button("Delete…", key="delete:" + saved["run_id"]):
                    queue_action(settings, {"kind": "delete_report", "run_id": saved["run_id"]})
        with right:
            st.subheader("Resume a checkpoint")
            st.caption(
                "Research checkpoints are automatic recovery state. Library reports are saved only after approval."
            )
            for saved in memory.runs():
                if st.button(
                    f"{saved['ticker']} · {saved['status']} · {saved['id'][:8]}",
                    key="resume:" + saved["id"],
                ):
                    try:
                        with st.spinner("Loading checkpoint…"):
                            loaded = run_research(settings, run_id=saved["id"])
                        st.session_state["report"] = loaded.model_dump(mode="json")
                        st.session_state["chat"] = []
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Could not resume: {error_message(exc, 300)}")
    with tabs[11]:
        comparison_panel(settings, report)
    footer()


SHOWN_CHANGES = 25  # Per list; a heavily rewritten filing can change hundreds of paragraphs.


def _plain(text: str) -> str:
    return text.replace("$", r"\$")  # Two $ signs would show as a formula.


def filing_name(filing) -> str:
    year = f"fiscal {filing.fiscal_year} " if filing.fiscal_year else ""
    return f"the {year}10-K filed {filing.filed}"


def show_changes(risk, sources: dict) -> None:
    """What changed since last year's 10-K: Python's comparison, then the AI's short summary."""
    changes = risk.changes
    st.markdown("#### What changed since last year's 10-K")
    st.caption(
        f"T{filing_name(changes.current)[1:]} compared with "
        f"{filing_name(changes.previous)}. "
        "Found by comparing wording in Python; changes in numbers alone are ignored."
    )
    if changes.sections:
        st.dataframe(
            [
                {
                    "Section": part.name,
                    "New": len(part.new),
                    "Removed": len(part.removed),
                    "Reworded": len(part.reworded),
                    "Unchanged": part.unchanged,
                }
                for part in changes.sections
            ],
            hide_index=True,
        )
    for finding in risk.change_findings:
        with st.container(border=True):
            st.caption("IN SHORT · AI SUMMARY")
            st.markdown(_plain(finding.text))
            labels = [sources[i].label if i in sources else i for i in finding.source_ids]
            st.caption("Sources: " + ", ".join(labels))
    for part in changes.sections:
        for kind, items in (("new", part.new), ("removed", part.removed)):
            if items:
                with st.expander(f"{part.name} · {len(items)} {kind}"):
                    for text in items[:SHOWN_CHANGES]:
                        st.markdown(f"- {_plain(text)}")
                    if len(items) > SHOWN_CHANGES:
                        st.caption(f"And {len(items) - SHOWN_CHANGES} more.")
        if part.reworded:
            with st.expander(f"{part.name} · {len(part.reworded)} reworded"):
                for pair in part.reworded[:SHOWN_CHANGES]:
                    st.markdown(f"**Before:** {_plain(pair.before)}")
                    st.markdown(f"**Now:** {_plain(pair.after)}")
                    st.divider()
                if len(part.reworded) > SHOWN_CHANGES:
                    st.caption(f"And {len(part.reworded) - SHOWN_CHANGES} more.")
    for warning in changes.warnings:
        st.caption(warning)


def show_capital(capital, frame, estimated: bool) -> None:
    """ROIC and where the cash went; every number is calculated in Python from SEC figures."""
    st.markdown("#### Return on capital and capital allocation")
    roic = "roic (estimated)" if estimated else "roic"
    columns = st.columns(4)
    columns[0].metric("ROIC, latest year", percent(capital.latest_roic))
    columns[1].metric("ROIC, average", percent(capital.average_roic))
    columns[2].metric(
        "Return on new capital",
        percent(capital.new_capital_return),
        help=f"Extra after-tax operating profit / extra invested capital, {capital.new_capital_years or 'not available'}.",
    )
    columns[3].metric(
        "Change in share count",
        percent(capital.share_change),
        help=f"Diluted shares, {capital.share_change_years or 'not available'}. Negative means fewer shares.",
    )
    st.caption(
        "ROIC = operating income after tax / average (equity + debt − cash). It needs the year "
        "before, so the first year is empty. Calculated in Python from SEC figures, no AI."
    )
    left, right = st.columns(2)
    with left:
        chart(frame, [roic], "Return on invested capital", True)
    with right:
        chart(frame, ["stock_comp_to_revenue"], "Stock-based pay / revenue", True)
    if capital.years:
        st.markdown(f"**Where the cash went, {capital.years[0]} to {capital.years[-1]}**")
    st.dataframe(cash_rows(capital), hide_index=True, width="stretch")
    for note in capital.notes:
        st.caption(note)


NOTE_RISKS = 4  # The rest stay in the Filing risks tab.


def research_note(settings, report) -> None:
    """The report laid out as a research note: summary and cited findings, key figures beside."""
    cites = Citations(report.sources)
    main, side = st.columns([2.6, 1], gap="large")
    with main:
        st.markdown(
            f'<div class="lede">{esc(report.executive_summary)}</div>', unsafe_allow_html=True
        )
        changes = report.risk.change_findings if report.risk else []
        if changes:
            section("What changed since last year's 10-K")
            st.markdown(
                "".join(
                    f'<div class="changed">{esc(f.text)}{cites.marks(f.source_ids)}</div>'
                    for f in changes
                ),
                unsafe_allow_html=True,
            )
        if report.findings:
            section("Findings")
            st.markdown(
                "".join(finding_html(f, cites) for f in report.findings), unsafe_allow_html=True
            )
        risks = report.risk.major_risks[:NOTE_RISKS] if report.risk else []
        if risks:
            section("Main risks in the filing")
            st.markdown("".join(finding_html(f, cites) for f in risks), unsafe_allow_html=True)
            if len(report.risk.major_risks) > NOTE_RISKS:
                st.caption("More in the Filing risks tab.")
        if cites.order:
            section("Sources")
            st.markdown(cites.listing(), unsafe_allow_html=True)
        with st.expander(f"Limitations and data coverage ({len(report.limitations)})"):
            for limitation in report.limitations:
                st.write("• " + limitation)
        with st.expander("Research plan"):
            for i, step in enumerate(report.plan, 1):
                st.write(f"{i}. {step}")
        if report.macro:
            with st.expander("Macro context"):
                st.json(report.macro)
    with side:
        section("Key figures")
        st.markdown(figures_table(key_figures(report)), unsafe_allow_html=True)
        estimated = report.fundamental.estimated_metrics if report.fundamental else []
        st.caption(
            "Latest fiscal year. Calculated in Python from SEC filings and market data."
            + (
                " Operating margin is estimated from pre-tax income + interest expense."
                if "operating_margin" in estimated
                else ""
            )
        )
        card = report.scorecard
        if card and card.areas:
            section("Scorecard")
            st.markdown(
                figures_table([(area.name, area.rating) for area in card.areas]),
                unsafe_allow_html=True,
            )
        st.caption("No price target or buy/sell rating.")
        section("Export")
        st.download_button(
            "Markdown report",
            render_report(report),
            file_name=f"{report.company.ticker}_research.md",
            mime="text/markdown",
            width="stretch",
        )
        st.download_button(
            "Evidence JSON",
            report.model_dump_json(indent=2),
            file_name=f"{report.company.ticker}_evidence.json",
            mime="application/json",
            width="stretch",
        )
        if st.button("Save report…", width="stretch", type="primary"):
            queue_action(
                settings, {"kind": "save_report", "report": report.model_dump(mode="json")}
            )
