"""Research steps are shown in plain words, with live progress and times."""

import re
import uuid

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from test_specialist_evidence import FlakyModel

from finsight.activity import activity_rows, duration, progress_line
from finsight.config import Settings
from finsight.mcp.client import connect_finance
from finsight.models.schemas import ResearchRequest
from finsight.workflows import research

SPECIALISTS = ["filing-risk-analyst", "fundamental-analyst", "market-analyst"]


async def live_run(tmp_path, monkeypatch, broken=(), question=None):
    """The whole live workflow, with made-up data and a scripted model."""
    demo = Settings(FINSIGHT_DATA_DIR=tmp_path, FINSIGHT_MODE="demo", _env_file=None).prepare()
    live = Settings(FINSIGHT_DATA_DIR=tmp_path, FINSIGHT_MODE="live", _env_file=None)
    model = FlakyModel(broken=broken, seen={})
    monkeypatch.setattr(research, "make_model", lambda settings: model)
    asked = {"question": question} if question else {}
    request = ResearchRequest(ticker="MSFT", **asked).model_dump()
    events, run_id = [], str(uuid.uuid4())
    async with connect_finance(demo) as mcp:
        graph = research.build_research_graph(
            live, mcp, InMemorySaver(), InMemoryStore(), InMemorySaver(), events.append
        )
        state = await graph.ainvoke(
            {"run_id": run_id, "request": request, "mode": "live"},
            config={"configurable": {"thread_id": run_id}},
        )
    return state["report"], events


async def test_live_run_reports_every_step_with_time_and_findings(tmp_path, monkeypatch):
    report, events = await live_run(tmp_path, monkeypatch)
    names = [item["agent"] for item in report["activity"]]
    assert names[-6:] == ["delegation", *SPECIALISTS, "synthesis-analyst", "Synthesis"]
    assert all(item["status"] == "complete" for item in report["activity"])
    assert all(item["seconds"] is not None for item in report["activity"])
    details = {item["agent"]: item["detail"] for item in report["activity"]}
    assert details["market-analyst"] == "0 findings"
    assert report["duration_seconds"] > 0
    # Every step that started in the live box also finished there.
    started = {item["agent"] for item in events if item["status"] == "running"}
    assert started == {item["agent"] for item in events if item["status"] == "complete"} - {
        "Research Manager"
    }


async def test_failed_specialist_is_visible(tmp_path, monkeypatch):
    report, _ = await live_run(tmp_path, monkeypatch, broken=("market-analyst",))
    rows = {row["Step"]: row for row in activity_rows(report["activity"])}
    assert rows["Analysing market performance"]["Status"] == "Failed"
    assert rows["Writing the report"]["Status"] == "Done"


async def test_failed_ai_leaves_no_step_open(tmp_path, monkeypatch):
    report, events = await live_run(tmp_path, monkeypatch, broken=tuple(SPECIALISTS))
    assert "failed" in {item["status"] for item in report["activity"]}
    last = {item["agent"]: item["status"] for item in events}
    assert "running" not in last.values()


def test_names_from_older_saved_reports_are_plain_too():
    old = [
        {
            "agent": "get_filing_evidence",
            "status": "complete",
            "detail": "MCP evidence validated",
            "seconds": 0.48,
        },
        {
            "agent": "market-analyst",
            "status": "complete",
            "detail": "Deep Agent task delegation",
        },
    ]
    assert activity_rows(old) == [
        {
            "Step": "Reading the latest SEC filing",
            "Status": "Done",
            "Result": "Data received and checked",
            "Time": "Under 1 s",
        },
        {
            "Step": "Analysing market performance",
            "Status": "Done",
            "Result": "Finished",
            "Time": "Not recorded",
        },
    ]
    for item in old + [{"agent": "some_new_tool", "status": "running", "detail": ""}]:
        assert not re.search(r"[_]|MCP|Deep Agent", progress_line(item))
    assert [duration(s) for s in (24.4, 87, 120)] == ["24 s", "1 min 27 s", "2 min 0 s"]
