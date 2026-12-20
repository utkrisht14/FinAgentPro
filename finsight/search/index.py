"""Where filing passages are stored and searched. Only public filing text belongs here."""

import math
import re
import time
from collections import Counter
from functools import lru_cache
from typing import Protocol

from finsight.config import Settings
from finsight.data.http import DataUnavailable
from finsight.models.schemas import Passage

# Change the number when passages are cut differently, so old and new ones never mix.
INDEX_NAME = "finsight-filings-v1"
DENSE_MODEL = "llama-text-embed-v2"  # Finds similar meaning.
SPARSE_MODEL = "pinecone-sparse-english-v0"  # Finds matching keywords.
DIMENSION = 1024
BATCH = 48
# Keyword matches only add passages. Mixing both scores into one ranking pushed good matches
# out: see evals/filing_search.py.
BY_MEANING, BY_KEYWORDS = 6, 2


class FilingIndex(Protocol):
    """Every call names one company, so its passages can never mix with another's."""

    def has(self, ticker: str, accession: str) -> bool:
        """Whether a filing was stored completely."""

    def store(self, passages: list[Passage]) -> None:
        """Store all passages of one filing."""

    def search(
        self,
        ticker: str,
        query: str,
        *,
        fiscal_year: int | None = None,
        form: str | None = None,
        accessions: list[str] | None = None,
        limit: int = BY_MEANING + BY_KEYWORDS,
    ) -> list[Passage]:
        """The best matching passages of one company, best first; only these filings if given."""


class KeywordIndex:
    """Offline keyword search in memory, for tests and for use without a Pinecone key."""

    def __init__(self):
        self.filings: dict[str, dict[str, list[Passage]]] = {}

    def has(self, ticker, accession):
        return accession in self.filings.get(ticker, {})

    def store(self, passages):
        first = passages[0]
        self.filings.setdefault(first.ticker, {})[first.accession] = list(passages)

    def search(
        self,
        ticker,
        query,
        *,
        fiscal_year=None,
        form=None,
        accessions=None,
        limit=BY_MEANING + BY_KEYWORDS,
    ):
        passages = [
            passage
            for accession, filing in self.filings.get(ticker, {}).items()
            for passage in filing
            if fiscal_year in (None, passage.fiscal_year)
            and form in (None, passage.form)
            and (accessions is None or accession in accessions)
        ]
        # Standard BM25: rare words count more, and long passages get no advantage.
        counts = [Counter(_words(f"{p.section} {p.text}")) for p in passages]
        average = sum(map(Counter.total, counts)) / len(counts) if counts else 1
        scores = [0.0] * len(passages)
        for word in set(_words(query)):
            matches = sum(word in count for count in counts)
            rarity = math.log(1 + (len(counts) - matches + 0.5) / (matches + 0.5))
            for i, count in enumerate(counts):
                length = 0.25 + 0.75 * count.total() / average
                scores[i] += rarity * count[word] * 2.5 / (count[word] + 1.5 * length)
        ranked = sorted(range(len(passages)), key=lambda i: -scores[i])
        return [passages[i] for i in ranked[:limit] if scores[i] > 0]


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


class PineconeIndex:
    """Search by meaning and keywords together. Each company has its own namespace."""

    def __init__(self, client):
        self.client = client
        self._index = None

    @property
    def index(self):
        if self._index is None:
            from pinecone import ServerlessSpec

            if not self._call(self.client.has_index, INDEX_NAME):
                self._call(
                    self.client.create_index,
                    name=INDEX_NAME,
                    dimension=DIMENSION,
                    metric="dotproduct",  # Needed to keep keywords next to meaning.
                    spec=ServerlessSpec(cloud="aws", region="us-east-1"),
                )
            self._index = self._call(self.client.index, INDEX_NAME)
        return self._index

    def has(self, ticker, accession):
        marker = _marker_id(accession)
        return marker in self._call(self.index.fetch, ids=[marker], namespace=ticker).vectors

    def store(self, passages):
        first = passages[0]
        if any((p.ticker, p.accession) != (first.ticker, first.accession) for p in passages):
            raise ValueError("Store one filing at a time.")
        for start in range(0, len(passages), BATCH):
            batch = passages[start : start + BATCH]
            dense, sparse = self._embed([p.text for p in batch], "passage")
            self._upsert(
                first.ticker,
                [
                    {
                        "id": p.id,
                        "values": meaning,
                        "sparse_values": keywords,
                        "metadata": {"kind": "passage"}
                        | p.model_dump(mode="json", exclude={"id"}, exclude_none=True),
                    }
                    for p, meaning, keywords in zip(batch, dense, sparse, strict=True)
                ],
            )
        # Written last, so a filing that was interrupted halfway is loaded again.
        self._upsert(
            first.ticker,
            [
                {
                    "id": _marker_id(first.accession),
                    "values": [1.0] + [0.0] * (DIMENSION - 1),
                    "metadata": {"kind": "marker"},
                }
            ],
        )
        for _ in range(30):  # New records take a moment to become visible.
            if self.has(first.ticker, first.accession):
                return
            time.sleep(1)

    def search(
        self,
        ticker,
        query,
        *,
        fiscal_year=None,
        form=None,
        accessions=None,
        limit=BY_MEANING + BY_KEYWORDS,
    ):
        by_keywords = limit * BY_KEYWORDS // (BY_MEANING + BY_KEYWORDS)
        return self.combined(
            ticker,
            query,
            limit - by_keywords,
            by_keywords,
            fiscal_year=fiscal_year,
            form=form,
            accessions=accessions,
        )

    def combined(
        self,
        ticker,
        query,
        by_meaning,
        by_keywords,
        *,
        fiscal_year=None,
        form=None,
        accessions=None,
    ):
        """Closest passages by meaning, then the best keyword matches not already among them."""
        (dense,), (sparse,) = self._embed([query], "query")
        conditions = {"kind": "passage", "fiscal_year": fiscal_year, "form": form}
        where = {key: {"$eq": value} for key, value in conditions.items() if value}
        if accessions is not None:  # Older filings stay stored but are no longer searched.
            where["accession"] = {"$in": list(accessions)}
        options = {"namespace": ticker, "filter": where, "include_metadata": True}
        passages = []
        if by_meaning:
            passages = self._passages(vector=dense, top_k=by_meaning, **options)
        if by_keywords and sparse["indices"]:
            known = {passage.id for passage in passages}
            matches = self._passages(
                vector=[0.0] * len(dense),
                sparse_vector=sparse,
                top_k=by_meaning + by_keywords,
                **options,
            )
            passages += [p for p in matches if p.id not in known][:by_keywords]
        return passages

    def _passages(self, **request) -> list[Passage]:
        result = self._call(self.index.query, **request)
        return [
            Passage(id=match.id, **{k: v for k, v in match.metadata.items() if k != "kind"})
            for match in result.matches
        ]

    def _embed(self, texts: list[str], kind: str) -> tuple[list, list]:
        embed = self.client.inference.embed
        options = {"input_type": kind, "truncate": "END"}
        dense = self._call(embed, DENSE_MODEL, texts, options)
        sparse = self._call(embed, SPARSE_MODEL, texts, options | {"max_tokens_per_sequence": 2048})
        return (
            [item.values for item in dense.data],
            [{"indices": i.sparse_indices, "values": i.sparse_values} for i in sparse.data],
        )

    def _upsert(self, ticker, records):
        self._call(self.index.upsert, vectors=records, namespace=ticker, show_progress=False)

    @staticmethod
    def _call(action, *args, **kwargs):
        """Wait out the per-minute limit; turn other failures into a plain message."""
        from pinecone.errors import PineconeError, RateLimitError, UnauthorizedError

        for attempt in range(8):
            try:
                return action(*args, **kwargs)
            except RateLimitError as exc:
                if exc.reason == "MONTHLY_LIMIT_EXCEEDED":
                    raise DataUnavailable("Pinecone's monthly allowance is used up.") from exc
                if attempt == 7:
                    raise DataUnavailable("Pinecone is too busy. Try again later.") from exc
                time.sleep(min(exc.retry_after or 15, 60))
            except UnauthorizedError as exc:
                raise DataUnavailable("Pinecone refused the key. Check PINECONE_API_KEY.") from exc
            except PineconeError as exc:
                raise DataUnavailable(f"Pinecone failed ({type(exc).__name__}).") from exc


def _marker_id(accession: str) -> str:
    return f"stored:{accession}"


_offline = KeywordIndex()


@lru_cache(maxsize=1)
def _pinecone(api_key: str) -> PineconeIndex:
    from pinecone import Pinecone

    return PineconeIndex(Pinecone(api_key=api_key))


def make_index(settings: Settings) -> FilingIndex:
    """Pinecone in live mode with a key, otherwise offline keyword search."""
    key = settings.pinecone_api_key.strip()
    return _pinecone(key) if settings.mode == "live" and key else _offline
