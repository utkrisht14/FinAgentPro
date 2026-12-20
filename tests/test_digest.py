from datetime import UTC, date, datetime, timedelta

import pytest

from finsight.config import Settings
from finsight.data.http import DataUnavailable
from finsight.data.service import FinanceService
from finsight.memory.manager import MemoryManager
from finsight.models.schemas import Price, PriceHistory, ScoreArea, Scorecard, Source
from finsight.models.thesis import Condition, Evidence, Thesis
from finsight.tools.digest import Findings, compare
from finsight.workflows.digest import followed, render_digest, run_digest

TODAY = date(2026, 3, 2)


def check(previous, found, thesis=None, today=TODAY):
    events, state = compare("MSFT", False, previous, found, thesis, today)
    return [(e.kind, e.urgent) for e in events], state


def filing(accession, filed):
    return {"form": "10-K", "filed": filed, "accession": accession, "url": "https://example.com"}


def thesis(metric, threshold, **values):
    condition = Condition(metric=metric, threshold=threshold)
    return Thesis(ticker="MSFT", demo=False, reason="x", conditions=[condition], **values)


def evidence(metric, value):
    return Findings(evidence={metric: Evidence(value=value, researched_at=datetime.now(UTC))})


def prices(*closes, last=TODAY):
    rows = [Price(date=last - timedelta(days=7 * i), close=c) for i, c in enumerate(closes[::-1])]
    source = Source(id="p", url="demo://p", label="p")
    return Findings(prices=PriceHistory(ticker="MSFT", prices=rows[::-1], source=source))


def test_only_new_filings_are_reported_once():
    first = Findings(filings=[filing("a", "2025-02-01")])
    events, state = check(None, first)
    assert events == []
    newer = Findings(
        filings=[filing("b", "2026-02-01"), filing("a", "2025-02-01"), filing("old", "2020-02-01")]
    )
    events, state = check(state, newer)
    assert events == [("filing", True)]
    assert check(state, newer)[0] == []


def test_condition_break_recovery_and_missing_figure():
    rule = thesis("operating_margin", 0.2)
    _, state = check(None, evidence("operating_margin", 0.3), rule)
    events, state = check(state, evidence("operating_margin", None), rule)
    assert events == []
    events, state = check(state, evidence("operating_margin", 0.1), rule)
    assert events == [("condition", True)]
    assert check(state, evidence("operating_margin", 0.1), rule)[0] == []
    assert check(state, evidence("operating_margin", 0.3), rule)[0] == [("condition", False)]


def test_hovering_valuation_is_limited_to_one_change_a_week():
    rule = thesis("pe_fy", 20)
    _, state = check(None, evidence("pe_fy", 21), rule)
    events, state = check(state, evidence("pe_fy", 19), rule)
    assert events == [("condition", True)]
    events, state = check(state, evidence("pe_fy", 21), rule, TODAY + timedelta(days=1))
    assert events == []
    later = TODAY + timedelta(days=8)
    assert check(state, evidence("pe_fy", 21), rule, later)[0] == [("condition", False)]


def test_rating_and_red_flag_changes_ignore_missing_data():
    def card(rating, flags=(), unchecked=()):
        return Findings(
            scorecard=Scorecard(
                areas=[ScoreArea(name="Growth", rating=rating, checks=[])],
                red_flags=[{"name": f, "detail": "d"} for f in flags],
                unchecked_flags=list(unchecked),
            )
        )

    _, state = check(None, card("Strong"))
    events, state = check(state, card("Not enough data"))
    assert events == []
    events, state = check(state, card("Weak", ["Shrinking sales"]))
    assert events == [("rating", False), ("red flag", True)]
    events, state = check(state, card("Weak", unchecked=["Shrinking sales"]))
    assert events == []
    assert check(state, card("Weak", ["Shrinking sales"]))[0] == []
    assert check(state, card("Weak"))[0] == [("red flag", False)]


def test_price_moves_and_review_dates():
    assert check(None, prices(100, 150))[0] == []
    _, state = check(None, prices(100, 101))
    assert check(state, prices(100, 109))[0] == []
    assert check(state, prices(100, 150, last=TODAY - timedelta(days=30)))[0] == []
    events, state = check(state, prices(100, 88))
    assert events == [("price", False)]
    assert check(state, prices(100, 88), today=TODAY + timedelta(days=1))[0] == []

    due = thesis("roe", 0.1, review_date=TODAY)
    events, state = check(None, Findings(), due)
    assert events == [("review", False)]
    assert check(state, Findings(), due)[0] == []


class ChangingService(FinanceService):
    """Demo data that can be made to fail or worsen between checks."""

    failing = False
    margin = None

    def financials(self, ticker, years=5):
        if self.failing:
            raise DataUnavailable("SEC is down")
        data = super().financials(ticker, years)
        if self.margin is not None:
            latest = data.periods[-1].values
            latest["operating_income"] = latest["revenue"] * self.margin
        return data


def test_full_check_survives_an_outage_then_reports_the_change(tmp_path):
    settings = Settings(FINSIGHT_DATA_DIR=tmp_path, FINSIGHT_MODE="demo", _env_file=None).prepare()
    memory = MemoryManager(tmp_path)
    assert "No companies followed" in render_digest(memory, True)
    for name, note in (
        (
            "a",
            Thesis(
                ticker="MSFT",
                demo=True,
                reason="x",
                conditions=[Condition(metric="operating_margin", threshold=0.2)],
            ),
        ),
        ("b", Thesis(ticker="KO", demo=True, reason="x", status="passed")),
    ):
        memory.apply_approved(name, {"kind": "save_thesis", "thesis": note.model_dump(mode="json")})
    memory.apply_approved("c", {"kind": "add_watchlist", "ticker": "AAPL"})
    assert followed(memory, True) == ["AAPL", "MSFT"]

    service = ChangingService(settings)
    assert run_digest(settings, service=service) == []
    assert "Nothing new." in render_digest(memory, True)

    service.failing = True
    assert run_digest(settings, service=service) == []
    state = memory.check_state("MSFT", True)
    assert state.problems == ["Financials: SEC is down"]
    assert state.conditions == {"Operating margin at least 20.0%": "holding"}
    assert "Couldn't check Financials" in render_digest(memory, True)

    service.failing, service.margin = False, 0.1
    events = run_digest(settings, service=service)
    broken = [e for e in events if e.kind == "condition"]
    assert [(e.ticker, e.urgent) for e in broken] == [("MSFT", True)]
    assert "! " in render_digest(memory, True)
    assert run_digest(settings, service=service) == []
    assert memory.check_state("MSFT", True).failed_checks == 0


def test_interrupted_save_records_nothing(tmp_path):
    memory = MemoryManager(tmp_path)
    _, state = check(None, Findings())
    with pytest.raises(AttributeError):
        memory.save_check(state, [None])
    assert memory.check_state("MSFT", False) is None
