"""My companies: every followed company on one page, from stored data only."""

import pandas as pd
import streamlit as st

from finsight.company_search import company_search
from finsight.errors import error_message
from finsight.thesis_ui import CHECK_ICONS
from finsight.tools.companies import KEY_NUMBERS, RECENT_DAYS, company_statuses
from finsight.workflows.digest import run_digest


def _when(moment) -> str:
    return f"{moment:%Y-%m-%d}" if moment else "Never"


def _plain(text: str) -> str:
    return text.replace("$", r"\$")


CARDS_PER_ROW = 3


def companies_panel(settings, memory, queue_action) -> None:
    demo = settings.mode == "demo"
    companies = company_statuses(memory, demo)
    waiting = sum(c.needs_attention for c in companies)
    head, check = st.columns([4, 1], vertical_alignment="bottom")
    with head:
        st.markdown("### Your companies")
        if companies:
            noun = "company needs" if waiting == 1 else "companies need"
            last = max((c.checked_at for c in companies if c.checked_at), default=None)
            st.caption(
                (f"{waiting} {noun} your attention" if waiting else "Nothing needs your attention")
                + (f" · last checked {last:%d %b %Y, %H:%M} UTC" if last else " · not checked yet")
            )
    if check.button("Check now", key="companies:check", width="stretch"):
        try:
            with st.spinner("Checking followed companies…"):
                changes = run_digest(settings)
            st.session_state["flash"] = f"Check finished. Changes found: {len(changes)}."
            st.rerun()
        except Exception as exc:
            st.error(f"The check could not finish: {error_message(exc, 300)}")
    if not companies:
        st.info("No companies yet. Add one below, or write a thesis in the My thesis tab.")
    for start in range(0, len(companies), CARDS_PER_ROW):
        columns = st.columns(CARDS_PER_ROW)
        for column, company in zip(columns, companies[start : start + CARDS_PER_ROW], strict=False):
            with column:
                _card(company)
    with st.expander("Add a company"):
        left, right = st.columns([3, 1], vertical_alignment="bottom")
        with left:
            new = company_search(settings, "Company to add", "", key="companies:add")
        if right.button("Add to watchlist…", key="companies:add-button", width="stretch"):
            if new:
                queue_action(settings, {"kind": "add_watchlist", "ticker": new})
            else:
                st.error("Choose a company first.")
    if not companies:
        return
    with st.expander("All companies as a table"):
        st.dataframe(pd.DataFrame([_row(c) for c in companies]), hide_index=True, width="stretch")
        st.caption(
            f"Changes cover the last {RECENT_DAYS} days. 🔴 an important change, ⚠️ a broken "
            "condition, 🟠 a review that is due."
        )
    st.markdown("#### Company details")
    choice = st.selectbox(
        "Company details",
        [c.ticker for c in companies],
        key="companies:choice",
        label_visibility="collapsed",
    )
    _details(settings, memory, next(c for c in companies if c.ticker == choice), queue_action)


def _card(company) -> None:
    label, color, line = company.attention()
    with st.container(border=True):
        top, badge = st.columns([1, 2], vertical_alignment="center")
        top.markdown(f"**{company.ticker}**")
        with badge:
            st.badge(label, color=color)
        st.caption(f"{company.name or company.ticker} · {company.status.capitalize()}")
        st.markdown(_plain(line))
        figures = [
            f"{text} {_number(company.numbers.get(key), True)}"
            for key, text in (("roic", "ROIC"), ("operating_margin", "Op. margin"))
            if company.numbers.get(key) is not None
        ]
        st.caption(
            " · ".join(figures + [company.rating_summary()])
            if company.ratings or figures
            else "No saved report or check yet"
        )


def _row(company) -> dict:
    marks = (
        ("🔴" if company.urgent else "")
        + ("⚠️" if company.broken else "")
        + ("🟠" if company.review_overdue else "")
    )
    thesis = company.thesis
    review = thesis.review_date if thesis and thesis.review_date else None
    return {
        "": marks,
        "Company": company.ticker,
        "Status": company.status.capitalize(),
        "Scorecard": company.rating_summary(),
        "Red flags": len(company.red_flags) if company.ratings else None,
        "Conditions": company.condition_summary(),
        "Changes": f"{len(company.changes)}"
        + (f" ({company.urgent} important)" if company.urgent else ""),
        "Latest filing": _when(company.latest_filed),
        "Review": f"{review}{' · due' if company.review_overdue else ''}" if review else "Not set",
        "Saved report": _when(company.report_date),
        "Last checked": _when(company.checked_at),
    }


def _details(settings, memory, company, queue_action) -> None:
    with st.container(border=True):
        left, right = st.columns(2)
        with left:
            st.markdown(f"**{company.ticker} · {company.status.capitalize()}**")
            if company.thesis:
                st.markdown(_plain(f"*Why:* {company.thesis.reason}"))
                for check in company.conditions:
                    st.text(f"{CHECK_ICONS[check.status]} {check.label} — {check.status}")
            else:
                st.caption("No thesis yet. Write one in the My thesis tab.")
            if company.red_flags:
                st.markdown("**Red flags:** " + _plain(", ".join(company.red_flags)))
            st.markdown("**Recent changes**")
            for event in company.changes:
                icon = "🔴" if event.urgent else "🔵"
                link = f" · [Open filing]({event.url})" if event.url else ""
                st.markdown(f"{icon} {event.created_at:%Y-%m-%d} · {_plain(event.detail)}{link}")
            if not company.changes:
                st.caption(
                    "Nothing new." if company.checked_at else "Not checked yet. Use Check now."
                )
            for problem in company.problems:
                st.caption(_plain(f"⚠️ Couldn't check {problem}"))
        with right:
            if company.report_id:
                st.markdown(f"**From the report saved {_when(company.report_date)}**")
                st.dataframe(
                    pd.DataFrame(
                        [
                            {"Figure": label, "Latest": _number(company.numbers.get(key), pct)}
                            for key, label, pct in KEY_NUMBERS
                        ]
                    ),
                    hide_index=True,
                    width="stretch",
                )
            else:
                st.caption("No saved report yet. Run research and save it to see key numbers.")
        buttons = st.columns(3)
        if company.report_id and buttons[0].button(
            "Open latest report", key=f"companies:open:{company.ticker}"
        ):
            report = memory.load_report(company.report_id)
            st.session_state["report"] = report.model_dump(mode="json")
            st.session_state["chat"] = []
            st.session_state["flash"] = (
                f"Opened the {company.ticker} report saved {_when(company.report_date)}."
            )
            st.rerun()
        if buttons[1].button("Research again", key=f"companies:research:{company.ticker}"):
            st.session_state["research_ticker"] = company.ticker
            st.rerun()
        if company.on_watchlist and buttons[2].button(
            "Remove from watchlist…", key=f"companies:remove:{company.ticker}"
        ):
            queue_action(settings, {"kind": "remove_watchlist", "ticker": company.ticker})
        if not company.on_watchlist:
            buttons[2].caption("Followed because of its thesis; mark it passed to stop.")


def _number(value, percent: bool) -> str:
    if value is None:
        return "Not available"
    return f"{value:.1%}" if percent else f"{value:,.1f}x"
