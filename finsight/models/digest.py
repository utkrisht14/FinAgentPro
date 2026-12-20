"""What the watchlist check remembers between runs and the changes it reports."""

from datetime import UTC, date, datetime
from typing import Literal

from pydantic import Field

from finsight.models.schemas import Model


class DigestEvent(Model):
    """One change. The ID repeats for the same change on the same day, so it is stored once."""

    id: str
    ticker: str
    demo: bool
    kind: Literal["filing", "condition", "rating", "red flag", "price", "review"]
    detail: str
    urgent: bool = False
    url: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class CompanyState(Model):
    """Last known facts for one company; None means that part was never checked."""

    ticker: str
    demo: bool
    checked_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    filings: list[str] | None = None
    latest_filed: date | None = None
    conditions: dict[str, str] | None = None
    ratings: dict[str, str] | None = None
    red_flags: list[str] | None = None
    condition_alerts: dict[str, date] = Field(default_factory=dict)
    price_alerted: date | None = None
    review_alerted: date | None = None
    problems: list[str] = Field(default_factory=list)
    failed_checks: int = 0
