"""Public bill-search query validation, ranking, and safe highlights."""

from __future__ import annotations

import re
from dataclasses import dataclass

from django.contrib.postgres.search import SearchHeadline, SearchQuery, SearchRank
from django.db import connection
from django.db.models import (
    Exists,
    F,
    FloatField,
    Max,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    Value,
    Window,
)
from django.db.models.functions import Cast, RowNumber

from .models import Bill, BillEnhancement, BillSearchChunk, BillTopic

MAX_QUERY_BYTES = 512
MAX_QUERY_TOKENS = 32
DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100
MARKER_START = "\ue000"
MARKER_END = "\ue001"


@dataclass(frozen=True)
class SearchSegment:
    text: str
    matched: bool


@dataclass(frozen=True)
class SearchHighlight:
    kind: str
    segments: tuple[SearchSegment, ...]


@dataclass(frozen=True)
class BillSearchHit:
    bill_id: int
    rank: float | None
    highlights: tuple[SearchHighlight, ...]


@dataclass(frozen=True)
class BillSearchQuery:
    q: str | None = None
    sort: str = "unsorted"
    page: int = 1
    page_size: int = DEFAULT_PAGE_SIZE

    @classmethod
    def from_params(cls, params: dict) -> BillSearchQuery:
        q = params.get("q") or None
        return cls(
            q=q,
            sort=params.get("sort") or ("relevance" if q else "unsorted"),
            page=params.get("page", 1),
            page_size=params.get("page_size", DEFAULT_PAGE_SIZE),
        )


@dataclass(frozen=True)
class BillSearchPage:
    count: int
    hits: tuple[BillSearchHit, ...]


def normalize_search_text(value: str) -> str:
    normalized = re.sub(r"\s+", " ", (value or "")).strip()
    if not normalized:
        raise ValueError("q must not be blank")
    if len(normalized.encode("utf-8")) > MAX_QUERY_BYTES:
        raise ValueError(f"q must not exceed {MAX_QUERY_BYTES} UTF-8 bytes")
    if len(re.findall(r"\S+", normalized)) > MAX_QUERY_TOKENS:
        raise ValueError(f"q must not exceed {MAX_QUERY_TOKENS} tokens")
    return normalized


def plain_highlight_segments(text: str, query: str) -> tuple[SearchSegment, ...]:
    """Return escaped-by-construction text segments; never HTML from the database."""
    clean_text = (text or "").replace(MARKER_START, "").replace(MARKER_END, "")
    terms = [term for term in re.findall(r"[\w'-]+", query.lower()) if term]
    ranges: list[tuple[int, int]] = []
    lowered = clean_text.lower()
    for term in terms:
        for match in re.finditer(re.escape(term), lowered):
            ranges.append(match.span())
    if not ranges:
        return (
            (SearchSegment(text=clean_text[:240], matched=False),) if clean_text else ()
        )
    ranges.sort()
    merged: list[tuple[int, int]] = []
    for start, end in ranges:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    result: list[SearchSegment] = []
    cursor = 0
    for start, end in merged:
        if cursor < start:
            result.append(SearchSegment(text=clean_text[cursor:start], matched=False))
        result.append(SearchSegment(text=clean_text[start:end], matched=True))
        cursor = end
    if cursor < len(clean_text):
        result.append(SearchSegment(text=clean_text[cursor:], matched=False))
    return tuple(segment for segment in result if segment.text)


def parse_headline_segments(headline: str) -> tuple[SearchSegment, ...]:
    """Parse only paired sentinels; malformed values downgrade to plain text."""
    if not headline:
        return ()
    result: list[SearchSegment] = []
    cursor = 0
    matched = False
    while cursor < len(headline):
        next_marker = headline.find(MARKER_END if matched else MARKER_START, cursor)
        if next_marker < 0:
            if matched:
                return (
                    SearchSegment(
                        headline.replace(MARKER_START, "").replace(MARKER_END, ""),
                        False,
                    ),
                )
            result.append(SearchSegment(headline[cursor:], False))
            break
        result.append(SearchSegment(headline[cursor:next_marker], matched))
        cursor = next_marker + 1
        matched = not matched
    if matched:
        return (
            SearchSegment(
                headline.replace(MARKER_START, "").replace(MARKER_END, ""), False
            ),
        )
    return tuple(segment for segment in result if segment.text)


def _bill_order(queryset: QuerySet[Bill], sort: str, *, ranked=False) -> QuerySet[Bill]:
    if sort == "relevance" and ranked:
        return queryset.order_by(F("_search_rank").desc(nulls_last=True), "id")
    if sort in {"unsorted", "relevance"}:
        # No ranking criterion. Use a stable order across result pages.
        return queryset.order_by("id")
    date = F("last_action_at")
    if sort == "oldest_activity":
        return queryset.order_by(date.asc(nulls_last=True), "id")
    return queryset.order_by(date.desc(nulls_last=True), "-id")


def _metadata_match(queryset: QuerySet[Bill], query_text: str) -> QuerySet[Bill]:
    matching = queryset
    for term in re.findall(r"[\w'-]+", query_text.lower()):
        matching = matching.filter(
            Q(title__icontains=term)
            | Q(summary__icontains=term)
            | Q(bill_number__icontains=term)
            | Q(status__icontains=term)
            | Q(sponsor__name__icontains=term)
            | Q(sponsor__bioguide_id__icontains=term)
            | Q(
                pk__in=BillTopic.objects.filter(topic__name__icontains=term).values(
                    "bill_id"
                )
            )
        )
    return matching


def _fallback_metadata_search(
    *, queryset: QuerySet[Bill], query: BillSearchQuery
) -> BillSearchPage:
    matching = _bill_order(_metadata_match(queryset, query.q), query.sort)
    count = matching.count()
    offset = (query.page - 1) * query.page_size
    bills = list(matching[offset : offset + query.page_size])
    return BillSearchPage(
        count=count,
        hits=tuple(
            BillSearchHit(
                bill_id=bill.id,
                rank=None,
                highlights=(
                    SearchHighlight(
                        kind="metadata",
                        segments=plain_highlight_segments(
                            "\n".join(
                                part
                                for part in (bill.title, bill.summary or "")
                                if part
                            ),
                            query.q,
                        ),
                    ),
                ),
            )
            for bill in bills
        ),
    )


def matching_bill_queryset(
    *, queryset: QuerySet[Bill], query_text: str
) -> QuerySet[Bill]:
    """Return matching bills without evaluating the result set in Python."""
    if connection.vendor != "postgresql":
        return _metadata_match(queryset, query_text)

    search_query = SearchQuery(query_text, search_type="websearch", config="english")
    indexed_ids = BillSearchChunk.objects.filter(search_vector=search_query).values(
        "bill_id"
    )
    return queryset.filter(pk__in=indexed_ids).union(
        _unindexed_metadata(queryset, query_text), all=True
    )


def _unindexed_metadata(queryset, text):
    return _metadata_match(
        queryset.filter(
            ~Exists(BillSearchChunk.objects.filter(bill_id=OuterRef("pk")))
        ),
        text,
    )


def top_highlight_chunks(chunks):
    return (
        chunks.annotate(
            _highlight_order=Window(
                expression=RowNumber(),
                partition_by=[F("bill_id")],
                order_by=[F("_rank").desc(), F("id").asc()],
            )
        )
        .filter(_highlight_order__lte=3)
        .order_by("bill_id", "-_rank", "id")
    )


def _postgres_search(
    *, queryset: QuerySet[Bill], query: BillSearchQuery
) -> BillSearchPage:
    search_query = SearchQuery(query.q, search_type="websearch", config="english")
    # Rank only matching chunks, once per bill. Keep the unindexed metadata
    # fallback disjoint so neither counting nor pagination needs to deduplicate it.
    chunks = BillSearchChunk.objects.filter(
        search_vector=search_query, bill_id__in=queryset.values("pk")
    )
    unindexed = _unindexed_metadata(queryset, query.q)
    count = chunks.order_by().values("bill_id").distinct().count() + unindexed.count()
    indexed_rows = (
        chunks.order_by()
        .values("bill_id", "bill__last_action_at")
        .annotate(_search_rank=Max(SearchRank(F("search_vector"), search_query)))
    )
    metadata_rows = (
        unindexed.order_by()
        .annotate(_search_rank=Cast(Value(None), FloatField()))
        .values_list("id", "last_action_at", "_search_rank")
    )
    combined = indexed_rows.values_list(
        "bill_id", "bill__last_action_at", "_search_rank"
    ).union(metadata_rows, all=True)
    if query.sort == "relevance":
        ordered = combined.order_by(F("_search_rank").desc(nulls_last=True), "bill_id")
    elif query.sort == "recent_activity":
        ordered = combined.order_by(
            F("bill__last_action_at").desc(nulls_last=True), "-bill_id"
        )
    elif query.sort == "oldest_activity":
        ordered = combined.order_by(
            F("bill__last_action_at").asc(nulls_last=True), "bill_id"
        )
    else:
        ordered = combined.order_by("bill_id")
    offset = (query.page - 1) * query.page_size
    page_rows = [
        (pk, rank) for pk, _, rank in ordered[offset : offset + query.page_size]
    ]
    page_ids = [bill_id for bill_id, _rank in page_rows]
    rank_by_id = {
        bill_id: float(rank) if rank is not None else None
        for bill_id, rank in page_rows
    }
    # Bound the rows BEFORE ts_headline runs, not after materializing all matches.
    highlight_ids = list(
        top_highlight_chunks(
            BillSearchChunk.objects.filter(
                bill_id__in=page_ids, search_vector=search_query
            ).annotate(_rank=SearchRank(F("search_vector"), search_query))
        ).values_list("pk", flat=True)
    )
    chunks = (
        BillSearchChunk.objects.filter(pk__in=highlight_ids, bill_id__in=page_ids)
        .annotate(
            _rank=SearchRank(F("search_vector"), search_query),
            _headline=SearchHeadline(
                "text",
                search_query,
                config="english",
                start_sel=MARKER_START,
                stop_sel=MARKER_END,
                max_words=35,
                min_words=10,
                max_fragments=1,
            ),
        )
        .order_by("bill_id", "-_rank", "id")
    )
    grouped: dict[int, list[tuple[float, str, str]]] = {}
    for chunk in chunks:
        entries = grouped.setdefault(chunk.bill_id, [])
        if len(entries) < 3:
            entries.append((float(chunk._rank), chunk.kind, chunk._headline))
    unindexed_metadata = {
        bill_id: (title, summary)
        for bill_id, title, summary in queryset.filter(
            pk__in=[bill_id for bill_id in page_ids if bill_id not in grouped]
        ).values_list("id", "title", "summary")
    }

    def highlights_for(bill_id: int) -> tuple[SearchHighlight, ...]:
        if bill_id in grouped:
            return tuple(
                SearchHighlight(
                    kind=kind,
                    segments=parse_headline_segments(headline),
                )
                for _rank, kind, headline in grouped[bill_id]
            )
        title, summary = unindexed_metadata.get(bill_id, ("", ""))
        return (
            SearchHighlight(
                kind="metadata",
                segments=plain_highlight_segments(
                    "\n".join(part for part in (title, summary or "") if part),
                    query.q,
                ),
            ),
        )

    return BillSearchPage(
        count=count,
        hits=tuple(
            BillSearchHit(
                bill_id=bill_id,
                rank=rank_by_id[bill_id],
                highlights=highlights_for(bill_id),
            )
            for bill_id in page_ids
        ),
    )


def search_bills(*, queryset: QuerySet[Bill], query: BillSearchQuery) -> BillSearchPage:
    """Search a pre-filtered bill queryset and retain one safe response shape."""
    if not query.q:
        ordered = _bill_order(queryset, query.sort)
        count = ordered.count()
        offset = (query.page - 1) * query.page_size
        return BillSearchPage(
            count=count,
            hits=tuple(
                BillSearchHit(bill_id=bill.id, rank=None, highlights=())
                for bill in ordered[offset : offset + query.page_size]
            ),
        )
    normalized = normalize_search_text(query.q)
    query = BillSearchQuery(
        q=normalized,
        sort=query.sort,
        page=query.page,
        page_size=query.page_size,
    )
    if connection.vendor != "postgresql":
        return _fallback_metadata_search(queryset=queryset, query=query)
    return _postgres_search(queryset=queryset, query=query)


def apply_bill_list_filters(
    queryset: QuerySet[Bill], params: dict, *, user_id=None
) -> QuerySet[Bill]:
    """Apply the public list filters before search ranking or activity counts."""
    session = params.get("session") or params.get("congress")
    if params.get("tracking"):
        from rest_framework.exceptions import NotAuthenticated

        from apps.accounts.models import TrackedBill

        if user_id is None:
            raise NotAuthenticated("Log in to filter tracked bills.")
        tracked = TrackedBill.objects.filter(user_id=user_id).values("bill_id")
        queryset = (
            queryset.filter(pk__in=tracked)
            if params["tracking"] == "tracked"
            else queryset.exclude(pk__in=tracked)
        )
    if session is not None:
        queryset = queryset.filter(session=session)
    if params.get("jurisdiction"):
        queryset = queryset.filter(jurisdiction=params["jurisdiction"].strip())
    if params.get("id") is not None:
        queryset = queryset.filter(pk=params["id"])
    if params.get("bill_number"):
        queryset = queryset.filter(bill_number__icontains=params["bill_number"].strip())
    if params.get("status"):
        status = params["status"].strip()
        if status.startswith("stage:"):
            from apps.legislation.bill_stage import stage_for

            # Classify distinct action strings, not paginated results. Keep this
            # in the shared filter path so saved searches behave identically.
            stage = status.removeprefix("stage:")
            values = queryset.order_by().values_list("status", flat=True).distinct()
            queryset = queryset.filter(
                status__in=[value for value in values if stage_for(value) == stage]
            )
        else:
            # Existing saved searches and URLs retain their text-search meaning.
            queryset = queryset.filter(status__icontains=status)
    if params.get("sponsor"):
        sponsor = params["sponsor"].strip()
        queryset = (
            queryset.filter(sponsor_id=int(sponsor) if sponsor.isdigit() else None)
            if sponsor.isdigit()
            else queryset.filter(sponsor__name__icontains=sponsor)
        )
    if params.get("topic_id") is not None:
        primary_topic = primary_bill_topic_subquery()
        queryset = queryset.annotate(
            _primary_topic_id=Subquery(primary_topic.values("topic_id")[:1])
        ).filter(_primary_topic_id=params["topic_id"])
    elif params.get("topic"):
        topic = params["topic"].strip()
        primary_topic = primary_bill_topic_subquery()
        queryset = queryset.annotate(
            _primary_topic_name=Subquery(primary_topic.values("topic__name")[:1]),
            _primary_topic_slug=Subquery(primary_topic.values("topic__slug")[:1]),
        ).filter(
            Q(_primary_topic_name__icontains=topic)
            | Q(_primary_topic_slug__icontains=topic)
        )
    if params.get("secondary_topic_id") is not None:
        secondary_topic = primary_bill_topic_subquery()
        queryset = queryset.annotate(
            _secondary_topic_id=Subquery(secondary_topic.values("topic_id")[1:2])
        ).filter(_secondary_topic_id=params["secondary_topic_id"])
    if params.get("tertiary_topic_id") is not None:
        tertiary_topic = primary_bill_topic_subquery()
        queryset = queryset.annotate(
            _tertiary_topic_id=Subquery(tertiary_topic.values("topic_id")[2:3])
        ).filter(_tertiary_topic_id=params["tertiary_topic_id"])
    if params.get("enhanced") in {"enhanced", "unenhanced"}:
        has_enhancement = Exists(
            BillEnhancement.objects.filter(
                bill_id=OuterRef("pk"),
                status=BillEnhancement.Status.SUCCEEDED,
            )
        )
        queryset = queryset.annotate(_has_enhancement=has_enhancement).filter(
            _has_enhancement=(params["enhanced"] == "enhanced")
        )
    return queryset


def primary_bill_topic_subquery() -> QuerySet[BillTopic]:
    return BillTopic.objects.filter(bill_id=OuterRef("pk")).order_by(
        F("confidence_score").desc(nulls_last=True),
        "id",
    )
