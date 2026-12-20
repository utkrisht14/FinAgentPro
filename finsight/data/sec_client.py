import re

from bs4 import BeautifulSoup

from finsight.data.http import CachedHttp, DataUnavailable
from finsight.models.schemas import Company, Filing

DIRECTORY_URL = "https://www.sec.gov/files/company_tickers.json"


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
        soup = BeautifulSoup(html, "html.parser")
        for node in soup(["script", "style", "ix:header"]):
            node.decompose()
        text = soup.get_text("\n", strip=True)
        sections = extract_sections(text, form)
        warnings = (
            []
            if sections
            else ["Section boundaries were not confidently identified; use the offloaded filing."]
        )
        return Filing(ticker=company.ticker, **row, sections=sections, warnings=warnings), text


def extract_sections(text: str, form: str) -> dict[str, str]:
    # Longest bounded occurrence avoids most table-of-contents matches. Never claim full coverage.
    patterns = (
        {
            "Business": (r"1\.?\s+Business", r"1A\.?\s+Risk"),
            "Risk Factors": (r"1A\.?\s+Risk Factors", r"1B\.?|1C\.?|2\.?\s+Properties"),
            "MD&A": (r"7\.?\s+Management", r"7A\.?|8\.?\s+Financial"),
            "Market Risk": (r"7A\.?", r"8\.?\s+Financial"),
            "Legal Proceedings": (r"3\.?\s+Legal", r"4\.?"),
        }
        if form == "10-K"
        else {
            "MD&A": (r"2\.?\s+Management", r"3\.?\s+Quantitative"),
            "Risk Factors": (r"1A\.?\s+Risk Factors", r"2\.?\s+Unregistered"),
        }
    )
    result = {}
    normalized = re.sub(r"[\s\u00a0]+", " ", text)
    for name, (start, stop) in patterns.items():
        matches = re.findall(
            r"\bItem\s+" + start + r"(.*?)(?=\bItem\s+(?:" + stop + r"))",
            normalized,
            flags=re.I | re.S,
        )
        if matches:
            section = max(matches, key=len).strip()
            if len(section) > 300:
                result[name] = section
    return result
