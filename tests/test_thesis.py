import pandas as pd
import pytest
from pydantic import ValidationError

from finsight.config import Settings
from finsight.memory.manager import MemoryManager
from finsight.models.schemas import ResearchRequest
from finsight.models.thesis import Condition, JournalEntry, Thesis
from finsight.runtime import approval, run_research
from finsight.thesis_ui import METRIC_LABELS, build_conditions
from finsight.tools.thesis import check_thesis


@pytest.fixture
def settings(tmp_path):
    return Settings(FINSIGHT_DATA_DIR=tmp_path, FINSIGHT_MODE="demo", _env_file=None).prepare()


def approve(settings, action, decision=True):
    action_id, _ = approval(settings, action=action)
    return approval(settings, action_id=action_id, decision=decision)


def save(settings, **values):
    thesis = Thesis(**{"ticker": "MSFT", "demo": True, "reason": "Durable margins", **values})
    approve(settings, {"kind": "save_thesis", "thesis": thesis.model_dump(mode="json")})


def test_research_updates_condition_checks(settings):
    save(
        settings,
        conditions=[
            Condition(metric="operating_margin", operator="at least", threshold=0.2),
            Condition(metric="operating_margin", operator="at least", threshold=0.5),
            Condition(metric="debt", operator="at most", threshold=100e9),
            Condition(text="Management stays focused"),
            Condition(text="No major lawsuit", manual_status="holding"),
        ],
    )
    memory = MemoryManager(settings.data_dir)
    thesis = memory.theses(demo=True)[0]

    def statuses():
        return [c.status for c in check_thesis(thesis, memory.evidence("MSFT", True))]

    assert statuses() == ["can't tell"] * 4 + ["holding"]
    run_research(settings, ResearchRequest(ticker="MSFT", years=10))
    assert statuses() == ["holding", "broken", "holding", "can't tell", "holding"]
    assert memory.evidence("MSFT", True)["pe_fy"].value > 0
    assert memory.evidence("MSFT", False) == {}
    # A market-only run must not wipe the fundamentals already researched.
    run_research(settings, ResearchRequest(ticker="MSFT", focus=["market"]))
    assert statuses()[0] == "holding"


def test_demo_and_live_theses_are_separate_and_need_approval(settings):
    memory = MemoryManager(settings.data_dir)
    live = Thesis(ticker="MSFT", demo=False, reason="Live idea")
    action = {"kind": "save_thesis", "thesis": live.model_dump(mode="json")}
    approve(settings, action, decision=False)
    assert memory.theses(demo=False) == []
    approve(settings, action)
    save(settings)
    approve(settings, {"kind": "delete_thesis", "ticker": "MSFT", "demo": True})
    assert memory.theses(demo=True) == []
    assert memory.theses(demo=False)[0].reason == "Live idea"


def test_journal_is_append_only(settings):
    memory = MemoryManager(settings.data_dir)
    first = JournalEntry(
        ticker="MSFT", demo=True, decision="watching", reasoning="Too expensive", confidence=3
    )
    action = {"kind": "add_journal_entry", "entry": first.model_dump(mode="json")}
    approve(settings, action)
    with pytest.raises(Exception, match="UNIQUE"):
        memory.apply_approved("another", {**action, "entry": {**action["entry"], "confidence": 5}})
    fix = first.model_copy(update={"id": "b" * 32, "corrects": first.id, "confidence": 4})
    approve(settings, {"kind": "add_journal_entry", "entry": fix.model_dump(mode="json")})
    assert [e.confidence for e in memory.journal("MSFT", True)] == [4, 3]
    stray = first.model_copy(update={"id": "c" * 32, "corrects": "missing"})
    with pytest.raises(ValueError, match="not found"):
        memory.apply_approved(
            "stray", {"kind": "add_journal_entry", "entry": stray.model_dump(mode="json")}
        )


def test_condition_validation_and_editor_units():
    with pytest.raises(ValidationError):
        Condition(metric="made_up", threshold=1)
    with pytest.raises(ValidationError):
        Condition(text="  ")
    measured = pd.DataFrame(
        [
            {"Metric": METRIC_LABELS["operating_margin"], "Rule": "at least", "Target": 20},
            {"Metric": METRIC_LABELS["debt"], "Rule": "at most", "Target": 40},
            {"Metric": None, "Rule": None, "Target": None},
        ]
    )
    written = pd.DataFrame([{"Condition": "CEO stays", "My check": None}])
    result = build_conditions(measured, written)
    assert result[0].threshold == pytest.approx(0.2)
    assert result[1].threshold == pytest.approx(40e9)
    assert [c.label for c in result] == [
        "Operating margin at least 20.0%",
        "Debt at most $40.00B",
        "CEO stays",
    ]
    with pytest.raises(ValueError, match="both"):
        build_conditions(measured.assign(Target=None), written)
