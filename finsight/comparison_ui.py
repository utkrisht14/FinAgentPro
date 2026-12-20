import asyncio
import re

import pandas as pd
import streamlit as st

from finsight.company_search import company_search
from finsight.errors import error_message
from finsight.models.schemas import Company
from finsight.workflows.comparison import ComparisonReport, create_comparison, render_comparison

ALIASES = {
    "microsoft": "MSFT",
    "apple": "AAPL",
    "google": "GOOGL",
    "alphabet": "GOOGL",
    "amazon": "AMZN",
    "meta": "META",
    "nvidia": "NVDA",
    "jpmorgan": "JPM",
    "coca-cola": "KO",
}


def comparison_target(question: str, current: str) -> str | None:
    aliases = [current] + [name for name, ticker in ALIASES.items() if ticker == current]
    subject = "|".join(re.escape(name) for name in aliases)
    match = re.fullmatch(
        r"compare\s+(?:this|it|this company|"
        + subject
        + r")\s+(?:with|to|and)\s+([A-Za-z][A-Za-z0-9.-]{0,15})(?:\s+on\s+.+)?[.!]?",
        question.strip(),
        re.I,
    )
    if not match:
        return None
    word = match.group(1).rstrip(".")
    target = ALIASES.get(word.lower(), word.upper())
    return Company.valid_ticker(target)


def comparison_panel(settings, report):
    st.subheader("Compare the evidence")
    if not report:
        st.info("Research a company first, then select a peer.")
        return
    st.caption(
        f"Current research: {report.company.ticker}. Annual reporting dates remain visible, including differences in fiscal calendars."
    )
    peer = company_search(
        settings,
        "Compare with",
        "GOOGL" if report.company.ticker != "GOOGL" else "MSFT",
        key=f"peer:{report.company.ticker}",
    )
    if st.button("Compare companies", type="primary"):
        try:
            with st.spinner("Researching peer and aligning annual periods…"):
                result = asyncio.run(create_comparison(settings, report, peer))
            st.session_state["comparison"] = result.model_dump(mode="json")
        except Exception as exc:
            st.error(f"Comparison unavailable: {error_message(exc, 350)}")
    if "comparison" in st.session_state:
        result = ComparisonReport.model_validate(st.session_state["comparison"])
        st.markdown(f"**{result.left_ticker} / {result.right_ticker}**")
        if result.demo:
            st.info("Synthetic comparison. Values do not represent actual companies.")
        frame = pd.DataFrame(
            [
                {
                    "Metric": r.metric,
                    "Unit": r.unit,
                    result.left_ticker: r.left_value,
                    result.right_ticker: r.right_value,
                    "Left period": r.left_period,
                    "Right period": r.right_period,
                    "Estimated": ", ".join(
                        ticker
                        for ticker, estimated in (
                            (result.left_ticker, r.left_estimated),
                            (result.right_ticker, r.right_estimated),
                        )
                        if estimated
                    ),
                }
                for r in result.rows
            ]
        )
        st.dataframe(frame, hide_index=True, width="stretch")
        for warning in result.warnings:
            st.caption(warning)
        with st.expander("Comparison source references"):
            st.json([r.model_dump() for r in result.rows])
        st.download_button(
            "Export comparison",
            render_comparison(result),
            file_name=f"{result.left_ticker}_vs_{result.right_ticker}.md",
            mime="text/markdown",
        )
        st.download_button(
            "Export comparison JSON",
            result.model_dump_json(indent=2),
            file_name="comparison.json",
            mime="application/json",
        )
