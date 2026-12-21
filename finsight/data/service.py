"""Application service shared by the MCP server and deterministic research workflow."""

import json
import uuid

from finsight.config import Settings
from finsight.data import demo
from finsight.data.artifacts import artifact_folder
from finsight.data.cache import JsonCache
from finsight.data.fred_client import FredClient
from finsight.data.http import CachedHttp, DataUnavailable
from finsight.data.market_client import YahooMarketProvider
from finsight.data.normalization import normalize_facts
from finsight.data.sec_client import SecClient
from finsight.models.schemas import Company, FilingChanges
from finsight.tools.filing_changes import compare


class FinanceService:
    def __init__(self, settings: Settings):
        self.settings = settings.prepare()
        self.cache = JsonCache(settings.data_dir / "cache" / "responses.sqlite")
        self._sec = None

    @property
    def sec(self):
        if self._sec is None:
            self._sec = SecClient(
                CachedHttp(
                    self.cache,
                    headers={
                        "User-Agent": self.settings.sec_user_agent,
                        "Accept-Encoding": "gzip, deflate",
                    },
                    interval=0.2,
                ),
                self.settings.sec_user_agent,
            )
        return self._sec

    def company(self, ticker):
        ticker = Company.valid_ticker(ticker)
        return demo.company(ticker) if self.settings.mode == "demo" else self.sec.company(ticker)

    def financials(self, ticker, years=5):
        if self.settings.mode == "demo":
            return demo.financials(ticker, years)
        entity = self.company(ticker)
        return normalize_facts(entity, self.sec.facts(entity), years)

    def prices(self, ticker, years=5):
        ticker = Company.valid_ticker(ticker)
        if self.settings.mode == "demo":
            return demo.prices(ticker, years)
        return YahooMarketProvider(self.cache, self.settings.data_dir / "cache" / "yahoo").history(
            ticker, years
        )

    def filings(self, ticker) -> list[dict]:
        """Recent 10-K and 10-Q filings, without downloading their text."""
        if self.settings.mode == "demo":
            filing, _ = demo.filing(Company.valid_ticker(ticker))
            return [filing.model_dump(mode="json", include={"form", "filed", "accession", "url"})]
        return self.sec.filings(self.company(ticker))

    def filing(self, ticker, form="10-K"):
        if form not in ("10-K", "10-Q"):
            raise ValueError("Use 10-K or 10-Q.")
        filing, text = (
            demo.filing(ticker, form)
            if self.settings.mode == "demo"
            else self.sec.filing(self.company(ticker), form)
        )
        filing.artifact = self.offload(ticker, text, ".txt")
        return filing

    def filing_changes(self, ticker) -> FilingChanges:
        """What changed in Risk Factors and MD&A between the latest two 10-Ks."""
        if self.settings.mode == "demo":
            return demo.filing_changes(Company.valid_ticker(ticker))
        company = self.company(ticker)
        rows = self.sec.reports(company, "10-K", 2)
        if len(rows) < 2:
            raise DataUnavailable("Only one 10-K is available, so there is nothing to compare.")
        current, previous = (self.sec.read(company, row)[0] for row in rows)
        return compare(current, previous)

    def macro(self, name):
        if self.settings.mode == "demo":
            return {
                "series": name,
                "observations": [],
                "note": "Macro is unavailable in demo mode.",
            }
        return FredClient(CachedHttp(self.cache), self.settings.fred_api_key).series(name)

    def offload(self, ticker, data, suffix=".json") -> str:
        folder = artifact_folder(self.settings.mode, ticker)
        path = self.settings.data_dir / "artifacts" / folder / f"{uuid.uuid4().hex}{suffix}"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            data if isinstance(data, str) else json.dumps(data, indent=2), encoding="utf-8"
        )
        return f"{folder}/{path.name}"

    def read_artifact(self, artifact: str, offset: int = 0, limit: int = 12000) -> dict:
        root = (self.settings.data_dir / "artifacts").resolve()
        # The AI is given paths such as /artifacts/name.txt.
        path = (root / artifact.removeprefix("/artifacts/")).resolve()
        if not path.is_relative_to(root) or path == root:
            raise ValueError("Artifact path must stay within the research directory.")
        if not path.is_file():
            raise ValueError("Artifact not found. Use a reference supplied with the evidence.")
        text = path.read_text(encoding="utf-8")
        offset = max(0, offset)
        limit = max(1, min(limit, 16000))
        return {
            "artifact": artifact,
            "offset": offset,
            "total_characters": len(text),
            "text": text[offset : offset + limit],
            "has_more": offset + limit < len(text),
        }

    def snapshot(self, ticker):
        from datetime import UTC, datetime

        from finsight.models.schemas import MarketSnapshot, Source

        ticker = Company.valid_ticker(ticker)
        if self.settings.mode == "demo":
            return MarketSnapshot(
                ticker=ticker,
                market_cap=1_500_000_000_000,
                currency="USD",
                quote_time=datetime(2026, 2, 2, tzinfo=UTC),
                demo=True,
                source=Source(
                    id=f"demo:{ticker}:snapshot",
                    url="demo://synthetic/snapshot",
                    label="SYNTHETIC market capitalization",
                    unit="USD",
                ),
            )
        return YahooMarketProvider(self.cache, self.settings.data_dir / "cache" / "yahoo").snapshot(
            ticker
        )
