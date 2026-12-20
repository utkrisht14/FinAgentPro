"""Keep one company's recent 10-Ks and annual-report letters searchable."""

import re
from typing import Literal

from finsight.data.annual_report import letter_passages
from finsight.data.filing_text import make_passages
from finsight.data.http import DataUnavailable
from finsight.data.sec_client import SecClient
from finsight.models.schemas import Passage
from finsight.search.index import FilingIndex

YEARS = 3
LETTERS = 2  # Annual reports to shareholders (ARS), for the management letter.
QUERY_CHARS = 200
FORMS = {"10-K": "10-K", "annual report": "ARS"}
Document = Literal["10-K", "annual report"]


class FilingLibrary:
    """Search for a single company. The company is fixed here, so the AI cannot change it."""

    def __init__(self, sec: SecClient, index: FilingIndex, ticker: str):
        self.sec = sec
        self.index = index
        self.company = sec.company(ticker)
        self.recent: list[dict] = []
        self.reports: list[dict] = []
        self.notes: dict[str, str] = {}  # Annual reports with nothing to search, and why.

    def missing(self) -> list[dict]:
        """Recent 10-Ks and annual reports that still need to be stored, 10-Ks first."""
        self.recent = self.sec.reports(self.company, "10-K", YEARS)
        try:
            self.reports = self.sec.reports(self.company, "ARS", LETTERS)
        except DataUnavailable:
            self.reports = []  # Some companies, such as Apple, send no separate report.
        return [
            row
            for row in self.recent + self.reports
            if not self.index.has(self.company.ticker, row["accession"])
        ]

    def coverage(self) -> str:
        """What the search covers, so "latest" can be read correctly."""
        periods = [f"fiscal year ending {row['period'] or 'unknown'}" for row in self.recent]
        text = "Searchable 10-Ks, newest first: " + "; ".join(periods) + "."
        if not self.reports:
            return text + " The company sends no separate annual report to shareholders."
        reports = [
            f"filed {row['filed']}"
            + (f" ({self.notes[row['accession']]})" if row["accession"] in self.notes else "")
            for row in self.reports
        ]
        return f"{text} Annual reports with the management letter: {'; '.join(reports)}."

    def add(self, row: dict) -> None:
        if row["form"] != "ARS":
            self.index.store(make_passages(*self.sec.read(self.company, row)))
            return
        tenk = next((r for r in self.recent if r["filed"] <= row["filed"]), None)
        result = self.sec.letter(self.company, row, tenk)
        if "problem" in result:
            self.notes[row["accession"]] = "could not be read"
            raise DataUnavailable(f"the PDF could not be read because {result['problem']}")
        if not result["parts"]:
            self.notes[row["accession"]] = "only repeats the 10-K, nothing to search"
            return
        passages = letter_passages(row, self.company.ticker, result["fiscal_year"], result["parts"])
        self.index.store(passages)

    def search(
        self, query: str, fiscal_year: int | None = None, document: Document | None = None
    ) -> list[Passage]:
        # The search text leaves this computer: keep it short and without email addresses.
        query = " ".join(re.sub(r"\S+@\S+", " ", query).split())[:QUERY_CHARS]
        if not query:
            return []
        found = self.index.search(
            self.company.ticker,
            query,
            fiscal_year=fiscal_year,
            form=FORMS[document] if document else None,
        )
        if any(passage.ticker != self.company.ticker for passage in found):
            raise ValueError("Search returned another company's filing.")
        return found


def describe(passage: Passage) -> str:
    name = "Annual report" if passage.form == "ARS" else passage.form
    year = f"for fiscal {passage.fiscal_year}" if passage.fiscal_year else f"filed {passage.filed}"
    return f"{name} {year} · {passage.section}"
