"""One line per followed company, built from what is already stored. No AI, no network."""

from datetime import UTC, date, datetime, timedelta

from pydantic import Field

from finsight.models.digest import DigestEvent
from finsight.models.schemas import Model
from finsight.models.thesis import ConditionCheck, Thesis
from finsight.tools.thesis import check_thesis

RECENT_DAYS = 30
RATING_ORDER = ("Strong", "Mixed", "Weak", "Not enough data")
# Latest-year figures shown from the last saved report: key, label, percent.
KEY_NUMBERS = (
    ("revenue_growth", "Revenue growth", True),
    ("operating_margin", "Operating margin", True),
    ("fcf_margin", "Free cash flow margin", True),
    ("roic", "ROIC", True),
    ("share_change", "Share count change", True),
    ("pe_fy", "Price / earnings", False),
)


class CompanyStatus(Model):
    """Everything the My companies page shows for one company."""

    ticker: str
    name: str = ""
    status: str = "watching"
    on_watchlist: bool = False
    thesis: Thesis | None = None
    ratings: dict[str, str] = Field(default_factory=dict)
    red_flags: list[str] = Field(default_factory=list)
    conditions: list[ConditionCheck] = Field(default_factory=list)
    changes: list[DigestEvent] = Field(default_factory=list)
    latest_filed: date | None = None
    review_overdue: bool = False
    checked_at: datetime | None = None
    problems: list[str] = Field(default_factory=list)
    report_id: str | None = None
    report_date: datetime | None = None
    numbers: dict[str, float | None] = Field(default_factory=dict)

    @property
    def urgent(self) -> int:
        return sum(event.urgent for event in self.changes)

    @property
    def broken(self) -> list[str]:
        return [check.label for check in self.conditions if check.status == "broken"]

    def attention(self) -> tuple[str, str, str]:
        """Card label, its colour and the one line that matters most, most serious first."""
        important = [e for e in self.changes if e.urgent]
        if important:
            return "Important change", "red", important[0].detail
        if self.broken:
            return "Condition broken", "red", f"Broken: {self.broken[0]}"
        if self.review_overdue and self.thesis:
            return "Review due", "orange", f"Your review was due on {self.thesis.review_date}"
        if self.checked_at is None:
            return "Not checked yet", "gray", "Use Check now to record a starting point"
        if self.changes:
            return "Updated", "blue", self.changes[0].detail
        return "On track", "green", f"Nothing new in the last {RECENT_DAYS} days"

    @property
    def needs_attention(self) -> bool:
        return self.attention()[1] in ("red", "orange")

    def rating_summary(self) -> str:
        if not self.ratings:
            return "Not checked yet"
        counts = [(r, list(self.ratings.values()).count(r)) for r in RATING_ORDER]
        return " · ".join(f"{n} {r}" for r, n in counts if n)

    def condition_summary(self) -> str:
        if not self.conditions:
            return "None set" if self.thesis else "No thesis"
        holding = sum(c.status == "holding" for c in self.conditions)
        text = f"{holding} of {len(self.conditions)} holding"
        return f"⚠️ {len(self.broken)} broken · " + text if self.broken else text


def company_statuses(memory, demo: bool, today: date | None = None) -> list[CompanyStatus]:
    """Followed companies, those needing attention first: important changes, broken
    conditions, then overdue reviews."""
    from finsight.workflows.digest import followed

    today = today or date.today()
    theses = {t.ticker: t for t in memory.theses(demo)}
    watchlist = set(memory.watchlist())
    since = datetime.now(UTC) - timedelta(days=RECENT_DAYS)
    events = memory.digest_events(demo, since)
    tickers = followed(memory, demo)
    reports = _latest_reports(memory, demo, set(tickers))
    result = []
    for ticker in tickers:
        thesis = theses.get(ticker)
        state = memory.check_state(ticker, demo)
        item = CompanyStatus(
            ticker=ticker,
            status=thesis.status if thesis else "watching",
            on_watchlist=ticker in watchlist,
            thesis=thesis,
            changes=[e for e in events if e.ticker == ticker],
            review_overdue=bool(thesis and thesis.review_date and thesis.review_date <= today),
        )
        if thesis:
            item.conditions = check_thesis(thesis, memory.evidence(ticker, demo))
        if state:
            item.ratings = state.ratings or {}
            item.red_flags = state.red_flags or []
            item.latest_filed = state.latest_filed
            item.checked_at = state.checked_at
            item.problems = state.problems
        report = reports.get(ticker)
        if report:
            item.name = report.company.name
            item.report_id, item.report_date = report.run_id, report.created_at
            item.numbers = _numbers(report)
        result.append(item)
    return sorted(
        result,
        key=lambda c: (-c.urgent, -len(c.broken), not c.review_overdue, -len(c.changes), c.ticker),
    )


def _latest_reports(memory, demo: bool, tickers: set[str]) -> dict:
    """The newest saved report per company in this mode; saved reports are listed newest first."""
    found = {}
    for saved in memory.reports():
        if saved["ticker"] in found or saved["ticker"] not in tickers:
            continue
        report = memory.load_report(saved["run_id"])
        if report and report.demo == demo:
            found[saved["ticker"]] = report
    return found


def _numbers(report) -> dict[str, float | None]:
    latest = {}
    if report.fundamental and report.fundamental.metrics:
        latest = dict(list(report.fundamental.metrics.values())[-1])
    if report.market:
        latest.update(report.market.valuation_metrics)
    return {key: latest.get(key) for key, _, _ in KEY_NUMBERS}
