"""Exercise the actual Deep Agent task tool with a scripted, offline chat model."""

import uuid

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore

from finsight.agents.research_manager import build_manager, interpret_evidence
from finsight.config import Settings
from finsight.mcp.client import connect_finance


class ScriptedResearchModel(BaseChatModel):
    @property
    def _llm_type(self):
        return "scripted-finsight-test"

    def bind_tools(self, tools, *, tool_choice=None, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        system = str(messages[0].content)
        completed = {
            call["name"] for m in messages if isinstance(m, AIMessage) for call in m.tool_calls
        }
        if "You manage a financial research workspace" in system:
            done = {
                call["args"].get("subagent_type")
                for m in messages
                if isinstance(m, AIMessage)
                for call in m.tool_calls
                if call["name"] == "task"
            }
            if "write_todos" not in completed:
                name, args = (
                    "write_todos",
                    {
                        "todos": [
                            {
                                "content": "Delegate fundamental, market and risk research",
                                "status": "in_progress",
                            }
                        ]
                    },
                )
            else:
                remaining = [
                    n
                    for n in (
                        "fundamental-analyst",
                        "market-analyst",
                        "filing-risk-analyst",
                        "synthesis-analyst",
                    )
                    if n not in done
                ]
                if remaining:
                    name, args = (
                        "task",
                        {
                            "subagent_type": remaining[0],
                            "description": "Analyse MSFT with supplied synthetic evidence. Return cited findings.",
                        },
                    )
                else:
                    name, args = (
                        "ResearchNarrative",
                        {
                            "executive_summary": "Scripted integration test: no real model inference."
                        },
                    )
        else:
            # The true subagent executes an MCP tool before returning typed notes.
            selected = (
                "get_fundamentals"
                if "You are the fundamental-analyst" in system
                else "get_market_analysis"
                if "You are the market-analyst" in system
                else "get_filing_evidence"
                if "You are the filing-risk-analyst" in system
                else None
            )
            if selected and selected not in completed:
                name, args = selected, {"ticker": "MSFT"}
            else:
                name, args = (
                    "AnalystNotes",
                    {"findings": [], "limitations": ["Scripted model fixture"]},
                )
        message = AIMessage(
            content="",
            tool_calls=[{"name": name, "args": args, "id": str(uuid.uuid4()), "type": "tool_call"}],
        )
        return ChatResult(generations=[ChatGeneration(message=message)])


async def test_deep_agent_delegates_three_specialists_and_synthesis(tmp_path):
    settings = Settings(FINSIGHT_DATA_DIR=tmp_path, FINSIGHT_MODE="demo", _env_file=None).prepare()
    async with connect_finance(settings) as mcp:
        manager = build_manager(
            ScriptedResearchModel(),
            await mcp.agent_tools("demo", "MSFT"),
            tmp_path,
            InMemoryStore(),
            "demo-MSFT",
            InMemorySaver(),
        )
        narrative, activity = await interpret_evidence(
            manager,
            {
                "request": {"ticker": "MSFT", "focus": ["fundamentals", "market", "risk"]},
                "sources": [],
            },
            str(uuid.uuid4()),
        )
        assert "Scripted" in narrative.executive_summary
        assert {a["agent"] for a in activity} == {
            "fundamental-analyst",
            "market-analyst",
            "filing-risk-analyst",
            "synthesis-analyst",
        }
