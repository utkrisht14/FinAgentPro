"""The real MCP server process in live mode, with saved data in place of the network."""

import asyncio
from datetime import date

import pytest
from mcp.shared.exceptions import McpError
from mcp.types import ErrorData

from finsight.config import Settings
from finsight.data import demo
from finsight.data.cache import JsonCache
from finsight.mcp import client
from finsight.mcp.client import FinanceMCP, connect_finance


async def test_live_market_data_does_not_hang_the_server(tmp_path):
    # Loading yfinance while the server was already reading stdin froze it on Windows.
    settings = Settings(FINSIGHT_DATA_DIR=tmp_path, FINSIGHT_MODE="live", _env_file=None).prepare()
    cache = JsonCache(tmp_path / "cache" / "responses.sqlite")
    prices = demo.prices("MSFT", 3).model_dump(mode="json")
    cache.put(f"yahoo:MSFT:3:{date.today()}:adjusted", prices)
    cache.put("quote:MSFT", {"ticker": "MSFT", "currency": "USD", "source": prices["source"]})
    settings.sec_user_agent = ""  # Without a contact address the SEC is never called.

    async def market():
        async with connect_finance(settings) as finance:
            return await finance.call("get_market_analysis", ticker="MSFT", years=3)

    result = await asyncio.wait_for(market(), 60)
    assert result["analysis"]["return_metrics"]["one_year_return"] is not None


class Session:
    """Records the call instead of running a server."""

    async def call_tool(self, name, arguments, read_timeout_seconds=None):
        self.seen = (name, arguments, read_timeout_seconds)
        raise McpError(ErrorData(code=408, message="Timed out"))


async def test_a_stuck_tool_is_reported_instead_of_waiting_forever():
    session = Session()
    with pytest.raises(client.DataUnavailable, match="get_macro_series.*Timed out"):
        # `name` is also an argument of this tool.
        await FinanceMCP(session).call("get_macro_series", name="cpi")
    assert session.seen == ("get_macro_series", {"name": "cpi"}, client.CALL_TIMEOUT)
