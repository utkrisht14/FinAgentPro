"""Specialists get their evidence up front, and one failing specialist does not end a run."""

import uuid

import pytest
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from openai import APITimeoutError
from test_deep_agent import ScriptedResearchModel

from finsight.agents.evidence import SpecialistCalls, evidence_briefs
from finsight.agents.research_manager import build_manager, interpret_evidence
from finsight.agents.specialists import specialist_specs
from finsight.config import Settings
from finsight.data.service import FinanceService
from finsight.mcp.client import connect_finance
from finsight.tools.calculations import fundamental_metrics, market_metrics


class FlakyModel(ScriptedResearchModel):
    """Chosen specialists never get an answer; records what each specialist was given."""

    broken: tuple = ()
    seen: dict = {}

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        system = str(messages[0].content)
        for name in ("fundamental-analyst", "market-analyst", "filing-risk-analyst"):
            if f"You are the {name}" in system:
                self.seen.setdefault(name, "\n".join(str(m.content) for m in messages))
                if name in self.broken:
                    raise APITimeoutError(request=None)
        return super()._generate(messages, stop, run_manager, **kwargs)


async def run(tmp_path, model):
    settings = Settings(FINSIGHT_DATA_DIR=tmp_path, FINSIGHT_MODE="demo", _env_file=None).prepare()
    service = FinanceService(settings)
    briefs = evidence_briefs(
        fundamental_metrics(service.financials("MSFT", 3)),
        market_metrics(service.prices("MSFT", 3)),
        service.filing("MSFT"),
    )
    async with connect_finance(settings) as mcp:
        manager = build_manager(
            model,
            await mcp.agent_tools("demo", "MSFT"),
            tmp_path,
            InMemoryStore(),
            "demo-MSFT",
            InMemorySaver(),
            briefs,
        )
        request = {"ticker": "MSFT", "focus": ["fundamentals", "market", "risk"]}
        return await interpret_evidence(
            manager, {"request": request, "sources": []}, str(uuid.uuid4())
        )


async def test_each_specialist_receives_only_its_own_evidence(tmp_path):
    model = FlakyModel(seen={})
    await run(tmp_path, model)
    assert "free_cash_flow" in model.seen["fundamental-analyst"]
    assert "max_drawdown" in model.seen["market-analyst"]
    assert "filing:MSFT:" in model.seen["filing-risk-analyst"]
    assert "max_drawdown" not in model.seen["fundamental-analyst"]


async def test_report_survives_one_stuck_specialist_and_says_so(tmp_path):
    narrative, activity = await run(tmp_path, FlakyModel(broken=("market-analyst",), seen={}))
    status = {item["agent"]: item["status"] for item in activity}
    assert status.pop("market-analyst") == "failed"
    assert set(status.values()) == {"complete"}
    assert any("market-analyst did not finish" in text for text in narrative.limitations)


async def test_run_fails_when_every_specialist_is_stuck(tmp_path):
    broken = ("fundamental-analyst", "market-analyst", "filing-risk-analyst")
    # The MCP connection wraps errors raised inside it in exception groups.
    with pytest.raises(ExceptionGroup) as error:
        await run(tmp_path, FlakyModel(broken=broken, seen={}))
    assert "Every specialist failed" in repr(error.value)


class Request:
    def __init__(self, model):
        self.model, self.messages, self.model_settings = model, ["task"], {}

    def override(self, **changes):
        return changes


def test_openai_must_follow_the_answer_format():
    openai = ChatOpenAI(model="gpt-5.5", api_key="unused")
    changes = SpecialistCalls("evidence").wrap_model_call(Request(openai), lambda request: request)
    assert changes["model_settings"] == {"strict": True}
    assert changes["messages"][0].content == "evidence" and changes["messages"][1] == "task"
    other = SpecialistCalls().wrap_model_call(Request(ScriptedResearchModel()), lambda r: r)
    assert other == {"messages": ["task"], "model_settings": {}}
    for spec in specialist_specs([]):
        assert any(isinstance(m, SpecialistCalls) for m in spec["middleware"])
