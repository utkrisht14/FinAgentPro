import uuid

from finsight.config import Settings
from finsight.reports.generator import render_report
from finsight.runtime import research


async def test_checkpointed_research_resume_without_refetch(tmp_path, monkeypatch):
    from finsight.models.schemas import ResearchRequest

    settings = Settings(FINSIGHT_DATA_DIR=tmp_path, FINSIGHT_MODE="demo", _env_file=None).prepare()
    run_id = str(uuid.uuid4())
    report = await research(settings, ResearchRequest(ticker="MSFT"), run_id=run_id)
    assert report.fundamental and report.market and report.risk
    artifacts = list((tmp_path / "artifacts").rglob("*.*"))
    reloaded = await research(settings, run_id=run_id)
    assert reloaded.model_dump() == report.model_dump()
    assert list((tmp_path / "artifacts").rglob("*.*")) == artifacts
    assert "SYNTHETIC DEMO" in render_report(reloaded)


async def test_resume_after_intermediate_node_does_not_repeat_sec(tmp_path):
    from collections import Counter

    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    from finsight.data.service import FinanceService
    from finsight.models.schemas import ResearchRequest
    from finsight.tools.calculations import fundamental_metrics, market_metrics
    from finsight.workflows.research import build_research_graph

    settings = Settings(FINSIGHT_DATA_DIR=tmp_path, FINSIGHT_MODE="demo", _env_file=None).prepare()
    service = FinanceService(settings)
    calls = Counter()

    class Client:
        async def call(self, name, **args):
            calls[name] += 1
            if name == "get_company_info":
                return service.company(args["ticker"]).model_dump(mode="json")
            if name == "get_fundamentals":
                data = service.financials(**args)
                return {
                    "analysis": fundamental_metrics(data).model_dump(mode="json"),
                    "artifact": "financials.json",
                }
            if name == "get_market_analysis":
                data = service.prices(**args)
                return {
                    "analysis": market_metrics(data).model_dump(mode="json"),
                    "artifact": "market.json",
                }
            return service.filing(**args).model_dump(mode="json")

    config = {"configurable": {"thread_id": str(uuid.uuid4())}}
    async with AsyncSqliteSaver.from_conn_string(str(tmp_path / "db" / "resume.sqlite")) as saver:
        graph = build_research_graph(settings, Client(), saver, interrupt_after=["fundamentals"])
        await graph.ainvoke(
            {
                "run_id": config["configurable"]["thread_id"],
                "request": ResearchRequest(ticker="MSFT").model_dump(),
            },
            config,
        )
        assert (await graph.aget_state(config)).next == ("market",)
    async with AsyncSqliteSaver.from_conn_string(str(tmp_path / "db" / "resume.sqlite")) as saver:
        graph = build_research_graph(settings, Client(), saver)
        result = await graph.ainvoke(None, config)
    assert result["report"]["market"]
    assert calls["get_company_info"] == 1
    assert calls["get_fundamentals"] == 1
