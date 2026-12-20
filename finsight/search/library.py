"""Keep one company's recent 10-Ks searchable."""

import re

from finsight.data.filing_text import make_passages
from finsight.data.sec_client import SecClient
from finsight.models.schemas import Passage
from finsight.search.index import FilingIndex

YEARS = 3
QUERY_CHARS = 200


class FilingLibrary:
    """Search for a single company. The company is fixed here, so the AI cannot change it."""

    def __init__(self, sec: SecClient, index: FilingIndex, ticker: str):
        self.sec = sec
        self.index = index
        self.company = sec.company(ticker)

    def missing(self) -> list[dict]:
        """Recent 10-Ks that still need to be stored, newest first."""
        return [
            row
            for row in self.sec.reports(self.company, "10-K", YEARS)
            if not self.index.has(self.company.ticker, row["accession"])
        ]

    def add(self, row: dict) -> None:
        self.index.store(make_passages(*self.sec.read(self.company, row)))

    def search(self, query: str, fiscal_year: int | None = None) -> list[Passage]:
        # The search text leaves this computer: keep it short and without email addresses.
        query = " ".join(re.sub(r"\S+@\S+", " ", query).split())[:QUERY_CHARS]
        if not query:
            return []
        found = self.index.search(self.company.ticker, query, fiscal_year=fiscal_year)
        if any(passage.ticker != self.company.ticker for passage in found):
            raise ValueError("Search returned another company's filing.")
        return found


def describe(passage: Passage) -> str:
    year = f"for fiscal {passage.fiscal_year}" if passage.fiscal_year else f"filed {passage.filed}"
    return f"{passage.form} {year} · {passage.section}"
