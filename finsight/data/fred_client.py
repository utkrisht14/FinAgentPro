from finsight.data.http import CachedHttp, DataUnavailable

SERIES = {"federal_funds": "FEDFUNDS", "treasury_10y": "DGS10", "cpi": "CPIAUCSL"}


class FredClient:
    def __init__(self, http: CachedHttp, api_key: str):
        self.http, self.api_key = http, api_key

    def series(self, name: str) -> dict:
        if name not in SERIES:
            raise ValueError("Supported macro series: federal_funds, treasury_10y, cpi")
        if not self.api_key:
            raise DataUnavailable("Set FRED_API_KEY to enable optional macro research.")
        series = SERIES[name]
        raw = self.http.get(
            "https://api.stlouisfed.org/fred/series/observations",
            params={
                "series_id": series,
                "api_key": self.api_key,
                "file_type": "json",
                "sort_order": "desc",
                "limit": 24,
            },
        )
        observations = [
            {"date": row["date"], "value": float(row["value"])}
            for row in raw.get("observations", [])
            if row["value"] != "."
        ]
        return {
            "series": series,
            "observations": observations,
            "unit": "index 1982-1984=100" if name == "cpi" else "percent",
            "source": f"https://fred.stlouisfed.org/series/{series}",
            "note": "CPI is an index level, not an inflation rate." if name == "cpi" else "",
        }
