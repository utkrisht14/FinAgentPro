"""Check every followed company for changes, without running AI research."""

import logging
from datetime import UTC, date, datetime, timedelta

from finsight.data.service import FinanceService
from finsight.errors import error_message
from finsight.memory.manager import MemoryManager
from finsight.models.digest import DigestEvent
from finsight.tools.calculations import add_valuation, fundamental_metrics, market_metrics
from finsight.tools.digest import Findings, compare
from finsight.tools.scorecard import build_scorecard
from finsight.tools.thesis import fundamental_evidence, valuation_evidence

log = logging.getLogger(__name__)
# Fixed, so changing the research period never looks like a change in the company.
YEARS = 10


def followed(memory: MemoryManager, demo: bool) -> list[str]:
    """Watchlist companies plus any with a thesis that is not marked as passed."""
    active = {t.ticker for t in memory.theses(demo) if t.status != "passed"}
    return sorted(active | set(memory.watchlist()))


def gather(service: FinanceService, ticker: str) -> Findings:
    """Fetch each part separately so one failing provider does not hide the others."""
    found = Findings()
    now = datetime.now(UTC)
    data = None

    def attempt(label, fetch):
        try:
            return fetch()
        except Exception as exc:
            log.warning("digest ticker=%s part=%s failed", ticker, label, exc_info=True)
            found.problems.append(f"{label}: {error_message(exc, 200)}")

    found.filings = attempt("Filings", lambda: service.filings(ticker))
    data = attempt("Financials", lambda: service.financials(ticker, YEARS))
    if data:
        analysis = fundamental_metrics(data)
        found.scorecard = build_scorecard(data.company, analysis)
        found.evidence.update(fundamental_evidence(analysis, now))
    found.prices = attempt("Prices", lambda: service.prices(ticker, 1))
    if data and found.prices:
        quote = attempt("Valuation", lambda: service.snapshot(ticker))
        if quote:
            market = add_valuation(market_metrics(found.prices), quote, data)
            found.evidence.update(valuation_evidence(market, now))
    return found


def run_digest(settings, on_company=None, service=None, today: date | None = None):
    """Check all followed companies, store the results and return the new events."""
    settings.prepare()
    memory = MemoryManager(settings.data_dir)
    service = service or FinanceService(settings)
    demo, today = settings.mode == "demo", today or date.today()
    theses = {t.ticker: t for t in memory.theses(demo)}
    changes: list[DigestEvent] = []
    for ticker in followed(memory, demo):
        if on_company:
            on_company(ticker)
        found = gather(service, ticker)
        memory.record_evidence(ticker, demo, found.evidence)
        # Read back so that parts which failed today keep their last known figures.
        found.evidence = memory.evidence(ticker, demo)
        events, state = compare(
            ticker, demo, memory.check_state(ticker, demo), found, theses.get(ticker), today
        )
        memory.save_check(state, events)
        changes += events
    return changes


def render_digest(memory: MemoryManager, demo: bool, days: int = 7) -> str:
    """Plain-text summary of the last few days, one section per followed company."""
    tickers = followed(memory, demo)
    if not tickers:
        return "No companies followed. Add one to your watchlist or write a thesis."
    events = memory.digest_events(demo, datetime.now(UTC) - timedelta(days=days))
    lines = [f"Watchlist digest, last {days} days" + (" (synthetic demo data)" if demo else "")]
    for ticker in tickers:
        state = memory.check_state(ticker, demo)
        lines += ["", ticker]
        mine = [e for e in events if e.ticker == ticker]
        for event in mine:
            mark = "!" if event.urgent else "-"
            lines.append(f"  {mark} {event.created_at:%Y-%m-%d} {event.detail}")
            if event.url:
                lines.append(f"    {event.url}")
        if state is None:
            lines.append("  Not checked yet.")
            continue
        if not mine:
            lines.append("  Nothing new.")
        lines += [f"  ? Couldn't check {problem}" for problem in state.problems]
    return "\n".join(lines)
