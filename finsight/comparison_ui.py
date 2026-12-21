import asyncio
import re

import pandas as pd
import plotly.express as px
import streamlit as st

from finsight.company_search import company_search
from finsight.errors import error_message
from finsight.models.schemas import Company
from finsight.tools.labels import describe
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
        comparison_table(result)
        comparison_charts(result)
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


COLORS = ["#1b365d", "#b08d57"]  # Left company navy, right company brass.


def comparison_table(result: ComparisonReport) -> None:
    left, right = result.left_ticker, result.right_ticker
    rows = []
    for row in result.rows:
        name, left_value, meaning = describe(row.metric, row.left_value)
        right_value = describe(row.metric, row.right_value)[1]
        rows.append(
            {
                "Measure": name,
                left: left_value + (" (est.)" if row.left_estimated else ""),
                right: right_value + (" (est.)" if row.right_estimated else ""),
                "What it means": meaning,
            }
        )
    st.dataframe(
        pd.DataFrame(rows),
        hide_index=True,
        width="stretch",
        row_height=33,
        height=33 * (len(rows) + 1) + 3,  # Every row, no scrolling inside the table.
        column_config={
            "Measure": st.column_config.TextColumn(width="medium"),
            left: st.column_config.TextColumn(width="small"),
            right: st.column_config.TextColumn(width="small"),
            "What it means": st.column_config.TextColumn(width="large"),
        },
    )
    financial = next((r for r in result.rows if not r.metric.endswith("_fy")), None)
    valuation = next((r for r in result.rows if r.metric.endswith("_fy")), None)
    if financial:
        st.caption(
            f"Financial figures: {left} fiscal year ended {financial.left_period}, "
            f"{right} fiscal year ended {financial.right_period}."
        )
    if valuation:
        st.caption(
            f"Valuation: today's price ÷ each company's latest fiscal-year figures "
            f"({left}: {_dates(valuation.left_period)}; {right}: {_dates(valuation.right_period)})."
        )
    if any(r.left_estimated or r.right_estimated for r in result.rows):
        st.caption("(est.) means the company does not report that figure, so it is estimated.")


def _dates(period: str) -> str:
    """'2025-06-30 / quote 2026-02-02T00:00:00+00:00' -> 'year ended 2025-06-30, price 2026-02-02'."""
    end, _, quote = period.partition(" / quote ")
    return f"year ended {end}, price {quote[:10]}" if quote else end


def comparison_charts(result: ComparisonReport) -> None:
    """Yearly trends for the main measures, then valuation side by side."""
    tickers = [result.left_ticker, result.right_ticker]
    trends = [
        ("revenue", "Revenue · USD", False),
        ("operating_margin", "Operating margin", True),
        ("fcf_margin", "Free cash flow margin", True),
        ("roic", "Return on invested capital (ROIC)", True),
    ]
    shown = [t for t in trends if _trend(result, t[0], tickers) is not None]
    if shown:
        st.markdown("#### How they compare over the years")
        for pair in range(0, len(shown), 2):
            columns = st.columns(2)
            for column, (metric, title, percent) in zip(
                columns, shown[pair : pair + 2], strict=False
            ):
                with column:
                    _line(_trend(result, metric, tickers), title, percent)
        st.caption(
            "Each point is a fiscal year, labelled by the year it ended. Fiscal years can end "
            "in different months, so the same label can cover different months."
        )
    multiples = [r for r in result.rows if r.metric.endswith("_fy")]
    if any(r.left_value is not None or r.right_value is not None for r in multiples):
        frame = pd.DataFrame(
            [
                {"Measure": describe(r.metric, None)[0], "Company": ticker, "Value": value}
                for r in multiples
                for ticker, value in zip(tickers, (r.left_value, r.right_value), strict=True)
                if value is not None
            ]
        )
        figure = px.bar(
            frame,
            x="Measure",
            y="Value",
            color="Company",
            barmode="group",
            text_auto=".1f",
            color_discrete_sequence=COLORS,
            title="Valuation · times (lower means cheaper on that measure)",
        )
        figure.update_traces(textposition="outside", cliponaxis=False)
        _style(figure, percent=False, ticks=".0f")
        st.plotly_chart(figure, width="stretch")


def _trend(result: ComparisonReport, metric: str, tickers: list[str]):
    rows = [
        {"Year": end[:4], "Company": ticker, "Value": value}
        for ticker in tickers
        for end, value in result.history.get(ticker, {}).get(metric, {}).items()
        if value is not None
    ]
    if not rows or {r["Company"] for r in rows} != set(tickers):
        return None
    return pd.DataFrame(rows).sort_values("Year")


def _line(frame, title: str, percent: bool) -> None:
    figure = px.line(
        frame,
        x="Year",
        y="Value",
        color="Company",
        markers=True,
        color_discrete_sequence=COLORS,
        title=title,
    )
    figure.update_xaxes(type="category")
    _style(figure, percent, ".0%" if percent else ".3s")
    st.plotly_chart(figure, width="stretch")


def _style(figure, percent: bool, ticks: str) -> None:
    figure.update_layout(
        height=320,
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
    figure.update_yaxes(tickformat=ticks, gridcolor="#e8e9e6")
