import pandas as pd
import streamlit as st

from finsight.tools.scorecard import build_scorecard

RATING_ICONS = {"Strong": "🟢", "Mixed": "🟡", "Weak": "🔴", "Not enough data": "⚪"}
STATUS_ICONS = {"good": "🟢", "watch": "🟡", "poor": "🔴", "unavailable": "⚪"}


def scorecard_panel(report):
    st.subheader("Business quality scorecard")
    if not report or not report.fundamental:
        st.info("Run research with Fundamentals selected to see the scorecard.")
        return
    # Reports saved before this feature have no stored scorecard.
    card = report.scorecard or build_scorecard(report.company, report.fundamental)
    if card.unavailable_reason:
        st.info(card.unavailable_reason)
        return
    if report.demo:
        st.caption("Synthetic figures. These ratings do not describe the real company.")
    st.caption(
        f"Fixed rules applied to annual figures from {card.first_period} to {card.last_period}. "
        "Choose up to 10 annual periods in the sidebar for a longer view. Not a recommendation."
    )
    for column, area in zip(st.columns(len(card.areas)), card.areas, strict=True):
        with column.container(border=True):
            checked = sum(c.status != "unavailable" for c in area.checks)
            st.markdown(f"**{area.name}**")
            st.markdown(f"{RATING_ICONS[area.rating]} {area.rating}")
            st.caption(f"{checked} of {len(area.checks)} checks had data")
            if area.estimated:
                st.caption("Uses estimated operating income")
    st.subheader("Red flags")
    for flag in card.red_flags:
        st.warning(f"**{flag.name}** · {flag.detail}".replace("$", r"\$"))
    if not card.red_flags:
        st.write("None found in the figures that could be checked.")
    if card.unchecked_flags:
        st.caption("Not checked, data missing: " + ", ".join(card.unchecked_flags))
    st.subheader("Why each area got its rating")
    for area in card.areas:
        with st.expander(f"{RATING_ICONS[area.rating]} {area.name} · {area.rating}"):
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "": STATUS_ICONS[c.status],
                            "Check": c.name,
                            "Result": c.detail,
                            "Rule": c.rule,
                            "Sources": ", ".join(c.source_ids),
                        }
                        for c in area.checks
                    ]
                ),
                hide_index=True,
                width="stretch",
            )
    st.caption(
        "Strong: no poor checks and mostly good ones. Weak: more poor than good. Otherwise Mixed. "
        "An area needs at least two checks with data."
    )
