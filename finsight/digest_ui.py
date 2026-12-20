from datetime import UTC, datetime, timedelta

import streamlit as st

from finsight.errors import error_message
from finsight.mailer import EmailError, missing_settings, recipient, send_test_email
from finsight.workflows.digest import followed, run_digest


def email_panel(settings, memory):
    with st.expander("Email alerts"):
        if missing := missing_settings(settings):
            st.write(
                f"Not set up yet. Add {' and '.join(missing)} to your .env file, then restart the app."
            )
            st.caption("The README section “Email alerts” explains each step.")
            return
        st.write(f"Emails go to {recipient(settings)}.")
        if st.button("Send test email"):
            try:
                with st.spinner("Sending…"):
                    send_test_email(settings)
                st.success("Sent. Check your inbox, and the spam folder if it is not there.")
            except EmailError as exc:
                st.error(str(exc))
        if last := memory.alert_value("last_run"):
            when = datetime.fromisoformat(last).astimezone()
            st.caption(
                f"Last scheduled check: {when:%Y-%m-%d %H:%M}. {memory.alert_value('last_result')}"
            )
        else:
            st.caption("No scheduled check has run yet. Run schedule.ps1 to start daily checks.")


def digest_panel(settings, memory):
    st.subheader("What changed")
    demo = settings.mode == "demo"
    tickers = followed(memory, demo)
    if not tickers:
        st.info("Add a company to your watchlist or write a thesis to follow it here.")
        return
    st.caption(
        "Checks SEC filings, annual figures, your thesis conditions and weekly price moves with "
        "fixed rules. The first check of a company only records a starting point."
    )
    if demo:
        st.caption("Demo data never changes, so checks here will normally find nothing new.")
    left, right = st.columns([1, 2])
    days = right.selectbox("Show", [7, 30, 90], format_func=lambda d: f"Last {d} days")
    if left.button("Check now", type="primary"):
        try:
            with st.spinner("Checking followed companies…"):
                changes = run_digest(settings)
            st.success(f"Checked {len(tickers)} companies. Changes found: {len(changes)}.")
        except Exception as exc:
            st.error(f"The check could not finish: {error_message(exc, 300)}")
    events = memory.digest_events(demo, datetime.now(UTC) - timedelta(days=days))
    states = {ticker: memory.check_state(ticker, demo) for ticker in tickers}
    # Companies with important changes come first.
    order = sorted(
        tickers,
        key=lambda t: (
            -sum(e.urgent for e in events if e.ticker == t),
            -sum(e.ticker == t for e in events),
            t,
        ),
    )
    for ticker in order:
        state = states[ticker]
        with st.container(border=True):
            st.markdown(f"**{ticker}**")
            if state is None:
                st.write("Not checked yet.")
                continue
            mine = [e for e in events if e.ticker == ticker]
            for event in mine:
                icon = "🔴" if event.urgent else "🔵"
                link = f" · [Open filing]({event.url})" if event.url else ""
                detail = event.detail.replace("$", r"\$")
                st.markdown(f"{icon} {event.created_at:%Y-%m-%d} · {detail}{link}")
            if not mine:
                st.write("Nothing new.")
            for problem in state.problems:
                st.caption(f"⚠️ Couldn't check {problem}".replace("$", r"\$"))
            if state.failed_checks > 1:
                st.caption(f"Problems in {state.failed_checks} checks in a row.")
            st.caption(f"Last checked {state.checked_at:%Y-%m-%d %H:%M} UTC")
