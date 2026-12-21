import asyncio
import html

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
from finsight.thesis_ui import review_note, thesis_panel
from finsight.tools.calculations import FORMULAS
from finsight.tools.capital import cash_rows, percent

COLORS = ["#1d7268", "#496daa", "#c3854a", "#7659a0"]


def amount(value, percent=False):
    if value is None:
        return "—"
    if percent:
        return f"{value:.1%}"
    return f"${value / 1e9:,.1f}B" if abs(value) >= 1e9 else f"${value:,.0f}"


def chart(frame, columns, title, percent=False):
    figure = px.line(
        frame, x="Period", y=columns, color_discrete_sequence=COLORS, markers=True, title=title
    )
    figure.update_layout(
        height=330,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font_family="sans-serif",
        margin=dict(l=8, r=8, t=48, b=15),
        legend_title_text="",
        legend=dict(orientation="h", y=-0.2),
        xaxis_title=None,
        yaxis_title=None,
    )
    if len(frame) and isinstance(frame["Period"].iloc[0], str):
        figure.update_xaxes(type="category")
    figure.update_yaxes(tickformat=".0%" if percent else ".3s", gridcolor="#e6ebe8")
    st.plotly_chart(figure, width="stretch")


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
    st.markdown(
        """<style>
    .stApp {background:#f5f7f5;color:#172c32}
    [data-testid="stSidebar"] {background:#ecf0ed;border-right:1px solid #dce4df}
    .block-container {padding-top:4.2rem;max-width:1480px}
    h1,h2,h3 {letter-spacing:-.035em}
    .eyebrow {font-size:11px;letter-spacing:.18em;font-weight:700;color:#52736c;margin-bottom:10px}
    .hero {background:#142f36;border-radius:14px;padding:32px 36px;margin:18px 0 24px;color:#f1f6f3}
    .hero h2 {color:#f1f6f3;font-size:32px;margin:4px 0 12px}
    .hero p {color:#b8ceca;margin:0;max-width:720px;font-size:15px;line-height:1.65}
    .pill {display:inline-block;background:#26474b;padding:4px 10px;border-radius:20px;font-size:11px;letter-spacing:.08em;color:#bfdfd6}
    [data-testid="stMetric"] {background:white;border:1px solid #e0e7e1;border-radius:10px;padding:15px}
    [data-testid="stMetricLabel"] {font-size:12px;color:#647b73}
    [data-testid="stMetricValue"] {font-size:26px}
    .stTabs [data-baseweb="tab-list"] {gap:18px}
    .stTabs [data-baseweb="tab"] {font-size:13px}
    </style>""",
        unsafe_allow_html=True,
    )
    settings = Settings().prepare()
    memory = MemoryManager(settings.data_dir)
    prefs = memory.preferences()
    with st.sidebar:
        st.markdown("## ◈ FinSight")
        st.caption("FINANCIAL RESEARCH WORKSPACE")
        st.divider()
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
        st.markdown("**Your watchlist**")
        watchlist = memory.watchlist()
        st.write(" · ".join(watchlist) if watchlist else "No companies saved yet.")
        st.caption(f"Model: {settings.llm_provider} / {settings.llm_model}")
        with st.expander("Connection setup"):
            st.write(
                "Live mode needs SEC_USER_AGENT and a running Ollama model, or a hosted LLM key. Configure .env; optional macro needs FRED_API_KEY."
            )
    st.markdown(
        '<div class="eyebrow">RESEARCH / EVIDENCE / PERSPECTIVE</div>', unsafe_allow_html=True
    )
    st.title("Make the evidence visible.")
    st.caption("Company fundamentals, market context and filing risks in one research workspace.")
    if settings.mode == "demo":
        st.info(
            "Demo mode · All financial values, prices and filing excerpts are synthetic. No LLM or API key is used.",
            icon="ℹ️",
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
    if report:
        label = "SYNTHETIC DEMO" if report.demo else "LIVE RESEARCH"
        st.markdown(
            f'<div class="hero"><span class="pill">{label} / {report.request.years} ANNUAL PERIODS</span>'
            f'<h2>{html.escape(report.company.ticker)} <span style="font-weight:300">/ {html.escape(report.company.name)}</span></h2>'
            f"<p>{html.escape(report.executive_summary)}</p></div>",
            unsafe_allow_html=True,
        )
        metrics = (
            list(report.fundamental.metrics.values())[-1]
            if report.fundamental and report.fundamental.metrics
            else {}
        )
        estimated = report.fundamental.estimated_metrics if report.fundamental else []
        columns = st.columns(5)
        for col, label, key, percent in zip(
            columns,
            ["Revenue growth", "Operating margin", "Free cash flow", "Borrowings", "1-year return"],
            ["revenue_growth", "operating_margin", "free_cash_flow", "debt", "one_year_return"],
            [True, True, False, False, True],
            strict=True,
        ):
            value = (
                report.market.return_metrics.get(key)
                if key == "one_year_return" and report.market
                else metrics.get(key)
            )
            col.metric(label + (" (est.)" if key in estimated else ""), amount(value, percent))
        st.caption(
            "Financial cards use the latest reported annual period; market return ends on the latest available trading date."
            + (
                " Operating margin is estimated from pre-tax income + interest expense."
                if "operating_margin" in estimated
                else ""
            )
        )
    else:
        st.markdown(
            '<div class="hero"><span class="pill">YOUR RESEARCH DESK</span><h2>A company. A question. A clearer picture.</h2>'
            "<p>Start with a ticker and choose what to investigate. Follow the evidence from source filings to calculated metrics, then explore the findings.</p></div>",
            unsafe_allow_html=True,
        )
    companies_tab, *tabs = st.tabs(
        [
            "My companies",
            "Overview",
            "Scorecard",
            "My thesis",
            "Digest",
            "Financials",
            "Market & valuation",
            "Filing risks",
            "Research chat",
            "Agent activity",
            "Sources",
            "Library",
            "Comparison",
        ]
    )
    with companies_tab:
        companies_panel(settings, memory, queue_action)
    with tabs[0]:
        if report:
            st.subheader("Research brief")
            st.write(report.executive_summary)
            for finding in report.findings:
                st.markdown(f"**{finding.kind.replace('_', ' ').title()}** · {finding.text}")
                st.caption("Sources: " + ", ".join(finding.source_ids))
            with st.expander("Research plan", expanded=True):
                for i, step in enumerate(report.plan, 1):
                    st.write(f"{i}. {step}")
            with st.expander(f"Limitations & data coverage ({len(report.limitations)})"):
                for limitation in report.limitations:
                    st.write("• " + limitation)
            if report.macro:
                st.subheader("Macro context")
                st.json(report.macro)
            cols = st.columns(3)
            cols[0].download_button(
                "Export Markdown",
                render_report(report),
                file_name=f"{report.company.ticker}_research.md",
                mime="text/markdown",
                width="stretch",
            )
            cols[1].download_button(
                "Export evidence JSON",
                report.model_dump_json(indent=2),
                file_name=f"{report.company.ticker}_evidence.json",
                mime="application/json",
                width="stretch",
            )
            if cols[2].button("Save report…", width="stretch"):
                queue_action(
                    settings, {"kind": "save_report", "report": report.model_dump(mode="json")}
                )
        else:
            st.subheader("Three perspectives, one evidence trail")
            cols = st.columns(3)
            for col, title, body in zip(
                cols,
                ["01 / Fundamentals", "02 / Market context", "03 / Filing risks"],
                [
                    "Annual growth, margins and cash flow calculated in Python.",
                    "Returns, historical volatility and peak-to-trough drawdown.",
                    "SEC filing excerpts with source references and coverage notes.",
                ],
                strict=True,
            ):
                with col.container(border=True):
                    st.markdown(f"**{title}**")
                    st.write(body)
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
                    chart(frame, ["close"], "Adjusted daily close · USD")
                except (OSError, ValueError):
                    st.warning(
                        "The original price artifact is unavailable. Saved metrics remain visible."
                    )
            st.dataframe(
                pd.DataFrame(
                    [
                        {"Metric": key, "Value": value}
                        for key, value in {
                            **report.market.return_metrics,
                            **report.market.risk_metrics,
                        }.items()
                    ]
                ),
                hide_index=True,
                width="stretch",
            )
            st.caption("Return, volatility and drawdown values are fractions (0.10 = 10%).")
            st.subheader("Fiscal-year valuation")
            st.dataframe(
                pd.DataFrame(
                    [{"Metric": k, "Value": v} for k, v in report.market.valuation_metrics.items()]
                ),
                hide_index=True,
                width="stretch",
            )
            st.caption(
                f"Annual denominator ended {report.market.valuation_period or 'unavailable'}; "
                f"quote time {report.market.valuation_as_of or 'unavailable'}. These multiples are not TTM."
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
    st.divider()
    st.caption(
        "FINSIGHT / Research and education. No trade execution or guaranteed investment advice."
    )


SHOWN_CHANGES = 25  # Per list; a heavily rewritten filing can change hundreds of paragraphs.


def _plain(text: str) -> str:
    return text.replace("$", r"\$")  # Two $ signs would show as a formula.


def show_changes(risk, sources: dict) -> None:
    """What changed since last year's 10-K: Python's comparison, then the AI's short summary."""
    changes = risk.changes
    st.markdown("#### What changed since last year's 10-K")
    st.caption(
        f"Fiscal {changes.current.fiscal_year or '?'} (filed {changes.current.filed}) compared "
        f"with fiscal {changes.previous.fiscal_year or '?'} (filed {changes.previous.filed}). "
        "Found by comparing wording in Python; changes in numbers alone are ignored."
    )
    if changes.sections:
        st.dataframe(
            [
                {
                    "Section": section.name,
                    "New": len(section.new),
                    "Removed": len(section.removed),
                    "Reworded": len(section.reworded),
                    "Unchanged": section.unchanged,
                }
                for section in changes.sections
            ],
            hide_index=True,
        )
    for finding in risk.change_findings:
        with st.container(border=True):
            st.caption("IN SHORT · AI SUMMARY")
            st.markdown(_plain(finding.text))
            labels = [sources[i].label if i in sources else i for i in finding.source_ids]
            st.caption("Sources: " + ", ".join(labels))
    for section in changes.sections:
        for kind, items in (("new", section.new), ("removed", section.removed)):
            if items:
                with st.expander(f"{section.name} · {len(items)} {kind}"):
                    for text in items[:SHOWN_CHANGES]:
                        st.markdown(f"- {_plain(text)}")
                    if len(items) > SHOWN_CHANGES:
                        st.caption(f"And {len(items) - SHOWN_CHANGES} more.")
        if section.reworded:
            with st.expander(f"{section.name} · {len(section.reworded)} reworded"):
                for pair in section.reworded[:SHOWN_CHANGES]:
                    st.markdown(f"**Before:** {_plain(pair.before)}")
                    st.markdown(f"**Now:** {_plain(pair.after)}")
                    st.divider()
                if len(section.reworded) > SHOWN_CHANGES:
                    st.caption(f"And {len(section.reworded) - SHOWN_CHANGES} more.")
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
