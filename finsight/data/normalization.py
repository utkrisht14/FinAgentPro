"""Normalize SEC facts by actual duration/end date, not filing FY labels."""

import math
from dataclasses import dataclass
from datetime import date

from finsight.data.http import DataUnavailable
from finsight.models.schemas import AnnualPeriod, Company, FinancialDataset, Source
from finsight.tools.scorecard import is_supported

TAGS = {
    "eps_diluted": ["EarningsPerShareDiluted"],
    "diluted_shares": [
        "WeightedAverageNumberOfDilutedSharesOutstanding",
        "WeightedAverageNumberOfShareOutstandingBasicAndDiluted",
    ],
    "revenue": [
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "Revenues",
        "SalesRevenueNet",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
        "RevenuesNetOfInterestExpense",
    ],
    "cost_of_revenue": ["CostOfRevenue", "CostOfGoodsAndServicesSold"],
    "gross_profit": ["GrossProfit"],
    "operating_income": ["OperatingIncomeLoss"],
    "interest_expense": [
        "InterestExpense",
        "InterestExpenseNonoperating",
        "InterestExpenseDebt",
        "InterestAndDebtExpense",
    ],
    "net_income": ["NetIncomeLoss", "ProfitLoss"],
    "cash": ["CashAndCashEquivalentsAtCarryingValue"],
    "current_assets": ["AssetsCurrent"],
    "assets": ["Assets"],
    "current_liabilities": ["LiabilitiesCurrent"],
    "liabilities": ["Liabilities"],
    "equity": ["StockholdersEquity"],
    "short_term_debt": ["LongTermDebtCurrent"],
    "long_term_debt": ["LongTermDebtNoncurrent"],
    "operating_cash_flow": ["NetCashProvidedByUsedInOperatingActivities"],
    "capex": ["PaymentsToAcquirePropertyPlantAndEquipment"],
    "investing_cash_flow": ["NetCashProvidedByUsedInInvestingActivities"],
    "financing_cash_flow": ["NetCashProvidedByUsedInFinancingActivities"],
    "dividends": ["PaymentsOfDividends", "PaymentsOfDividendsCommonStock"],
    "share_repurchases": ["PaymentsForRepurchaseOfCommonStock"],
    "pretax_income": [
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
    ],
    "income_tax": ["IncomeTaxExpenseBenefit"],
    "stock_compensation": ["ShareBasedCompensation", "AllocatedShareBasedCompensationExpense"],
    "acquisitions": [
        "PaymentsToAcquireBusinessesNetOfCashAcquired",
        "PaymentsToAcquireBusinessesGross",
        "PaymentsToAcquireBusinessesAndInterestInAffiliates",
    ],
}
# Many companies file acquisitions under their own tags, so a gap is common and reported once.
OFTEN_MISSING = {"acquisitions"}
INSTANT = {
    "cash",
    "current_assets",
    "assets",
    "current_liabilities",
    "liabilities",
    "equity",
    "short_term_debt",
    "long_term_debt",
}
# Used only for a period where none of the usual tags has a value.
FALLBACK_TAGS = {
    "short_term_debt": ["LongTermDebtAndCapitalLeaseObligationsCurrent"],
    "long_term_debt": ["LongTermDebtAndCapitalLeaseObligations"],
    "operating_cash_flow": ["NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"],
    "capex": ["PaymentsToAcquireProductiveAssets"],
}
PRETAX_TAG = (
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest"
)
UNITS = {"eps_diluted": "USD/shares", "diluted_shares": "shares"}
# Common split ratios; their inverses cover reverse splits.
SPLIT_RATIOS = (1.25, 1.5, 2.5, *range(2, 51))


@dataclass(frozen=True)
class _FactCandidate:
    """Internal parsed fact, retaining its original item for source metadata.

    Attributes:
        item: Original SEC fact containing filing and accession metadata.
        end: Observation or reporting-period end date.
        start: Duration start date, or None for an instant fact.
        rank: Tag preference index; a lower index wins same-filing-date ties.
        tag: Original US-GAAP tag name.
        value: Finite numeric fact value.
    """

    item: dict
    end: date
    start: date | None
    rank: int
    tag: str
    value: float


def _unit_for_field(field: str) -> str:
    """Return the SEC unit key for a normalized metric name.

    Args:
        field: Metric key from TAGS.

    Returns:
        USD/shares for diluted EPS, shares for share counts, otherwise USD.
    """
    return UNITS.get(field, "USD")


def _parse_candidate(field: str, tag: str, rank: int, item: dict) -> _FactCandidate | None:
    """Parse a fact and exclude invalid or unsupported observations.

    Args:
        field: Normalized metric name; INSTANT identifies balance-sheet fields.
        tag: Original US-GAAP tag name.
        rank: Preference index of the tag within TAGS[field].
        item: Raw SEC fact from the appropriate unit bucket.

    Returns:
        A finite fact from a 10-K or 10-K/A, or None for malformed or rejected
        input. Duration facts must span 330–380 days; instant facts need no start.
    """
    try:
        end = date.fromisoformat(item["end"])
        start = date.fromisoformat(item["start"]) if "start" in item else None
        value = float(item["val"])
        if not math.isfinite(value) or item.get("form") not in ("10-K", "10-K/A"):
            return None
        # Filing FY labels can describe a later year than a comparative fact.
        # Use actual dates to distinguish annual facts from quarterly facts.
        if field not in INSTANT and (start is None or not 330 <= (end - start).days <= 380):
            return None
        return _FactCandidate(item, end, start, rank, tag, value)
    except (ValueError, KeyError, TypeError):
        return None


def _collect_candidates(facts: dict) -> dict[str, list[_FactCandidate]]:
    """Gather supported facts in metric and tag-priority order.

    Args:
        facts: US-GAAP namespace from the SEC company-facts payload.

    Returns:
        Each supported metric mapped to its valid candidates, including empty
        lists for missing metrics. Other currencies and unit buckets are ignored.
    """
    candidates = {}
    for field, tags in TAGS.items():
        rows = []
        for rank, tag in enumerate(tags + FALLBACK_TAGS.get(field, [])):
            items = facts.get(tag, {}).get("units", {}).get(_unit_for_field(field), [])
            for item in items:
                candidate = _parse_candidate(field, tag, rank, item)
                if candidate is not None:
                    rows.append(candidate)
        candidates[field] = rows
    return candidates


def _select_annual_anchors(
    candidates: dict[str, list[_FactCandidate]], years: int
) -> tuple[str, list[tuple[date, date]]]:
    """Choose the metric and annual date ranges that define the dataset.

    Args:
        candidates: Supported metric candidates from _collect_candidates.
        years: Requested number of most recent annual end dates.

    Returns:
        The anchor metric name and chronological (start, end) pairs. Revenue
        takes priority, followed by net income and operating cash flow. For a
        shared end date, the earliest start selects the longest valid duration.

    Raises:
        DataUnavailable: If no supported annual USD duration facts exist.
    """
    anchor_field = next(
        (field for field in ("revenue", "net_income", "operating_cash_flow") if candidates[field]),
        "revenue",
    )
    # Only duration fields can anchor a year; instant balance-sheet facts cannot.
    anchors = {(row.end, row.start) for row in candidates[anchor_field] if row.start is not None}
    ends = sorted({end for end, _ in anchors})[-years:]
    if not ends:
        raise DataUnavailable(
            "No supported annual USD duration facts. Industry-specific tags may be needed."
        )
    return anchor_field, [(min(start for e, start in anchors if e == end), end) for end in ends]


def _select_period_candidate(
    field: str, rows: list[_FactCandidate], start: date, end: date
) -> _FactCandidate | None:
    """Select the preferred fact matching one annual period.

    Args:
        field: Normalized metric name.
        rows: Valid candidates for this metric, in tag-priority/input order.
        start: Selected annual start date.
        end: Selected annual end date.

    Returns:
        The latest-filed eligible candidate, using tag priority to break ties,
        or None if missing. Duration facts must match both dates; instant facts
        match only the end date. Exact ties retain the first eligible candidate.
    """
    eligible = [row for row in rows if row.end == end and (field in INSTANT or row.start == start)]
    eligible = [row for row in eligible if row.rank < len(TAGS[field])] or eligible
    # Later filings can restate prior-year comparatives, even under another tag.
    return max(eligible, key=lambda row: (row.item.get("filed", ""), -row.rank), default=None)


def _split_ratio(value: float) -> float | None:
    """Match a restatement to the closest common split within 3%, or return None."""
    options = [split for ratio in SPLIT_RATIOS for split in (ratio, 1 / ratio)]
    closest = min(options, key=lambda split: abs(value / split - 1))
    return closest if abs(value / closest - 1) <= 0.03 else None


def _detect_splits(rows: list[_FactCandidate]) -> list[tuple[str, float]]:
    """Infer stock splits from share counts restated by later filings.

    Args:
        rows: Diluted share-count candidates across all filings.

    Returns:
        Pairs of the first filing date reflecting a split and its ratio. Filings
        restate only a few prior years, so older facts still need this ratio.
    """
    by_period = {}
    for row in rows:
        if row.value > 0 and row.item.get("filed"):
            by_period.setdefault((row.tag, row.start, row.end), []).append(row)
    found = []
    for group in by_period.values():
        group.sort(key=lambda row: row.item["filed"])
        for old, new in zip(group, group[1:], strict=False):
            ratio = _split_ratio(new.value / old.value)
            if ratio is not None and old.item["filed"] < new.item["filed"]:
                found.append((new.item["filed"], old.item["filed"], ratio))
    splits = []
    for filed, previous, ratio in sorted(found):
        # Several periods reveal the same split; their filing intervals overlap.
        if splits and previous < splits[-1][0] and ratio == splits[-1][1]:
            continue
        splits.append((filed, ratio))
    return splits


def _split_factor(candidate: _FactCandidate, splits: list[tuple[str, float]]) -> float:
    """Combine the splits first reflected after this fact was filed."""
    factor = 1.0
    for filed, ratio in splits:
        if candidate.item.get("filed", "") < filed:
            factor *= ratio
    return factor


def _build_source(
    company: Company, field: str, candidate: _FactCandidate, start: date, end: date
) -> Source:
    """Build provenance for the chosen metric observation.

    Args:
        company: Company identity, including ticker and SEC CIK.
        field: Normalized metric name used in the source ID and label.
        candidate: Selected fact carrying its tag and filing metadata.
        start: Annual period start used in the source's reporting-period label.
        end: Annual period end used in the source ID and reporting-period label.

    Returns:
        A source with its accession-based SEC URL, filing metadata, tag, and unit.
    """
    item = candidate.item
    accn = item.get("accn", "")
    url = (
        f"https://www.sec.gov/Archives/edgar/data/{int(company.cik)}/"
        f"{accn.replace('-', '')}/{accn}-index.html"
    )
    return Source(
        id=f"sec:{company.ticker}:{end}:{field}",
        url=url,
        label=f"{field} · year ended {end}",
        filing_date=item.get("filed"),
        form=item.get("form"),
        period=f"{start}/{end}",
        tag=candidate.tag,
        unit=_unit_for_field(field),
        accession=accn,
    )


def _build_period(
    company: Company,
    candidates: dict[str, list[_FactCandidate]],
    start: date,
    end: date,
    splits: list[tuple[str, float]],
) -> AnnualPeriod:
    """Assemble normalized values and sources for a single annual period.

    Args:
        company: Company whose financials are being normalized.
        candidates: Supported metric candidates from _collect_candidates.
        start: Selected annual period start.
        end: Selected annual period end.
        splits: Inferred stock splits used to restate older per-share figures.

    Returns:
        A validated period containing every supported metric. Missing values
        remain None and have no source entry; nothing is estimated here.
    """
    values, sources = {}, {}
    for field, rows in candidates.items():
        candidate = _select_period_candidate(field, rows, start, end)
        values[field] = candidate.value if candidate is not None else None
        if candidate is not None:
            sources[field] = _build_source(company, field, candidate, start, end)
            factor = _split_factor(candidate, splits) if field in UNITS else 1
            if factor != 1:
                values[field] *= factor if field == "diluted_shares" else 1 / factor
                sources[field].label += f" · split-adjusted ×{factor:g} from the filed figure"
    return AnnualPeriod(start=start, end=end, values=values, sources=sources)


def _estimate_operating_income(company: Company, facts: dict, periods: list[AnnualPeriod]) -> bool:
    """Fill operating income with pre-tax income + interest expense, marked as estimated.

    Skipped when any selected period reports the real figure, because mixing the two
    would distort trends, and for banks and similar companies, where interest is an
    ordinary operating cost. Returns whether anything was estimated.
    """
    field = "operating_income"
    if not is_supported(company) or any(p.values[field] is not None for p in periods):
        return False
    items = facts.get(PRETAX_TAG, {}).get("units", {}).get("USD", [])
    rows = [row for item in items if (row := _parse_candidate(field, PRETAX_TAG, 0, item))]
    for period in periods:
        pretax = _select_period_candidate(field, rows, period.start, period.end)
        interest = period.values["interest_expense"]
        if pretax is None or interest is None:
            continue
        period.values[field] = pretax.value + interest
        period.estimated.append(field)
        source = _build_source(company, field, pretax, period.start, period.end)
        other = period.sources["interest_expense"]
        source.label += " · estimated as pre-tax income + interest expense"
        source.tag = f"{PRETAX_TAG} + {other.tag}"
        # The estimate is only known once both figures have been filed.
        source.filing_date = max(
            filter(None, (source.filing_date, other.filing_date)), default=None
        )
        period.sources[field] = source
    return any(p.estimated for p in periods)


def _collect_warnings(
    company: Company, anchor_field: str, periods: list[AnnualPeriod], years: int
) -> list[str]:
    """Describe coverage and interpretation limitations in a stable order.

    Args:
        company: Company metadata used to identify bank-specific limitations.
        anchor_field: Metric selected to establish the annual reporting periods.
        periods: Normalized annual periods in chronological order.
        years: Number of annual periods originally requested.

    Returns:
        Warnings for missing revenue, bank accounting, missing metric values,
        annual gaps, debt coverage, and insufficient history, as applicable.
        The debt-coverage warning is always included.
    """
    warnings = []
    if anchor_field != "revenue":
        warnings.append(
            "Revenue is unavailable; other annual fields are retained without estimating revenue."
        )
    if company.industry and "bank" in company.industry.lower():
        warnings.append(
            "Bank accounting requires industry-specific interpretation; conventional FCF and industrial-company margins may not be meaningful."
        )
    for period in periods:
        missing = [
            field
            for field, value in period.values.items()
            if value is None and field not in OFTEN_MISSING
        ]
        if missing:
            warnings.append(f"{period.end}: unavailable fields: {', '.join(missing)}")
    if any(
        not 330 <= (b.end - a.end).days <= 380 for a, b in zip(periods, periods[1:], strict=False)
    ):
        warnings.append(
            "Annual series contains gaps; year-over-year growth and average-balance returns are skipped across gaps."
        )
    warnings.append(
        "Debt uses current and noncurrent long-term borrowings; commercial paper and leases may be excluded."
    )
    gaps = [str(p.end) for p in periods if p.values.get("acquisitions") is None]
    if gaps:
        warnings.append(
            "Acquisition spending is not reported under the standard SEC tags for "
            + ("any year" if len(gaps) == len(periods) else ", ".join(gaps))
            + "; the company may file it under its own tag, so it is shown as not reported."
        )
    if len(periods) < years:
        warnings.append(
            f"Only {len(periods)} comparable annual periods available; requested {years}."
        )
    return warnings


def normalize_facts(company: Company, payload: dict, years: int = 5) -> FinancialDataset:
    """Convert raw SEC company facts into comparable annual financial records.

    Args:
        company: Resolved company identity and industry metadata.
        payload: SEC company-facts response containing the facts/us-gaap namespace.
        years: Number of latest annual periods requested; defaults to 5. Callers
            should supply a positive count (research requests restrict it to 3–10).

    Returns:
        Chronological annual periods with normalized values, source provenance,
        and coverage warnings. Missing metrics stay None, except operating income,
        which may be estimated and is then marked; only supported USD facts and
        USD/shares diluted EPS are used.

    Raises:
        DataUnavailable: If no supported annual duration facts can anchor a period.
        ValueError: If selected company/source data cannot form validated records.
    """
    facts = payload.get("facts", {}).get("us-gaap", {})
    candidates = _collect_candidates(facts)
    anchor_field, anchors = _select_annual_anchors(candidates, years)
    splits = _detect_splits(candidates["diluted_shares"])
    periods = [_build_period(company, candidates, start, end, splits) for start, end in anchors]
    estimated = _estimate_operating_income(company, facts, periods)
    warnings = _collect_warnings(company, anchor_field, periods, years)
    if estimated:
        warnings.append(
            "Operating income is not reported, so it is estimated as pre-tax income + interest "
            "expense. This can include non-operating items such as investment gains. Operating "
            "margin and interest cover use the estimate."
        )
    related = sorted(
        {
            f"{field} ({source.tag})"
            for period in periods
            for field, source in period.sources.items()
            if source.tag in FALLBACK_TAGS.get(field, [])
        }
    )
    if related:
        warnings.append(
            "Some years use a closely related SEC tag because the usual one is missing: "
            + ", ".join(related)
        )
    if any("split-adjusted" in s.label for p in periods for s in p.sources.values()):
        warnings.append(
            "Older share counts and EPS were adjusted for stock splits inferred from later SEC restatements."
        )
    return FinancialDataset(company=company, periods=periods, warnings=warnings)
