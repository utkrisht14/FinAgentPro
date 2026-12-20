"""Company names and tickers from the SEC list, for the search boxes."""

import logging

from finsight.data.cache import JsonCache
from finsight.data.demo import COMPANIES
from finsight.data.http import DataUnavailable, request_key
from finsight.data.sec_client import DIRECTORY_URL
from finsight.data.service import FinanceService

log = logging.getLogger(__name__)
SEPARATOR = " · "
# Everyday names that the official company name does not contain.
COMMON_NAMES = {
    "GOOGL": "Google",
    "GOOG": "Google",
    "META": "Facebook",
    "KO": "Coca-Cola",
    "PG": "P&G",
    "JNJ": "J&J",
    "MCD": "McDonald's",
    "AXP": "Amex",
}


def label(ticker: str, name: str) -> str:
    common = COMMON_NAMES.get(ticker)
    extra = f" ({common})" if common and common not in name else ""
    return f"{ticker}{SEPARATOR}{name}{extra}"


def company_labels(settings) -> tuple[list[str], bool]:
    """Search labels in SEC order (largest companies first) and whether all are included.

    Demo mode offers only the companies it has sample data for. In live mode the saved
    list, even an old one, is the fallback when the SEC cannot be reached.
    """
    rows = None
    if settings.mode == "live":
        try:
            rows = FinanceService(settings).sec.directory()
        except DataUnavailable as exc:
            log.warning("company list unavailable: %s", exc)
            cache = JsonCache(settings.data_dir / "cache" / "responses.sqlite")
            rows = cache.get(request_key(DIRECTORY_URL), allow_expired=True)
    if not rows:
        return [label(ticker, name) for ticker, (name, _) in COMPANIES.items()], False
    names = {row["ticker"].upper(): row["title"] for row in rows.values()}
    return [label(*item) for item in names.items()], True


def ticker_from(choice: str | None) -> str:
    """The ticker in a chosen label, or the text itself when it was typed by hand."""
    return (choice or "").split(SEPARATOR)[0].strip().upper()


def label_for(ticker: str, labels: list[str]) -> str:
    """The label for a ticker, or the bare ticker when the list does not have it."""
    return next((text for text in labels if ticker_from(text) == ticker), ticker)
