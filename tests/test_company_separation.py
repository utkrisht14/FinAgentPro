"""Research on one company must never see another company's saved files."""

from typing import TypedDict

import pytest
from deepagents.middleware.filesystem import _check_fs_permission
from langgraph.graph import END, START, StateGraph
from langgraph.store.memory import InMemoryStore

from finsight.backends.factory import build_backend, read_only_persistent_paths
from finsight.config import Settings
from finsight.data.artifacts import artifact_folder, belongs_to
from finsight.data.service import FinanceService
from finsight.mcp.client import connect_finance


class GraphState(TypedDict, total=False):
    files: dict
    checked: bool


@pytest.fixture
def settings(tmp_path):
    return Settings(FINSIGHT_DATA_DIR=tmp_path, FINSIGHT_MODE="demo", _env_file=None).prepare()


def test_file_tools_only_reach_the_company_of_the_run(settings):
    service = FinanceService(settings)
    own = service.offload("AAPL", "shared words from Apple", ".txt")
    others = [service.offload("COST", "shared words from Costco", ".txt")]
    settings.mode = "live"  # Real and made-up figures for one company stay apart too.
    others.append(service.offload("AAPL", "shared words from the other mode", ".txt"))
    (settings.data_dir / "artifacts" / "old.txt").write_text("shared words, old layout")
    (settings.data_dir / "reports" / "cost.md").write_text("shared words from a Costco report")

    backend = build_backend(settings.data_dir, InMemoryStore(), artifact_folder("demo", "AAPL"))

    def check(state):
        assert "Apple" in backend.read(f"/artifacts/{own}").file_data["content"]
        hidden = [f"/artifacts/{name}" for name in (*others, "old.txt")]
        escape = f"/artifacts/demo-AAPL/../{others[0]}"
        for path in (*hidden, "/reports/cost.md"):
            assert backend.read(path).error, path
        try:
            assert backend.read(escape).error
        except ValueError:
            pass  # Refusing the path outright is fine as well.
        for path in (None, "/", "/artifacts", "/artifacts/"):
            found = {match["path"] for match in backend.grep("shared words", path).matches or []}
            assert found <= {f"/artifacts/{own}"}, path
            listed = {item["path"] for item in backend.glob("**/*", path or "/").matches or []}
            assert not listed & {*hidden, "/reports/cost.md"}, path
        found = backend.grep("shared words", "/artifacts/demo-AAPL/").matches
        assert [match["path"] for match in found] == [f"/artifacts/{own}"]
        return {"checked": True}

    # The file tools only work inside a running graph.
    graph = StateGraph(GraphState)
    graph.add_node("check", check)
    graph.add_edge(START, "check")
    graph.add_edge("check", END)
    assert graph.compile().invoke({"files": {}})["checked"]


async def test_research_tools_refuse_other_companies(settings):
    service = FinanceService(settings)
    costco = service.offload("COST", "Costco text", ".txt")
    async with connect_finance(settings) as mcp:
        tools = {tool.name: tool for tool in await mcp.agent_tools("demo", "AAPL")}

        async def use(name, **arguments):
            return str(await tools[name].ainvoke(arguments))

        # A file fetched during the run can be read back by either path style.
        own = (await mcp.call("get_filing_evidence", ticker="AAPL"))["artifact"]
        for reference in (own, f"/artifacts/{own}"):
            assert "total_characters" in await use("read_research_artifact", artifact=reference)
        assert "AAPL" in await use("get_fundamentals", ticker="aapl", years=3)
        for reference in (costco, f"/artifacts/{costco}", f"demo-AAPL/../{costco}"):
            answer = await use("read_research_artifact", artifact=reference)
            assert "only AAPL" in answer and "Costco text" not in answer
            assert "only AAPL" in await use("calculate_financial_metrics", artifact=reference)
        assert "only AAPL" in await use("get_fundamentals", ticker="COST", years=3)


def test_references_must_be_a_plain_file_in_the_folder():
    folder = artifact_folder("live", "brk.b")
    assert folder == "live-BRK.B"
    assert belongs_to("live-BRK.B/a1.txt", folder) and belongs_to(
        "/artifacts/live-BRK.B/a1.txt", folder
    )
    for bad in ("a1.txt", "live-BRKxB/a1.txt", "live-BRK.B/..", "live-BRK.B/../x", "live-BRK.B\\a"):
        assert not belongs_to(bad, folder), bad


def test_ai_still_cannot_write_to_saved_files():
    rules = read_only_persistent_paths()
    for path in ("/artifacts/live-AAPL/a.txt", "/artifacts/live-COST/a.txt", "/reports/a.md"):
        assert _check_fs_permission(rules, "write", path) == "deny"
