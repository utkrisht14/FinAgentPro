import asyncio
import uuid

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.store.sqlite.aio import AsyncSqliteStore
from langgraph.types import Command

from finsight.config import Settings
from finsight.data.http import DataUnavailable
from finsight.errors import error_message
from finsight.mcp.client import connect_finance
from finsight.memory.manager import MemoryManager
from finsight.models.schemas import ResearchReport, ResearchRequest
from finsight.tools.thesis import evidence_from
from finsight.workflows.approvals import build_approval_graph
from finsight.workflows.research import build_research_graph


async def research(
    settings: Settings,
    request: ResearchRequest | None = None,
    run_id: str | None = None,
    on_event=None,
) -> ResearchReport:
    settings.prepare()
    run_id = run_id or str(uuid.uuid4())
    memory = MemoryManager(settings.data_dir)
    memory.sync_store()
    config = {"configurable": {"thread_id": run_id}}
    async with (
        connect_finance(settings) as mcp,
        AsyncSqliteSaver.from_conn_string(
            str(settings.data_dir / "db" / "research.sqlite")
        ) as saver,
        AsyncSqliteSaver.from_conn_string(
            str(settings.data_dir / "db" / "agents.sqlite")
        ) as agent_saver,
        AsyncSqliteStore.from_conn_string(str(settings.data_dir / "db" / "store.sqlite")) as store,
    ):
        await store.setup()
        graph = build_research_graph(settings, mcp, saver, store, agent_saver, on_event)
        if request is None:
            snapshot = await graph.aget_state(config)
            if not snapshot.values:
                raise ValueError("No checkpoint found for this research run.")
            if not snapshot.next and snapshot.values.get("report"):
                return ResearchReport.model_validate(snapshot.values["report"])
            if snapshot.values.get("mode", settings.mode) != settings.mode:
                raise ValueError("Select the original data mode before resuming this run.")
            ticker = snapshot.values["request"]["ticker"]
            initial = None
        else:
            ticker = request.ticker
            initial = {"run_id": run_id, "request": request.model_dump(), "mode": settings.mode}
        memory.track_run(run_id, ticker, "running")
        try:
            state = await graph.ainvoke(initial, config=config)
            report = ResearchReport.model_validate(state["report"])
            status = (
                "partial" if any(a["status"] == "failed" for a in report.activity) else "complete"
            )
            memory.track_run(run_id, ticker, status)
            memory.record_evidence(report.company.ticker, report.demo, evidence_from(report))
            return report
        except Exception:
            memory.track_run(run_id, ticker, "interrupted")
            raise


def approval(settings: Settings, *, action=None, action_id=None, decision=None):
    settings.prepare()
    action_id = action_id or str(uuid.uuid4())
    memory = MemoryManager(settings.data_dir)
    with SqliteSaver.from_conn_string(str(settings.data_dir / "db" / "approvals.sqlite")) as saver:
        graph = build_approval_graph(memory, saver)
        config = {"configurable": {"thread_id": action_id}}
        if action is not None:
            state = graph.invoke({"action_id": action_id, "action": action}, config)
        elif decision is not None:
            state = graph.invoke(Command(resume={"approved": decision is True}), config)
        else:
            state = graph.get_state(config).values
        return action_id, state


def pending_approvals(settings):
    settings.prepare()
    with SqliteSaver.from_conn_string(str(settings.data_dir / "db" / "approvals.sqlite")) as saver:
        graph = build_approval_graph(MemoryManager(settings.data_dir), saver)
        found = {}
        for checkpoint in list(saver.list(None)):
            tid = checkpoint.config["configurable"]["thread_id"]
            if tid in found:
                continue
            snapshot = graph.get_state({"configurable": {"thread_id": tid}})
            found[tid] = snapshot.values if snapshot.next else None
        return {key: value for key, value in found.items() if value is not None}


def run_research(*args, **kwargs):
    try:
        return asyncio.run(research(*args, **kwargs))
    except ExceptionGroup as exc:
        raise DataUnavailable(error_message(exc)) from exc
