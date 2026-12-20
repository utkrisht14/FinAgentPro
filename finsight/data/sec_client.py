import re

from finsight.data.filing_text import (
    KEY_SECTIONS,
    html_to_text,
    section_warnings,
    split_sections,
)
from finsight.data.http import CachedHttp, DataUnavailable
from finsight.models.schemas import Company, Filing

DIRECTORY_URL = "https://www.sec.gov/files/company_tickers.json"
# The company's own fiscal year, which can differ from the year it ends in.
FISCAL_YEAR = re.compile(r'name="dei:DocumentFiscalYearFocus"[^>]*>(?:\s*<[^>]+>)*\s*(\d{4})')


class SecClient:
    def __init__(self, http: CachedHttp, user_agent: str):
        if "@" not in user_agent:
            raise DataUnavailable(
                "Set SEC_USER_AGENT to your application name and contact email in .env."
            )
        self.http = http

    def directory(self) -> dict:
        """Every company name and ticker the SEC lists."""
        return self.http.get(DIRECTORY_URL)

    def company(self, ticker: str) -> Company:
        ticker = Company.valid_ticker(ticker)
        mapping = self.directory()
        row = next((v for v in mapping.values() if v["ticker"].upper() == ticker), None)
        if row is None:
            raise DataUnavailable(f"Ticker {ticker} was not found in the SEC company directory.")
        cik = str(row["cik_str"]).zfill(10)
        metadata = self.http.get(f"https://data.sec.gov/submissions/CIK{cik}.json", ttl=3600)
        return Company(
            ticker=ticker,
            name=metadata.get("name", row["title"]),
            cik=cik,
            industry=metadata.get("sicDescription"),
            fiscal_year_end=metadata.get("fiscalYearEnd"),
        )

    def facts(self, company: Company) -> dict:
        return self.http.get(
            f"https://data.sec.gov/api/xbrl/companyfacts/CIK{company.cik}.json", ttl=3600
        )

    def filings(self, company: Company) -> list[dict]:
        payload = self.http.get(f"https://data.sec.gov/submissions/CIK{company.cik}.json", ttl=3600)
        recent = payload.get("filings", {}).get("recent", {})
        rows = []
        for i, form in enumerate(recent.get("form", [])):
            if form in ("10-K", "10-Q"):
                accession = recent["accessionNumber"][i]
                document = recent["primaryDocument"][i]
                rows.append(
                    {
                        "form": form,
                        "filed": recent["filingDate"][i],
                        "accession": accession,
                        "url": f"https://www.sec.gov/Archives/edgar/data/{int(company.cik)}/"
                        f"{accession.replace('-', '')}/{document}",
                    }
                )
        return rows

    def filing(self, company: Company, form: str = "10-K") -> tuple[Filing, str]:
        candidates = [r for r in self.filings(company) if r["form"] == form]
        if not candidates:
            raise DataUnavailable(f"No recent {form} filing found for {company.ticker}.")
        row = max(candidates, key=lambda r: r["filed"])
        html = self.http.get(row["url"], text=True, ttl=30 * 86400)
        text = html_to_text(html)
        found = split_sections(text, form)
        sections = {name: found[name] for name in KEY_SECTIONS[form] if name in found}
        warnings = section_warnings(sections, form)
        year = FISCAL_YEAR.search(html)
        filing = Filing(
            ticker=company.ticker,
            **row,
            fiscal_year=int(year[1]) if year else None,
            sections=sections,
            warnings=warnings,
        )
        return filing, text
