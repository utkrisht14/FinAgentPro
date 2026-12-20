"""One small AI mistake must not end the whole research run."""

import uuid

import pytest
from langchain.agents.structured_output import ToolStrategy
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from test_deep_agent import ScriptedResearchModel

from finsight.agents.research_manager import build_manager, interpret_evidence
from finsight.agents.specialists import AnalystNotes, ResearchNarrative, specialist_specs
from finsight.config import Settings
from finsight.data.service import FinanceService
from finsight.mcp.client import connect_finance

NOTES = {"findings": [], "limitations": ["Scripted"]}
LIMIT_RECORD = {"text": "Only excerpts were read", "source_ids": ["filing:X"]}


class ClumsyModel(ScriptedResearchModel):
    """The filing analyst makes these calls in order; all other agents behave."""

    calls: list
    replies: list = []

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if "You are the filing-risk-analyst" not in str(messages[0].content):
            return super()._generate(messages, stop, run_manager, **kwargs)
        step = sum(isinstance(m, AIMessage) for m in messages)
        self.replies.append(str(messages[-1].content))
        name, args = self.calls[step]
        call = {"name": name, "args": args, "id": str(uuid.uuid4()), "type": "tool_call"}
        message = AIMessage(content="", tool_calls=[call])
        return ChatResult(generations=[ChatGeneration(message=message)])


@pytest.mark.parametrize(
    ("mistake", "reply"),
    [
        (("read_research_artifact", {"artifact": "../../secret.txt"}), "only MSFT"),
        (("read_research_artifact", {"artifact": "/artifacts/demo-MSFT/missing.txt"}), "not found"),
        (
            ("AnalystNotes", {"findings": [{"text": "x", "kind": "interpretation"}]}),
            "source_ids",
        ),
        (("AnalystNotes", {"findings": [], "limitations": [LIMIT_RECORD]}), None),
    ],
    ids=["refused file", "missing file", "invalid notes", "limitation as a record"],
)
async def test_research_finishes_after_a_mistake(tmp_path, mistake, reply):
    settings = Settings(FINSIGHT_DATA_DIR=tmp_path, FINSIGHT_MODE="demo", _env_file=None).prepare()
    model = ClumsyModel(calls=[mistake, ("AnalystNotes", NOTES)], replies=[])
    async with connect_finance(settings) as mcp:
        manager = build_manager(
            model,
            await mcp.agent_tools("demo", "MSFT"),
            tmp_path,
            InMemoryStore(),
            "demo-MSFT",
            InMemorySaver(),
        )
        narrative, _ = await interpret_evidence(
            manager,
            {
                "request": {"ticker": "MSFT", "focus": ["fundamentals", "market", "risk"]},
                "sources": [],
            },
            str(uuid.uuid4()),
        )
    assert narrative.executive_summary
    if reply is None:
        assert len(model.replies) == 1
    else:
        # The AI was told what was wrong and got another try.
        assert len(model.replies) == 2 and reply in model.replies[1]


def test_limitation_records_become_plain_text():
    for schema, extra in ((AnalystNotes, {}), (ResearchNarrative, {"executive_summary": "x"})):
        notes = schema(limitations=["Plain", LIMIT_RECORD], **extra)
        assert notes.limitations == ["Plain", "Only excerpts were read"]
        with pytest.raises(ValueError):
            schema(limitations=[{"unexpected": 1}], **extra)


def test_artifact_can_be_read_by_the_path_given_to_the_ai(tmp_path):
    service = FinanceService(
        Settings(FINSIGHT_DATA_DIR=tmp_path, FINSIGHT_MODE="demo", _env_file=None)
    )
    name = service.offload("MSFT", "filing text", ".txt")
    assert service.read_artifact(name)["text"] == "filing text"
    assert service.read_artifact(f"/artifacts/{name}")["text"] == "filing text"
    for path in (
        "/artifacts/../db/memory.sqlite",
        "../x.txt",
        "/artifacts/",
        str(tmp_path / "outside.txt"),
    ):
        with pytest.raises(ValueError, match="must stay within"):
            service.read_artifact(path)


def test_every_specialist_may_retry_invalid_notes():
    # Given a bare schema, LangChain picks a mode without retries for OpenAI models.
    for spec in specialist_specs([]):
        assert isinstance(spec["response_format"], ToolStrategy)
        assert spec["response_format"].handle_errors is True
