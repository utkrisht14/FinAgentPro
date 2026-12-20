"""The user's own investment notes: theses, conditions to watch and decisions."""

import uuid
from datetime import UTC, date, datetime
from typing import Literal

from pydantic import Field, field_validator, model_validator

from finsight.models.schemas import Company, Model

# Metric key -> (label, unit). Percent targets are stored as fractions, billions as USD.
CONDITION_METRICS = {
    "revenue_growth": ("Revenue growth, latest year", "percent"),
    "revenue_cagr": ("Revenue growth per year, full period", "percent"),
    "gross_margin": ("Gross margin", "percent"),
    "operating_margin": ("Operating margin", "percent"),
    "net_margin": ("Net margin", "percent"),
    "fcf_margin": ("Free cash flow margin", "percent"),
    "roe": ("Return on equity", "percent"),
    "share_change": ("Share count change, latest year", "percent"),
    "revenue": ("Revenue", "billions"),
    "free_cash_flow": ("Free cash flow", "billions"),
    "debt": ("Debt", "billions"),
    "current_ratio": ("Current ratio", "times"),
    "debt_to_equity": ("Debt to equity", "times"),
    "interest_coverage": ("Interest cover", "times"),
    "cash_conversion": ("Operating cash flow / net income", "times"),
    "pe_fy": ("Price / earnings, fiscal year", "times"),
    "ps_fy": ("Price / sales, fiscal year", "times"),
    "price_fcf_fy": ("Price / free cash flow, fiscal year", "times"),
}
UNIT_SCALE = {"percent": 0.01, "billions": 1e9, "times": 1}
STATUSES = ("researching", "watching", "owned", "passed")
DECISIONS = ("note", "bought", "added", "held", "reduced", "sold", "watching", "passed")


def describe(metric: str, value: float) -> str:
    unit = CONDITION_METRICS[metric][1]
    number = value / UNIT_SCALE[unit]
    if unit == "percent":
        return f"{number:,.1f}%"
    return f"${number:,.2f}B" if unit == "billions" else f"{number:,.2f}x"


class Condition(Model):
    """A measurable rule (metric, operator, threshold) or a written one the user checks."""

    text: str = ""
    metric: str | None = None
    operator: Literal["at least", "at most"] = "at least"
    threshold: float | None = None
    manual_status: Literal["not checked", "holding", "broken"] = "not checked"

    @model_validator(mode="after")
    def complete(self):
        if self.metric is None:
            if not self.text.strip():
                raise ValueError("A written condition needs text.")
        elif self.metric not in CONDITION_METRICS:
            raise ValueError("Unknown condition metric.")
        elif self.threshold is None:
            raise ValueError("A measurable condition needs a target.")
        return self

    @property
    def label(self) -> str:
        if self.metric is None:
            return self.text
        name = CONDITION_METRICS[self.metric][0]
        return f"{name} {self.operator} {describe(self.metric, self.threshold)}"


class _Note(Model):
    ticker: str
    demo: bool

    @field_validator("ticker")
    @classmethod
    def normalize_ticker(cls, value):
        return Company.valid_ticker(value)


class Thesis(_Note):
    status: Literal[STATUSES] = "researching"
    reason: str = Field(min_length=1)
    risks: str = ""
    conditions: list[Condition] = Field(default_factory=list)
    review_date: date | None = None
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ScoreSnapshot(Model):
    """What the scorecard said when a decision was recorded."""

    run_id: str
    last_period: str | None = None
    ratings: dict[str, str] = Field(default_factory=dict)
    red_flags: list[str] = Field(default_factory=list)
    estimated_areas: list[str] = Field(default_factory=list)


class JournalEntry(_Note):
    """One permanent entry. Mistakes are corrected by a later entry pointing at it."""

    id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    decision: Literal[DECISIONS]
    reasoning: str = Field(min_length=1)
    confidence: int = Field(ge=1, le=5)
    corrects: str | None = None
    scorecard: ScoreSnapshot | None = None


class Evidence(Model):
    """Latest researched value of one condition metric; None means it was unavailable."""

    value: float | None
    period: str | None = None
    researched_at: datetime
    estimated: bool = False


class ConditionCheck(Model):
    condition: Condition
    status: Literal["holding", "broken", "can't tell"]
    evidence: Evidence | None = None

    @property
    def label(self) -> str:
        """The condition in words, marked when it was checked on an estimate."""
        mark = " (estimated)" if self.evidence and self.evidence.estimated else ""
        return self.condition.label + mark
