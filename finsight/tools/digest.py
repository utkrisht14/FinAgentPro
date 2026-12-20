"""Compare a company's latest facts with the previous check; no network and no model."""

from dataclasses import dataclass, field
from datetime import date, timedelta

from finsight.models.digest import CompanyState, DigestEvent
from finsight.models.schemas import PriceHistory, Scorecard
from finsight.models.thesis import Evidence, Thesis
from finsight.tools.scorecard import ESTIMATE_NOTE
from finsight.tools.thesis import VALUATION_METRICS, check_thesis

PRICE_MOVE = 0.10
QUIET_DAYS = timedelta(days=7)
NO_RATING = "Not enough data"


@dataclass
class Findings:
    """What one check managed to fetch; None marks a part that failed."""

    filings: list[dict] | None = None
    scorecard: Scorecard | None = None
    prices: PriceHistory | None = None
    evidence: dict[str, Evidence] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)


def weekly_move(history: PriceHistory, today: date) -> tuple[float, date, date] | None:
    """Change over about a week, or None when prices are stale or too sparse."""
    last = history.prices[-1] if history.prices else None
    if last is None or today - last.date > QUIET_DAYS:
        return None
    earlier = [p for p in history.prices if p.date <= last.date - QUIET_DAYS]
    if not earlier or (last.date - earlier[-1].date).days > 12:
        return None
    return last.close / earlier[-1].close - 1, earlier[-1].date, last.date


def compare(
    ticker: str,
    demo: bool,
    previous: CompanyState | None,
    found: Findings,
    thesis: Thesis | None,
    today: date,
) -> tuple[list[DigestEvent], CompanyState]:
    """Return changes and the state to remember. A first check only sets the baseline.

    Failed or missing figures keep their previous value, so an outage is never
    reported as a change and a real change is still noticed afterwards.
    """
    state = previous.model_copy(deep=True) if previous else CompanyState(ticker=ticker, demo=demo)
    state.checked_at = CompanyState(ticker=ticker, demo=demo).checked_at
    state.problems = found.problems
    state.failed_checks = state.failed_checks + 1 if found.problems else 0
    events = []

    def report(kind, subject, detail, urgent=False, url=None):
        events.append(
            DigestEvent(
                id=f"{demo}:{ticker}:{kind}:{subject}:{today}",
                ticker=ticker,
                demo=demo,
                kind=kind,
                detail=detail,
                urgent=urgent,
                url=url,
            )
        )

    if found.filings is not None:
        _compare_filings(state, found.filings, report)
    if found.scorecard is not None and not found.scorecard.unavailable_reason:
        _compare_scorecard(state, found.scorecard, report)
    _compare_conditions(state, thesis, found.evidence, today, report)

    move = weekly_move(found.prices, today) if found.prices else None
    quiet = state.price_alerted and today - state.price_alerted < QUIET_DAYS
    if previous and move and abs(move[0]) >= PRICE_MOVE and not quiet:
        report("price", "week", f"Price moved {move[0]:+.1%} from {move[1]} to {move[2]}")
        state.price_alerted = today
    due = thesis.review_date if thesis else None
    if due and due <= today and state.review_alerted != due:
        report("review", due, f"Your thesis review was due on {due}")
        state.review_alerted = due
    return events, state


def _compare_filings(state, filings, report):
    if state.filings is not None:
        for item in sorted(filings, key=lambda f: f["filed"]):
            # Older filings can reappear in the list; only newer ones count as news.
            is_recent = state.latest_filed is None or item["filed"] >= str(state.latest_filed)
            if item["accession"] not in state.filings and is_recent:
                report(
                    "filing",
                    item["accession"],
                    f"New {item['form']} filed on {item['filed']}",
                    urgent=True,
                    url=item["url"],
                )
    state.filings = [f["accession"] for f in filings]
    if filings:
        state.latest_filed = date.fromisoformat(max(str(f["filed"]) for f in filings))


def _compare_scorecard(state, card, report):
    ratings = {a.name: a.rating for a in card.areas if a.rating != NO_RATING}
    notes = {a.name: ESTIMATE_NOTE for a in card.areas if a.estimated}
    for area, rating in ratings.items():
        before = (state.ratings or {}).get(area)
        if before and before != rating:
            note = notes.get(area, "")
            report("rating", area, f"{area} rating changed from {before} to {rating}{note}")
    state.ratings = {**(state.ratings or {}), **ratings}

    flags = {f.name: f.detail for f in card.red_flags}
    if state.red_flags is not None:
        for name, detail in flags.items():
            if name not in state.red_flags:
                report("red flag", name, f"New red flag: {name}. {detail}", urgent=True)
        for name in state.red_flags:
            if name not in flags and name not in card.unchecked_flags:
                report("red flag", name, f"Red flag cleared: {name}")
    kept = [n for n in state.red_flags or [] if n in card.unchecked_flags and n not in flags]
    state.red_flags = [*flags, *kept]


def _compare_conditions(state, thesis, evidence, today, report):
    before, after = state.conditions or {}, {}
    for check in check_thesis(thesis, evidence) if thesis else []:
        condition = check.condition
        if condition.metric is None:
            continue
        label, status = condition.label, check.status
        known = before.get(label)
        if status == "can't tell":
            status = known
        elif known and status != known:
            alerted = state.condition_alerts.get(label)
            if condition.metric in VALUATION_METRICS and alerted and today - alerted < QUIET_DAYS:
                # Prices hover around a target; keep the old status and look again later.
                status = known
            else:
                broken = status == "broken"
                report(
                    "condition",
                    label,
                    f"Condition {'broken' if broken else 'holds again'}: {check.label}",
                    urgent=broken,
                )
                state.condition_alerts[label] = today
        if status:
            after[label] = status
    state.conditions = after
    state.condition_alerts = {k: v for k, v in state.condition_alerts.items() if k in after}
