import json

from finsight.config import Settings
from finsight.mcp.client import connect_finance


async def test_real_mcp_stdio_boundary(tmp_path):
    settings = Settings(FINSIGHT_DATA_DIR=tmp_path, FINSIGHT_MODE="demo", _env_file=None).prepare()
    async with connect_finance(settings) as client:
        company = await client.call("get_company_info", ticker="MSFT")
        assert company["cik"] == "0000789019"
        result = await client.call("get_fundamentals", ticker="MSFT", years=3)
        assert len(result["analysis"]["periods"]) == 3
        artifact = tmp_path / "artifacts" / result["artifact"]
        assert json.loads(artifact.read_text())["demo"] is True
        tools = await client.agent_tools("demo", "MSFT")
        assert "get_filing_evidence" in {tool.name for tool in tools}
