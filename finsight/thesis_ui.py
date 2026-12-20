from datetime import date

import pandas as pd
import streamlit as st
from pydantic import ValidationError

from finsight.models.thesis import (
    CONDITION_METRICS,
    DECISIONS,
    STATUSES,
    UNIT_SCALE,
    Condition,
    JournalEntry,
    Thesis,
    describe,
)
from finsight.tools.thesis import check_thesis, snapshot

CHECK_ICONS = {"holding": "🟢", "broken": "🔴", "can't tell": "⚪"}
UNIT_LABELS = {"percent": "%", "billions": "$ billions", "times": "x"}
METRIC_LABELS = {
    key: f"{label} ({UNIT_LABELS[unit]})" for key, (label, unit) in CONDITION_METRICS.items()
}
METRIC_KEYS = {label: key for key, label in METRIC_LABELS.items()}


def review_note(action):
    """Show a proposed thesis or journal entry in words before it is approved."""
    if action["kind"] == "save_thesis":
        thesis = Thesis.model_validate(action["thesis"])
        st.text(f"{thesis.ticker} · {thesis.status} · review {thesis.review_date or 'not set'}")
        st.text(f"Why: {thesis.reason}")
        if thesis.risks:
            st.text(f"Risks: {thesis.risks}")
        for condition in thesis.conditions:
            st.text(f"• {condition.label}")
    else:
        entry = JournalEntry.model_validate(action["entry"])
        st.text(f"{entry.ticker} · {entry.decision} · confidence {entry.confidence}/5")
        st.text(entry.reasoning)
        st.caption("Journal entries are permanent. Correct one by adding another.")


def build_conditions(measured: pd.DataFrame, written: pd.DataFrame) -> list[Condition]:
    """Read the two editor tables, ignoring rows left completely empty."""
    conditions = []
    for row in measured.to_dict("records"):
        label, target = row["Metric"], row["Target"]
        if pd.isna(label) and pd.isna(target):
            continue
        if pd.isna(label) or pd.isna(target):
            raise ValueError("Each measurable condition needs both a metric and a target.")
        metric = METRIC_KEYS[label]
        operator = "at least" if pd.isna(row["Rule"]) else row["Rule"]
        threshold = float(target) * UNIT_SCALE[CONDITION_METRICS[metric][1]]
        conditions.append(Condition(metric=metric, operator=operator, threshold=threshold))
    for row in written.to_dict("records"):
        if not pd.isna(row["Condition"]) and str(row["Condition"]).strip():
            status = "not checked" if pd.isna(row["My check"]) else row["My check"]
            conditions.append(Condition(text=str(row["Condition"]).strip(), manual_status=status))
    return conditions


def overview(memory, theses, demo):
    rows = []
    for thesis in theses:
        checks = check_thesis(thesis, memory.evidence(thesis.ticker, demo))
        broken = [c.label for c in checks if c.status == "broken"]
        overdue = thesis.review_date is not None and thesis.review_date <= date.today()
        rows.append(
            {
                "": "🔴" if broken else "🟠" if overdue else "",
                "Company": thesis.ticker,
                "Status": thesis.status,
                "Broken conditions": "; ".join(broken) or "None",
                "Can't tell": sum(c.status == "can't tell" for c in checks),
                "Review": f"{thesis.review_date or 'Not set'}{' · due' if overdue else ''}",
            }
        )
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


def conditions_list(thesis, evidence):
    st.markdown("**Conditions**")
    if not thesis.conditions:
        st.caption("No conditions yet. Add what would change your mind.")
    for check in check_thesis(thesis, evidence):
        st.text(f"{CHECK_ICONS[check.status]} {check.label} — {check.status}")
        item = check.evidence
        if check.condition.metric is None:
            st.caption("You check this one yourself.")
        elif item is None:
            st.caption("Not researched yet. Run research for this company.")
        else:
            actual = (
                "Not available"
                if item.value is None
                else describe(check.condition.metric, item.value).replace("$", r"\$")
            )
            st.caption(
                f"{actual} · period {item.period or 'unknown'} · researched {item.researched_at:%Y-%m-%d}"
            )


def thesis_form(settings, ticker, demo, thesis, queue_action):
    # The version in each key gives the editors fresh state after a save.
    key = f"{ticker}:{demo}:{thesis.updated_at if thesis else 'new'}"
    conditions = thesis.conditions if thesis else []
    measured = pd.DataFrame(
        [
            {
                "Metric": METRIC_LABELS[c.metric],
                "Rule": c.operator,
                "Target": round(c.threshold / UNIT_SCALE[CONDITION_METRICS[c.metric][1]], 6),
            }
            for c in conditions
            if c.metric
        ],
        columns=["Metric", "Rule", "Target"],
    ).astype({"Metric": "object", "Rule": "object", "Target": "float"})
    written = pd.DataFrame(
        [{"Condition": c.text, "My check": c.manual_status} for c in conditions if not c.metric],
        columns=["Condition", "My check"],
    ).astype("object")
    with st.form(f"thesis:{key}"):
        status = st.selectbox(
            "Status", STATUSES, index=STATUSES.index(thesis.status) if thesis else 0
        )
        reason = st.text_area(
            "Why are you interested?", value=thesis.reason if thesis else "", key=f"reason:{key}"
        )
        risks = st.text_area(
            "What could go wrong?", value=thesis.risks if thesis else "", key=f"risks:{key}"
        )
        review = st.date_input(
            "Review on", value=thesis.review_date if thesis else None, key=f"review:{key}"
        )
        st.markdown("**Conditions the app checks after each research run**")
        st.caption("Example: Operating margin, at least, 20. Targets use the unit in brackets.")
        measured = st.data_editor(
            measured,
            num_rows="dynamic",
            hide_index=True,
            width="stretch",
            key=f"measured:{key}",
            column_config={
                "Metric": st.column_config.SelectboxColumn(options=list(METRIC_KEYS)),
                "Rule": st.column_config.SelectboxColumn(
                    options=["at least", "at most"], default="at least"
                ),
                "Target": st.column_config.NumberColumn(),
            },
        )
        st.markdown("**Conditions you check yourself**")
        written = st.data_editor(
            written,
            num_rows="dynamic",
            hide_index=True,
            width="stretch",
            key=f"written:{key}",
            column_config={
                "Condition": st.column_config.TextColumn(),
                "My check": st.column_config.SelectboxColumn(
                    options=["not checked", "holding", "broken"], default="not checked"
                ),
            },
        )
        submitted = st.form_submit_button("Save thesis…", type="primary")
    if submitted:
        if not reason.strip():
            st.error("Write why you are interested before saving.")
            return
        try:
            proposal = Thesis(
                ticker=ticker,
                demo=demo,
                status=status,
                reason=reason.strip(),
                risks=risks.strip(),
                conditions=build_conditions(measured, written),
                review_date=review,
            )
        except ValidationError as exc:
            st.error(exc.errors()[0]["msg"])
            return
        except ValueError as exc:
            st.error(str(exc))
            return
        queue_action(settings, {"kind": "save_thesis", "thesis": proposal.model_dump(mode="json")})


def journal_panel(settings, memory, ticker, demo, report, queue_action):
    st.subheader(f"{ticker} decision journal")
    entries = memory.journal(ticker, demo)
    names = {e.id: f"{e.created_at:%Y-%m-%d %H:%M} · {e.decision}" for e in entries}
    score = snapshot(report.run_id, report.scorecard) if report else None
    with st.form(f"journal:{ticker}:{demo}", clear_on_submit=True):
        decision = st.selectbox("Decision", DECISIONS)
        confidence = st.slider("Confidence", 1, 5, 3)
        reasoning = st.text_area("Reasoning")
        corrects = st.selectbox(
            "Corrects an earlier entry",
            [None, *names],
            format_func=lambda i: names[i] if i else "No",
        )
        st.caption(
            "The current scorecard will be saved with this entry."
            if score
            else "No scorecard is open for this company, so none will be saved with this entry."
        )
        submitted = st.form_submit_button("Add to journal…")
    if submitted:
        if not reasoning.strip():
            st.error("Write your reasoning before adding the entry.")
        else:
            entry = JournalEntry(
                ticker=ticker,
                demo=demo,
                decision=decision,
                reasoning=reasoning.strip(),
                confidence=confidence,
                corrects=corrects,
                scorecard=score,
            )
            queue_action(
                settings, {"kind": "add_journal_entry", "entry": entry.model_dump(mode="json")}
            )
    if not entries:
        st.caption("No decisions recorded yet.")
    corrected = {e.corrects for e in entries if e.corrects}
    for entry in entries:
        with st.container(border=True):
            note = " · corrected later" if entry.id in corrected else ""
            st.text(f"{names[entry.id]} · confidence {entry.confidence}/5{note}")
            st.text(entry.reasoning)
            if entry.corrects:
                st.caption(f"Corrects: {names.get(entry.corrects, 'an earlier entry')}")
            if entry.scorecard:
                ratings = " · ".join(
                    f"{k}: {v}{' (estimated)' if k in entry.scorecard.estimated_areas else ''}"
                    for k, v in entry.scorecard.ratings.items()
                )
                flags = ", ".join(entry.scorecard.red_flags) or "none"
                st.caption(
                    f"Scorecard then (to {entry.scorecard.last_period}): {ratings}. Red flags: {flags}."
                )


def thesis_panel(settings, memory, report, queue_action):
    st.subheader("My theses")
    demo = settings.mode == "demo"
    st.caption(
        ("Demo notes, kept separate from your live ones. " if demo else "")
        + "Your own notes, stored on this computer. Conditions are rechecked when you run research."
    )
    theses = {t.ticker: t for t in memory.theses(demo)}
    if theses:
        overview(memory, list(theses.values()), demo)
    current = report if report and report.demo == demo else None
    tickers = list(dict.fromkeys(([current.company.ticker] if current else []) + list(theses)))
    if not tickers:
        st.info("Research a company first, then write your thesis here.")
        return
    ticker = st.selectbox("Company", tickers, key=f"thesis_company:{demo}:{tickers[0]}")
    thesis = theses.get(ticker)
    if thesis:
        conditions_list(thesis, memory.evidence(ticker, demo))
    with st.expander("Edit thesis" if thesis else "Write a thesis", expanded=not thesis):
        thesis_form(settings, ticker, demo, thesis, queue_action)
        if thesis and st.button("Delete thesis…", help="Journal entries are kept."):
            queue_action(settings, {"kind": "delete_thesis", "ticker": ticker, "demo": demo})
    matching = current if current and current.company.ticker == ticker else None
    journal_panel(settings, memory, ticker, demo, matching, queue_action)
