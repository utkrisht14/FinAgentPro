import httpx
import pytest
import respx

from finsight.data.cache import JsonCache
from finsight.data.http import CachedHttp, DataUnavailable


@respx.mock
def test_http_cache_and_unavailable(tmp_path):
    route = respx.get("https://example.com/data").mock(
        return_value=httpx.Response(200, json={"value": 4})
    )
    client = CachedHttp(JsonCache(tmp_path / "cache.sqlite"))
    assert client.get("https://example.com/data") == {"value": 4}
    assert client.get("https://example.com/data") == {"value": 4}
    assert route.call_count == 1
    respx.get("https://example.com/bad").mock(return_value=httpx.Response(404))
    with pytest.raises(DataUnavailable):
        client.get("https://example.com/bad")


def test_corrupted_cache_is_miss(tmp_path):
    import sqlite3

    cache = JsonCache(tmp_path / "cache.sqlite")
    with sqlite3.connect(cache.path) as db:
        db.execute("INSERT INTO cache VALUES (?,?,?)", ("test", 99999999999, "not-json"))
    assert cache.get("test") is None


def test_market_provider_adapter_caches_validated_prices(tmp_path, monkeypatch):
    import pandas as pd
    import yfinance as yf

    from finsight.data.market_client import YahooMarketProvider

    calls = []

    class Ticker:
        def history(self, **kwargs):
            calls.append(kwargs)
            return pd.DataFrame(
                {"Close": [100.0, 101.0, 99.0], "Volume": [10.0, 11.0, 12.0]},
                index=pd.to_datetime(["2025-01-01", "2025-01-02", "2025-01-03"]),
            )

    monkeypatch.setattr(yf, "Ticker", lambda _: Ticker())
    provider = YahooMarketProvider(JsonCache(tmp_path / "prices.sqlite"))
    result = provider.history("MSFT")
    assert result.adjusted
    assert result.prices[0].close == 100
    assert provider.history("MSFT") == result
    assert len(calls) == 1
    assert calls[0]["auto_adjust"] is True
