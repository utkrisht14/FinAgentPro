"""Run the daily check and email what is new: important changes at once, the rest weekly."""

import logging
from datetime import UTC, date, datetime, timedelta

from finsight.errors import error_message
from finsight.mailer import EmailError, missing_settings, send_email
from finsight.memory.manager import MemoryManager
from finsight.models.digest import DigestEvent
from finsight.workflows.digest import followed, run_digest

log = logging.getLogger(__name__)
WEEK = timedelta(days=7)
FOOTER = "\nFound with fixed rules, not AI. Not a recommendation.\n"


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def _important(events: list[DigestEvent]) -> str:
    names = ", ".join(sorted({e.ticker for e in events}))
    return f"{_plural(len(events), 'important change')} ({names})"


def _sections(events: list[DigestEvent], problems: dict[str, list[str]]) -> list[str]:
    """One block per company, those with important changes first."""
    lines = []
    tickers = {e.ticker for e in events} | set(problems)
    for ticker in sorted(
        tickers, key=lambda t: (-sum(e.urgent for e in events if e.ticker == t), t)
    ):
        lines += ["", ticker]
        for event in (e for e in events if e.ticker == ticker):
            lines.append(
                f"  {'!' if event.urgent else '-'} {event.created_at:%Y-%m-%d} {event.detail}"
            )
            if event.url:
                lines.append(f"    {event.url}")
        lines += problems.get(ticker, [])
    return lines


def alert_email(events: list[DigestEvent]) -> tuple[str, str]:
    lines = ["Important changes since the last check:", *_sections(events, {})]
    return f"FinSight: {_important(events)}", "\n".join(lines) + "\n" + FOOTER


def weekly_email(
    memory: MemoryManager, events: list[DigestEvent], unsent_urgent: list[DigestEvent], failure=None
) -> tuple[str, str]:
    """Everything since the last summary, or one line when there is nothing to say."""
    tickers = followed(memory, demo=False)
    problems = {}
    for ticker in tickers:
        state = memory.check_state(ticker, False)
        if state and state.failed_checks > 1:
            problems[ticker] = [
                f"  ? Couldn't check {p} ({state.failed_checks} checks in a row had problems)"
                for p in state.problems
            ]
    names = ", ".join(tickers) or "no companies yet"
    if not events and not problems and not failure:
        return (
            "FinSight weekly summary: nothing new",
            f"Nothing new since the last summary. The check is running and follows {names}.\n",
        )
    if unsent_urgent:
        title = _important(unsent_urgent)
    elif events:
        title = _plural(len(events), "change")
    else:
        title = "some checks failed"
    lines = [f"Following {names}."]
    if failure:
        lines += ["", f"Today's check could not finish: {failure}"]
    lines += _sections(events, problems)
    return f"FinSight weekly summary: {title}", "\n".join(lines) + "\n" + FOOTER


def run_alerts(settings, service=None, today: date | None = None, send=send_email) -> str:
    """Check every company, then send at most one email. Returns what happened.

    Events are marked only after a successful send, so a failed email is retried at
    the next check. Each event is alerted at most once and summarized once.
    """
    if settings.mode != "live":
        raise ValueError("Email alerts need live mode. Demo data is never emailed.")
    if missing := missing_settings(settings):
        raise EmailError(f"Email is not set up. Add {' and '.join(missing)} to .env.")
    settings.prepare()
    memory = MemoryManager(settings.data_dir)
    today = today or date.today()
    if memory.alert_value("since") is None:
        # Do not email old history when alerts are first switched on.
        memory.set_alert_values({"since": (datetime.now(UTC) - WEEK).isoformat()})
    failure = None
    try:
        run_digest(settings, service=service, today=today)
    except Exception as exc:
        # Still send what was found, including emails that failed earlier.
        log.exception("daily check failed")
        failure = error_message(exc, 200)

    urgent = [e for e in memory.unsent_events("alert") if e.urgent]
    last_weekly = memory.alert_value("weekly_sent")
    weekly = last_weekly is None or today - date.fromisoformat(last_weekly) >= WEEK
    result = "No email was needed."
    try:
        if weekly:
            events = memory.unsent_events("weekly")
            send(settings, *weekly_email(memory, events, urgent, failure))
            memory.mark_emailed(
                {"weekly": events, "alert": urgent}, {"weekly_sent": today.isoformat()}
            )
            result = "Weekly summary sent."
        elif urgent:
            send(settings, *alert_email(urgent))
            memory.mark_emailed({"alert": urgent}, {})
            result = f"Alert sent: {_important(urgent)}."
    except EmailError as exc:
        result = f"Email failed and will be retried at the next check: {exc}"
        raise
    finally:
        if failure:
            result += f" The check could not finish: {failure}"
        memory.set_alert_values({"last_run": datetime.now(UTC).isoformat(), "last_result": result})
    return result
