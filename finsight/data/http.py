import json
import logging
import time

import httpx

from finsight.data.cache import JsonCache, cache_key

log = logging.getLogger(__name__)


class DataUnavailable(RuntimeError):
    """An upstream dataset is unavailable or invalid."""


def request_key(url: str, params: dict | None = None, text: bool = False) -> str:
    """Cache key under which the response to this request is stored."""
    return cache_key(url + json.dumps(params or {}, sort_keys=True) + str(text))


class CachedHttp:
    def __init__(
        self,
        cache: JsonCache,
        headers: dict | None = None,
        client: httpx.Client | None = None,
        interval: float = 0,
    ):
        self.cache = cache
        self.client = client or httpx.Client(headers=headers, timeout=30, follow_redirects=True)
        self.interval = interval
        self.last_request = 0.0

    def get(self, url: str, *, params: dict | None = None, text: bool = False, ttl=86400):
        key = request_key(url, params, text)

        def fetch():
            response = self._request(url, params)
            try:
                return response.text if text else response.json()
            except ValueError as exc:
                raise DataUnavailable("Provider returned unreadable data.") from exc

        return self.cache.remember(key, fetch, ttl)

    def download(self, url: str) -> bytes:
        """A file that is not text, such as a PDF. Not cached: cache what is read from it."""
        return self._request(url).content

    def _request(self, url: str, params: dict | None = None) -> httpx.Response:
        for attempt in range(3):
            time.sleep(max(0, self.interval - (time.monotonic() - self.last_request)))
            self.last_request = time.monotonic()
            try:
                response = self.client.get(url, params=params)
                if response.status_code == 429 or response.status_code >= 500:
                    log.warning(
                        "upstream_retry attempt=%s status=%s", attempt + 1, response.status_code
                    )
                    if attempt < 2:
                        retry = response.headers.get("Retry-After", "")
                        time.sleep(min(float(retry), 10) if retry.isdigit() else 2**attempt)
                        continue
                response.raise_for_status()
                return response
            except httpx.HTTPError as exc:
                if attempt == 2 or (
                    isinstance(exc, httpx.HTTPStatusError)
                    and exc.response.status_code < 500
                    and exc.response.status_code != 429
                ):
                    # Do not echo query strings that could contain provider keys.
                    raise DataUnavailable(
                        "Provider request failed. Check configuration or retry later."
                    ) from exc
                time.sleep(2**attempt)
        raise DataUnavailable("Provider unavailable after retries.")
