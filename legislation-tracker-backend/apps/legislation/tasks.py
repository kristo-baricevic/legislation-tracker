"""
Celery tasks: BillContract generation plus topic and similarity updates.
"""

import hashlib
import logging
import re
import time
import uuid
from datetime import timedelta
from typing import Literal

from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.db.models import F, Q, Sum
from django.utils import timezone
from jsonschema import ValidationError

from apps.accounts.llm_credentials import (
    CredentialDecryptionError,
    decrypt_credential,
    llm_feature_available,
)
from apps.accounts.models import LLMCredential
from apps.changelog.services import record_bill_change
from apps.congress.current import current_congress
from apps.ingestion.document_download import reextract_stored_document_text
from apps.ingestion.work_queue import enqueue_ingestion_work
from apps.legislation.comparison import semantic_contracts_equal
from apps.legislation.contract_json import contract_hash_from_dict
from apps.legislation.enhancements.citations import resolve_citations
from apps.legislation.enhancements.diagnostics import validation_diagnostic
from apps.legislation.enhancements.provider_registry import get_provider
from apps.legislation.enhancements.providers.base import ProviderError, ProviderUsage
from apps.legislation.enhancements.providers.session import provider_session
from apps.legislation.enhancements.schema import validate_enhancement_output
from apps.legislation.enhancements.source_packet import (
    PreflightUnavailable,
    build_enhancement_preflight,
)
from apps.legislation.extraction.legacy import (
    LEGACY_SCHEMA_VERSION,
    build_legacy_metadata_contract,
)
from apps.legislation.extraction.reader_language import build_reader_copy
from apps.legislation.extraction.service import extract_contract
from apps.legislation.extraction.types import (
    V21_EXTRACTOR_VERSION,
    V21_SCHEMA_VERSION,
    active_extractor_version,
)
from apps.legislation.models import (
    Bill,
    BillContract,
    BillDocument,
    BillEnhancement,
    BillEnhancementAttempt,
    BillTopic,
    EvidenceSpan,
    ProcessingStatus,
    Topic,
)
from apps.legislation.topic_taxonomy import (
    FALLBACK_TOPIC_SLUG,
    TOPICS,
)

from .match_policy import ORDINARY_FLOOR, feature_score

logger = logging.getLogger(__name__)

CONTRACT_SCHEMA_VERSION = LEGACY_SCHEMA_VERSION
STUB_SCHEMA_VERSION = CONTRACT_SCHEMA_VERSION
SIMILARITY_METHOD = "deterministic-v1"
SIMILARITY_MIN_SCORE = ORDINARY_FLOOR
SIMILARITY_DELIVERY_SECONDS = 10

WORK_KIND_DOCUMENT_CONTRACT = "document_contract"
WORK_KIND_METADATA_CONTRACT = "metadata_contract"
WORK_KIND_TOPIC_UPDATE = "topic_update"
WORK_KIND_SIMILARITY = "similarity"
WORK_KIND_SEARCH_INDEX = "search_index"
SOURCE_REEXTRACTION_VERSION = "structured-source-1.0.0"

_TAXONOMY_BY_SLUG = {entry["slug"]: entry for entry in TOPICS}
_KEYWORD_INDEX = [
    (entry["slug"], [keyword.lower() for keyword in entry["keywords"]])
    for entry in TOPICS
]
GENERIC_SINGLE_HIT_KEYWORDS = {"infrastructure"}
GenerationReason = Literal["ingestion", "schema_backfill"]
GENERATION_REASONS = frozenset({"ingestion", "schema_backfill"})


class ContractWriterDisabledError(RuntimeError):
    """A queued schema backfill cannot run under the active writer rollout."""


def _validated_generation_reason(value: str) -> GenerationReason:
    if value not in GENERATION_REASONS:
        raise ValueError(f"Unsupported contract generation reason: {value}")
    return value


def enqueue_document_contract(
    document,
    *,
    reextract_source: bool = False,
    generation_reason: GenerationReason = "ingestion",
    reconcile_active: bool = False,
):
    generation_reason = _validated_generation_reason(generation_reason)
    extractor_version = active_extractor_version()
    reextraction_version = SOURCE_REEXTRACTION_VERSION if reextract_source else "none"
    source_fingerprint = (
        document.content_hash
        or hashlib.sha256(
            (
                document.extracted_text
                or document.raw_text
                or document.source_url
                or "pending"
            ).encode("utf-8")
        ).hexdigest()
    )
    source_updated_at = max(
        value
        for value in (
            document.downloaded_at,
            document.parsed_at,
            document.created_at,
        )
        if value is not None
    )
    dedupe_key = (
        f"{document.id}:{source_fingerprint}:{extractor_version}:"
        f"{reextraction_version}:{generation_reason}"
    )
    if reconcile_active:
        # Caller holds the bill lock shared with contract promotion. A prior
        # successful extraction may have run while this document was inactive.
        # Reuse live/retry/dead-letter work; only completed work needs a fresh
        # occurrence to reconcile the bill's current analysis.
        from apps.ingestion.models import IngestionWorkItem, IngestionWorkStatus

        latest = (
            IngestionWorkItem.objects.filter(
                kind=WORK_KIND_DOCUMENT_CONTRACT,
                dedupe_key=dedupe_key,
            )
            .order_by("-source_updated_at", "-id")
            .first()
        )
        if latest and latest.status == IngestionWorkStatus.SUCCEEDED:
            source_updated_at = max(
                source_updated_at,
                timezone.now(),
                latest.source_updated_at + timedelta(microseconds=1),
            )
    generation_occurrence = source_updated_at.isoformat()
    return enqueue_ingestion_work(
        kind=WORK_KIND_DOCUMENT_CONTRACT,
        dedupe_key=dedupe_key,
        source_updated_at=source_updated_at,
        payload_json={
            "document_id": document.id,
            **({"reextract_source": True} if reextract_source else {}),
            "generation_reason": generation_reason,
            "extractor_version": extractor_version,
            "generation_occurrence": generation_occurrence,
        },
        jurisdiction=document.bill.jurisdiction,
        congress=document.bill.session,
    )


def enqueue_metadata_contract(bill):
    return enqueue_ingestion_work(
        kind=WORK_KIND_METADATA_CONTRACT,
        dedupe_key=f"{bill.id}:{bill.metadata_hash or 'metadata'}",
        source_updated_at=bill.updated_at or timezone.now(),
        payload_json={"bill_id": bill.id},
        jurisdiction=bill.jurisdiction,
        congress=bill.session,
    )


def enqueue_topic_update(
    *,
    contract=None,
    bill=None,
    source_updated_at=None,
    generation_reason: GenerationReason = "ingestion",
):
    generation_reason = _validated_generation_reason(generation_reason)
    if contract:
        bill = contract.bill
        dedupe_key = (
            f"contract:{contract.id}:{contract.contract_hash}:{generation_reason}"
        )
        source_updated_at = source_updated_at or contract.computed_at or timezone.now()
        payload_json = {
            "contract_id": contract.id,
            "generation_reason": generation_reason,
        }
    elif bill:
        dedupe_key = (
            f"bill:{bill.id}:{bill.metadata_hash or 'metadata'}:{generation_reason}"
        )
        source_updated_at = source_updated_at or bill.updated_at or timezone.now()
        payload_json = {
            "bill_id": bill.id,
            "generation_reason": generation_reason,
        }
    else:
        raise ValueError("A contract or bill is required for topic work")
    return enqueue_ingestion_work(
        kind=WORK_KIND_TOPIC_UPDATE,
        dedupe_key=dedupe_key,
        source_updated_at=source_updated_at,
        payload_json=payload_json,
        jurisdiction=bill.jurisdiction,
        congress=bill.session,
    )


@transaction.atomic
def enqueue_similarity(bill, *, source_updated_at=None):
    from apps.ingestion.models import IngestionWorkItem
    from apps.ingestion.work_queue import MANUAL_BILL_SOURCE_UPDATED_AT

    from .similarity import fingerprint

    # A permanent identity under the durable queue's unique constraint, even
    # for two simultaneous first enqueues. Revisions live in the payload.
    bill = Bill.objects.prefetch_related("bill_topics__topic").get(pk=bill.pk)
    revision = fingerprint(bill)
    payload = {"bill_id": bill.pk, "revision": revision}
    row, created = IngestionWorkItem.objects.select_for_update().get_or_create(
        kind=WORK_KIND_SIMILARITY,
        dedupe_key=f"bill:{bill.pk}",
        source_updated_at=MANUAL_BILL_SOURCE_UPDATED_AT,
        defaults={
            "payload_json": payload,
            "jurisdiction": bill.jurisdiction,
            "congress": bill.session,
        },
    )
    if not created and (
        row.payload_json.get("revision") != revision
        or (source_updated_at and row.status == "succeeded")
    ):
        row.payload_json = payload
        if row.status not in ("dispatched", "processing"):
            row.status = "pending"
            row.available_at = timezone.now()
            row.attempt_count = 0
            row.completed_at = None
            row.last_error = ""
        row.save()
    return row


def enqueue_search_index(bill, *, source_updated_at=None):
    """Persist a coalesced public-search projection request for a bill."""
    if source_updated_at is None:
        current_bill = (
            Bill.objects.filter(pk=bill.pk)
            .values("updated_at", "last_activity_at")
            .first()
        )
        source_updated_at = max(
            value
            for value in (
                current_bill["updated_at"] if current_bill else bill.updated_at,
                (
                    current_bill["last_activity_at"]
                    if current_bill
                    else bill.last_activity_at
                ),
            )
            if value is not None
        )
    return enqueue_ingestion_work(
        kind=WORK_KIND_SEARCH_INDEX,
        dedupe_key=f"bill:{bill.id}",
        source_updated_at=source_updated_at,
        payload_json={"bill_id": bill.id},
        jurisdiction=bill.jurisdiction,
        congress=bill.session,
    )


def _topic_name(slug):
    entry = _TAXONOMY_BY_SLUG.get(slug)
    return entry["name"] if entry else slug.replace("-", " ").title()


def _topic_description(slug):
    entry = _TAXONOMY_BY_SLUG.get(slug)
    return entry.get("description") if entry else None


def _flatten_contract_value(value):
    if isinstance(value, dict):
        return " ".join(_flatten_contract_value(v) for v in value.values())
    if isinstance(value, list):
        return " ".join(_flatten_contract_value(v) for v in value)
    if value is None:
        return ""
    return str(value)


def _tokenize_text(text):
    stop_words = {
        "a",
        "an",
        "and",
        "are",
        "as",
        "be",
        "bill",
        "by",
        "for",
        "in",
        "is",
        "of",
        "on",
        "or",
        "the",
        "this",
        "to",
        "with",
    }
    return {
        token
        for token in re.findall(r"[a-z0-9]+", (text or "").lower())
        if len(token) > 2 and token not in stop_words
    }


def _bill_similarity_features(bill):
    latest_contract_json = {}
    if bill.latest_contract_id:
        latest_contract_json = bill.latest_contract.contract_json or {}
    topic_slugs = {item.topic.slug for item in bill.bill_topics.all()}
    text = " ".join(
        [
            bill.title or "",
            bill.summary or "",
            _flatten_contract_value(latest_contract_json),
        ]
    )
    return {"tokens": _tokenize_text(text), "topics": topic_slugs}


def _jaccard(left, right):
    if not left and not right:
        return 0.0
    return len(left & right) / len(left | right)


def compute_bill_similarity_score(left_bill, right_bill):
    left = _bill_similarity_features(left_bill)
    right = _bill_similarity_features(right_bill)
    return feature_score(left, right)


def _ordered_bill_pair(left_id, right_id):
    return (left_id, right_id) if left_id < right_id else (right_id, left_id)


def _topic_source_text(*, bill, contract=None):
    return " ".join(
        [
            bill.title or "",
            bill.summary or "",
            _flatten_contract_value(contract.contract_json if contract else {}),
        ]
    )


def _keyword_matches(text, keyword):
    keyword = keyword.lower()
    if " " in keyword:
        return keyword in text
    return re.search(rf"\b{re.escape(keyword)}\b", text) is not None


def infer_topic_matches(*, bill, contract=None, max_topics=5):
    """Infer canonical taxonomy topic slugs and confidence from bill/contract text."""
    text = re.sub(
        r"\s+",
        " ",
        _topic_source_text(bill=bill, contract=contract).lower(),
    )
    is_long = len(text) > 500
    matches = []
    for slug, keywords in _KEYWORD_INDEX:
        matched_keywords = [
            keyword for keyword in keywords if _keyword_matches(text, keyword)
        ]
        hit_count = len(matched_keywords)
        min_hits = max(2, len(keywords) // 8) if is_long else 1
        if hit_count == 1 and matched_keywords[0] in GENERIC_SINGLE_HIT_KEYWORDS:
            continue
        if hit_count >= min_hits:
            confidence = min(hit_count / len(keywords), 1.0)
            matches.append((slug, round(confidence, 4)))
    matches.sort(key=lambda item: (-item[1], item[0]))
    if matches:
        return matches[:max_topics]
    return [(FALLBACK_TOPIC_SLUG, 0.0)] if max_topics else []


def infer_topic_slugs(contract):
    """Infer stable policy topic slugs from a bill contract and bill metadata."""
    return [
        slug
        for slug, _confidence in infer_topic_matches(
            bill=contract.bill, contract=contract
        )
    ]


@shared_task
def generate_contract_for_bill(bill_id):
    return _generate_contract_for_bill_impl(bill_id)


def _generate_contract_for_bill_impl(bill_id):
    """
    Create a metadata-only contract when document text is not available yet.
    """
    bill = Bill.objects.filter(pk=bill_id).first()
    if not bill:
        return {"bill_id": bill_id, "skipped": True, "reason": "no_bill"}

    contract_json = build_legacy_metadata_contract(bill)
    new_hash = contract_hash_from_dict(contract_json)
    latest = bill.latest_contract
    if latest and latest.document_id is not None:
        return {"bill_id": bill.id, "contract_id": latest.id, "unchanged": True}
    if latest and latest.contract_hash == new_hash:
        Bill.objects.filter(pk=bill.pk, latest_contract_id=latest.pk).update(
            processing_status=ProcessingStatus.PROCESSING
        )
        enqueue_topic_update(bill=bill)
        return {
            "bill_id": bill.id,
            "contract_id": latest.id,
            "unchanged": True,
        }

    with transaction.atomic():
        bill = Bill.objects.select_for_update().get(pk=bill.pk)
        latest = bill.latest_contract
        if latest and latest.document_id is not None:
            return {"bill_id": bill.id, "contract_id": latest.id, "unchanged": True}
        contract, contract_created = BillContract.objects.get_or_create(
            bill=bill,
            document__isnull=True,
            contract_hash=new_hash,
            defaults={
                "document": None,
                "schema_version": CONTRACT_SCHEMA_VERSION,
                "contract_json": contract_json,
            },
        )
        bill.latest_contract = contract
        # Metadata is a temporary fallback, never proof of completed analysis.
        bill.processing_status = ProcessingStatus.PROCESSING
        bill.save(update_fields=["latest_contract", "processing_status"])

        if contract_created:
            record_bill_change(
                bill=bill,
                contract=contract,
                change_type="contract_update",
                old_value={"contract_hash": latest.contract_hash} if latest else None,
                new_value={
                    "contract_id": contract.id,
                    "contract_hash": new_hash,
                    "schema_version": CONTRACT_SCHEMA_VERSION,
                },
                event_key=f"contract:{contract.id}:{new_hash}",
            )

    enqueue_topic_update(bill=bill)
    enqueue_search_index(bill)
    logger.info(
        "generate_contract_for_bill: bill_id=%s contract_id=%s",
        bill.id,
        contract.id,
    )
    return {"bill_id": bill.id, "contract_id": contract.id, "contract_hash": new_hash}


@shared_task
def generate_contract(
    document_id,
    reextract_source=False,
    generation_reason: GenerationReason = "ingestion",
    extractor_version=None,
    generation_occurrence=None,
):
    return _generate_contract_impl(
        document_id,
        reextract_source=reextract_source,
        generation_reason=generation_reason,
        extractor_version=extractor_version,
        generation_occurrence=generation_occurrence,
    )


def _replace_evidence_spans(*, bill, document, contract, evidence_spans):
    """Replace one document contract's source offsets with the current extraction."""
    EvidenceSpan.objects.filter(contract=contract, document=document).delete()
    EvidenceSpan.objects.bulk_create(
        [
            EvidenceSpan(
                bill=bill,
                document=document,
                contract=contract,
                field_path=span.field_path,
                start_char=span.start_char,
                end_char=span.end_char,
                quoted_text=span.quoted_text,
                page_number=span.page_number,
            )
            for span in evidence_spans
        ]
    )


def _contract_activity_required(*, previous_contract, document, contract_json) -> bool:
    return (
        previous_contract is None
        or previous_contract.document_id != document.id
        or not semantic_contracts_equal(
            previous_contract.contract_json or {},
            contract_json,
        )
    )


def _record_contract_transition(
    *,
    bill,
    document,
    contract,
    previous_contract,
    contract_hash,
    schema_version,
    generation_occurrence,
):
    return record_bill_change(
        bill=bill,
        document=document,
        contract=contract,
        change_type="contract_update",
        old_value=(
            {"contract_hash": previous_contract.contract_hash}
            if previous_contract
            else None
        ),
        new_value={
            "contract_id": contract.id,
            "contract_hash": contract_hash,
            "schema_version": schema_version,
        },
        event_key=(
            "contract-transition:"
            f"{previous_contract.id if previous_contract else 'none'}:"
            f"{contract.id}:{contract_hash}:{generation_occurrence}"
        ),
    )


def _document_generation_occurrence(document) -> str:
    value = max(
        candidate
        for candidate in (
            document.downloaded_at,
            document.parsed_at,
            document.created_at,
        )
        if candidate is not None
    )
    return value.isoformat()


def _current_active_document_id(*, bill_id):
    return (
        BillDocument.objects.filter(bill_id=bill_id, is_active_version=True)
        .order_by(F("source_order").desc(nulls_last=True), "-created_at", "-id")
        .values_list("id", flat=True)
        .first()
    )


def _generate_contract_impl(
    document_id,
    *,
    reextract_source=False,
    generation_reason: GenerationReason | None = "ingestion",
    extractor_version=None,
    generation_occurrence=None,
):
    """
    Build or skip BillContract from BillDocument.extracted_text.
    Sets Bill.latest_contract, ChangeLog(contract_update), EvidenceSpan rows;
    enqueues topic and similarity recomputation.
    """
    document = (
        BillDocument.objects.select_related("bill").filter(pk=document_id).first()
    )
    if not document:
        logger.warning("generate_contract: BillDocument %s not found", document_id)
        return {"document_id": document_id, "skipped": True, "reason": "no_document"}

    bill = document.bill
    has_existing_document_contract = BillContract.objects.filter(
        document=document
    ).exists()
    legacy_payload = generation_reason is None
    if generation_reason is None:
        generation_reason = (
            "schema_backfill" if has_existing_document_contract else "ingestion"
        )
    generation_reason = _validated_generation_reason(generation_reason)
    current_extractor_version = active_extractor_version()
    if extractor_version is None:
        extractor_version = (
            V21_EXTRACTOR_VERSION
            if legacy_payload and generation_reason == "schema_backfill"
            else current_extractor_version
        )
    generation_occurrence = generation_occurrence or _document_generation_occurrence(
        document
    )
    if extractor_version != current_extractor_version:
        if generation_reason == "ingestion":
            replacement = enqueue_document_contract(
                document,
                reextract_source=reextract_source,
                generation_reason="ingestion",
            )
            return {
                "document_id": document.id,
                "skipped": True,
                "reason": "extractor_superseded",
                "replacement_work_id": replacement.id,
            }
        raise ContractWriterDisabledError(
            "schema backfill writer is disabled: "
            f"queued={extractor_version} active={current_extractor_version}"
        )
    logger.info(
        "generate_contract: starting document_id=%s generation_reason=%s",
        document_id,
        generation_reason,
    )
    if generation_reason == "schema_backfill":
        if not has_existing_document_contract:
            raise ValueError(
                "schema backfill requires an existing contract for the same document"
            )

    if reextract_source:
        refreshed_text = reextract_stored_document_text(document)
        if refreshed_text != (document.extracted_text or ""):
            document.extracted_text = refreshed_text or None
            document.parsed_at = timezone.now() if refreshed_text else None
            document.save(update_fields=["extracted_text", "parsed_at"])

    extraction_started = time.monotonic()
    from .processing_cache import cached_extraction

    extraction_result = cached_extraction(
        document,
        bill,
        extract_contract,
        force=reextract_source or generation_reason == "schema_backfill",
    )
    duration_ms = int((time.monotonic() - extraction_started) * 1_000)
    contract_json = extraction_result.contract_json
    evidence_spans = extraction_result.evidence
    extraction_metadata = contract_json.get("extraction", {})
    logger.info(
        "contract_extraction_completed",
        extra={
            "extraction_document_id": document.id,
            "extraction_bill_id": bill.id,
            "extraction_schema": extraction_result.schema_version,
            "extraction_method": extraction_result.method,
            "extraction_parser_version": extraction_metadata.get("parser_version"),
            "extraction_category_counts": {
                category: len(contract_json.get(category, []))
                for category in (
                    "requirements",
                    "funding_items",
                    "timeline_items",
                    "definitions",
                    "applicability",
                    "amendment_operations",
                )
            },
            "extraction_sections_seen": extraction_metadata.get("sections_seen"),
            "extraction_sections_with_claims": extraction_metadata.get(
                "sections_with_claims"
            ),
            "extraction_warnings": extraction_metadata.get("warnings", []),
            "extraction_fallback_reason": extraction_result.fallback_reason,
            "extraction_duration_ms": duration_ms,
        },
    )
    if (
        generation_reason == "schema_backfill"
        and extraction_result.schema_version != V21_SCHEMA_VERSION
    ):
        return {
            "document_id": document.id,
            "skipped": True,
            "reason": "v21_extraction_unavailable",
            "fallback_reason": extraction_result.fallback_reason,
        }
    new_hash = contract_hash_from_dict(contract_json)
    with transaction.atomic():
        locked_bill = (
            Bill.objects.select_for_update(of=("self",))
            .select_related("latest_contract")
            .get(pk=bill.pk)
        )
        locked_document = BillDocument.objects.select_for_update().get(pk=document.pk)
        previous_bill_contract = locked_bill.latest_contract
        contract, created = BillContract.objects.get_or_create(
            bill=locked_bill,
            document=locked_document,
            contract_hash=new_hash,
            defaults={
                "schema_version": extraction_result.schema_version,
                "contract_json": contract_json,
                "reader_copy": build_reader_copy(
                    contract_json, new_hash, document.source_purpose
                ),
            },
        )
        unchanged = not created
        promoted = (
            locked_document.is_active_version
            and _current_active_document_id(bill_id=locked_bill.id)
            == locked_document.id
        )
        if (
            promoted
            and generation_reason == "schema_backfill"
            and previous_bill_contract is not None
            and previous_bill_contract.document_id != locked_document.id
        ):
            promoted = False
        if promoted:
            locked_bill.latest_contract = contract
            locked_bill.processing_status = (
                ProcessingStatus.FAILED
                if (
                    settings.LEGAL_NLP_V21_WRITE_ENABLED
                    and (
                        extraction_result.fallback_reason is not None
                        or not contract_json.get("line_items")
                    )
                )
                or "incomplete_amendment_extraction"
                in extraction_metadata.get("warnings", [])
                else ProcessingStatus.COMPLETE
            )
            locked_bill.save(update_fields=["latest_contract", "processing_status"])
        now = timezone.now()
        locked_document.contract_generated_at = now
        locked_document.save(update_fields=["contract_generated_at"])

        if (
            promoted
            and generation_reason == "ingestion"
            and _contract_activity_required(
                previous_contract=previous_bill_contract,
                document=locked_document,
                contract_json=contract_json,
            )
        ):
            _record_contract_transition(
                bill=locked_bill,
                document=locked_document,
                contract=contract,
                previous_contract=previous_bill_contract,
                contract_hash=new_hash,
                schema_version=extraction_result.schema_version,
                generation_occurrence=generation_occurrence,
            )
        _replace_evidence_spans(
            bill=locked_bill,
            document=locked_document,
            contract=contract,
            evidence_spans=evidence_spans,
        )

    if promoted:
        enqueue_topic_update(
            contract=contract,
            generation_reason=generation_reason,
        )
        enqueue_search_index(locked_bill, source_updated_at=contract.computed_at)

    logger.info(
        "generate_contract: persisted contract_id=%s document_id=%s promoted=%s",
        contract.id,
        document_id,
        promoted,
    )
    if unchanged:
        result = {
            "document_id": document_id,
            "contract_id": contract.id,
            "unchanged": True,
        }
    else:
        result = {
            "document_id": document_id,
            "contract_id": contract.id,
            "contract_hash": new_hash,
        }
    if not promoted:
        result["promoted"] = False
    return result


@shared_task
def update_topics(
    contract_id=None,
    bill_id=None,
    generation_reason: GenerationReason = "ingestion",
):
    return _update_topics_impl(
        contract_id=contract_id,
        bill_id=bill_id,
        generation_reason=generation_reason,
    )


def _update_topics_impl(
    contract_id=None,
    bill_id=None,
    generation_reason: GenerationReason = "ingestion",
):
    """
    Infer Topic tags from a BillContract or Bill and update BillTopic.
    """
    generation_reason = _validated_generation_reason(generation_reason)
    logger.info(
        "update_topics: starting contract_id=%s bill_id=%s",
        contract_id,
        bill_id,
    )
    contract = None
    bill = None
    requested_contract_id = contract_id
    if contract_id:
        contract = (
            BillContract.objects.select_related("bill").filter(pk=contract_id).first()
        )
        if contract:
            bill = contract.bill
            if (
                bill.latest_contract_id is not None
                and bill.latest_contract_id != contract.id
            ):
                if generation_reason == "schema_backfill":
                    return {
                        "contract_id": requested_contract_id,
                        "bill_id": bill.id,
                        "skipped": True,
                        "reason": "superseded",
                    }
                contract = bill.latest_contract
    if bill is None and bill_id:
        bill = Bill.objects.filter(pk=bill_id).first()
        if bill and bill.latest_contract_id:
            contract = bill.latest_contract
    if not bill:
        logger.warning(
            "update_topics: no bill found contract_id=%s bill_id=%s",
            contract_id,
            bill_id,
        )
        return {
            "contract_id": contract_id,
            "bill_id": bill_id,
            "skipped": True,
            "reason": "not_found",
        }

    with transaction.atomic():
        bill = (
            Bill.objects.select_for_update(of=("self",))
            .select_related("latest_contract")
            .filter(pk=bill.pk)
            .first()
        )
        if bill is None:
            return {
                "contract_id": contract_id,
                "bill_id": bill_id,
                "skipped": True,
                "reason": "not_found",
            }
        if (
            generation_reason == "schema_backfill"
            and requested_contract_id is not None
            and bill.latest_contract_id != requested_contract_id
        ):
            return {
                "contract_id": requested_contract_id,
                "bill_id": bill.id,
                "skipped": True,
                "reason": "superseded",
            }
        if bill.latest_contract_id:
            contract = bill.latest_contract
        old_slugs = list(
            BillTopic.objects.filter(bill=bill)
            .order_by("topic__slug")
            .values_list("topic__slug", flat=True)
        )
        from .processing_cache import cached_topics

        matches = cached_topics(
            bill,
            contract,
            infer_topic_matches,
            _KEYWORD_INDEX,
            GENERIC_SINGLE_HIT_KEYWORDS,
        )
        new_slugs = [slug for slug, _confidence in matches]
        confidence_by_slug = dict(matches)
        contract_id_before_match = contract.id if contract else None
        bill.refresh_from_db(fields=["latest_contract"])
        if (
            bill.latest_contract_id is not None
            and bill.latest_contract_id != contract_id_before_match
        ):
            logger.info(
                "update_topics: contract superseded during matching bill_id=%s "
                "contract_id=%s latest_contract_id=%s",
                bill.id,
                contract_id_before_match,
                bill.latest_contract_id,
            )
            return {
                "contract_id": contract_id_before_match,
                "bill_id": bill.id,
                "skipped": True,
                "reason": "superseded",
            }
        topics = []
        for slug in new_slugs:
            topic, _ = Topic.objects.get_or_create(
                slug=slug,
                defaults={
                    "name": _topic_name(slug),
                    "description": _topic_description(slug),
                },
            )
            topics.append(topic)

        BillTopic.objects.filter(bill=bill).exclude(topic__slug__in=new_slugs).delete()
        for topic in topics:
            bill_topic, created = BillTopic.objects.get_or_create(
                bill=bill,
                topic=topic,
                defaults={"confidence_score": confidence_by_slug.get(topic.slug)},
            )
            if not created and bill_topic.confidence_score != confidence_by_slug.get(
                topic.slug
            ):
                bill_topic.confidence_score = confidence_by_slug.get(topic.slug)
                bill_topic.save(update_fields=["confidence_score"])

        if set(old_slugs) != set(new_slugs) and generation_reason == "ingestion":
            record_bill_change(
                bill=bill,
                contract=contract,
                change_type="topic_update",
                old_value={"topics": old_slugs},
                new_value={
                    "topics": new_slugs,
                    "contract_id": contract.id if contract else None,
                },
                event_key=(
                    "topic:"
                    f"{contract.id if contract else bill.id}:"
                    f"{','.join(sorted(new_slugs))}"
                ),
            )

    logger.info(
        "update_topics: success bill_id=%s contract_id=%s topics=%s",
        bill.id,
        contract.id if contract else None,
        new_slugs,
    )
    enqueue_similarity(bill)
    enqueue_search_index(
        bill,
        source_updated_at=(
            contract.computed_at
            if generation_reason == "schema_backfill" and contract
            else None
        ),
    )
    return {
        "contract_id": contract.id if contract else None,
        "bill_id": bill.id,
        "topics": new_slugs,
    }


@shared_task
def backfill_update_topics(session=None):
    """Enqueue topic inference for the latest contract on every matching bill."""
    bills = (
        Bill.objects.filter(latest_contract__isnull=False)
        .select_related("latest_contract")
        .order_by("id")
    )
    if session is not None:
        bills = bills.filter(session=int(session))

    enqueued = 0
    backfill_requested_at = timezone.now()
    for bill in bills:
        contract = bill.latest_contract
        if not contract:
            continue
        enqueue_topic_update(
            contract=contract,
            source_updated_at=backfill_requested_at,
        )
        enqueued += 1

    logger.info(
        "backfill_update_topics: enqueued=%s (session=%s)",
        enqueued,
        session,
    )
    return {"enqueued": enqueued, "session": session}


@shared_task
def schedule_similarity_for_bill(bill_id):
    # Legacy callers also get durable continuations instead of an unbounded scan.
    result = _schedule_similarity_for_bill_impl(bill_id)
    if result.get("has_more"):
        enqueue_similarity(
            Bill.objects.get(pk=bill_id), source_updated_at=timezone.now()
        )
    return result


def _schedule_similarity_for_bill_impl(bill_id, *, chunk_size=100, work_item=None):
    """
    Phase 6: recompute deterministic BillSimilarity rows for one bill.
    """
    from .similarity import run_chunk

    deadline = time.monotonic() + SIMILARITY_DELIVERY_SECONDS
    result = run_chunk(bill_id, chunk_size=chunk_size, work_item=work_item)
    while (
        work_item is not None and result.get("has_more") and time.monotonic() < deadline
    ):
        result = run_chunk(bill_id, chunk_size=chunk_size, work_item=work_item)
    return result


@shared_task
def recompute_similarity_batch(session=None, batch_size=None):
    """Enqueue deterministic similarity recomputation for matching bills."""
    if session is None:
        session = current_congress()
    bills = Bill.objects.all().order_by("id")
    bills = bills.filter(session=int(session))
    from apps.ingestion.models import IngestionWorkItem, IngestionWorkStatus

    from .similarity import fingerprint

    bills = (
        bills.select_related("similarity_state")
        .defer("similarity_state__features")
        .prefetch_related("bill_topics__topic")
    )
    if batch_size is not None:
        bills = bills[: int(batch_size)]
    enqueued = 0
    recompute_requested_at = timezone.now()
    active_ids = set(
        IngestionWorkItem.objects.filter(
            kind=WORK_KIND_SIMILARITY,
            status__in=[
                IngestionWorkStatus.PENDING,
                IngestionWorkStatus.DISPATCHED,
                IngestionWorkStatus.PROCESSING,
            ],
        ).values_list("payload_json__bill_id", flat=True)
    )
    for bill in bills.iterator(chunk_size=100):
        state = getattr(bill, "similarity_state", None)
        if bill.pk in active_ids or (
            state and state.completed_fingerprint == fingerprint(bill)
        ):
            continue
        enqueue_similarity(bill, source_updated_at=recompute_requested_at)
        enqueued += 1
    logger.info(
        "recompute_similarity_batch: enqueued=%s (session=%s batch_size=%s)",
        enqueued,
        session,
        batch_size,
    )
    result = {"enqueued": enqueued, "session": session}
    if batch_size is not None:
        result["batch_size"] = batch_size
    else:
        from .provision_index import refresh
        refresh(int(session))
    return result


ENHANCEMENT_DISPATCH_LEASE_SECONDS = 60


def _known_usage_totals(enhancement_id):
    return BillEnhancementAttempt.objects.filter(
        enhancement_id=enhancement_id,
    ).aggregate(
        input_tokens=Sum("input_tokens"),
        output_tokens=Sum("output_tokens"),
        total_tokens=Sum("total_tokens"),
    )


def _refresh_enhancement_usage(enhancement):
    totals = _known_usage_totals(enhancement.pk)
    enhancement.input_tokens = totals["input_tokens"]
    enhancement.output_tokens = totals["output_tokens"]
    enhancement.total_tokens = totals["total_tokens"]


@shared_task(autoretry_for=())
def dispatch_bill_enhancement_attempts(attempt_ids=None):
    """Lease and publish pending durable attempts; the database is authoritative."""
    now = timezone.now()
    query = BillEnhancementAttempt.objects.filter(
        status=BillEnhancementAttempt.Status.PENDING,
        available_at__lte=now,
    ).filter(
        Q(dispatch_lease_expires_at__isnull=True)
        | Q(dispatch_lease_expires_at__lte=now)
    )
    if attempt_ids is not None:
        query = query.filter(pk__in=list(attempt_ids))
    ids = list(query.order_by("available_at", "id").values_list("id", flat=True)[:100])
    published = 0
    failed = 0
    for attempt_id in ids:
        with transaction.atomic():
            attempt = (
                BillEnhancementAttempt.objects.select_for_update()
                .filter(
                    pk=attempt_id,
                    status=BillEnhancementAttempt.Status.PENDING,
                    available_at__lte=now,
                )
                .filter(
                    Q(dispatch_lease_expires_at__isnull=True)
                    | Q(dispatch_lease_expires_at__lte=now)
                )
                .first()
            )
            if attempt is None:
                continue
            # A lease expiry means delivery is ambiguous, not that the queued
            # message is known to be gone. Reuse the token so both the original
            # and republished message remain able to win the atomic claim.
            dispatch_token = attempt.dispatch_token or uuid.uuid4().hex
            attempt.dispatch_token = dispatch_token
            attempt.dispatch_lease_expires_at = now + timedelta(
                seconds=ENHANCEMENT_DISPATCH_LEASE_SECONDS
            )
            attempt.save(
                update_fields=[
                    "dispatch_token",
                    "dispatch_lease_expires_at",
                    "updated_at",
                ]
            )
        try:
            run_bill_enhancement_attempt.apply_async(args=[attempt_id, dispatch_token])
            published += 1
        # Celery transport exceptions are intentionally normalized here. The
        # durable database row is released for the next dispatcher pass.
        except Exception:  # noqa: BLE001
            failed += 1
            BillEnhancementAttempt.objects.filter(
                pk=attempt_id,
                status=BillEnhancementAttempt.Status.PENDING,
                dispatch_token=dispatch_token,
            ).update(dispatch_token="", dispatch_lease_expires_at=None)
            logger.warning(
                "Bill enhancement publish failed",
                extra={"attempt_id": attempt_id, "category": "dispatch_publish_failed"},
            )
    return {"published": published, "failed": failed}


def _claim_enhancement_attempt(attempt_id, dispatch_token):
    now = timezone.now()
    run_token = uuid.uuid4().hex
    with transaction.atomic():
        attempt = (
            BillEnhancementAttempt.objects.select_for_update()
            .select_related("enhancement")
            .filter(
                pk=attempt_id,
                status=BillEnhancementAttempt.Status.PENDING,
                dispatch_token=dispatch_token,
            )
            .first()
        )
        if attempt is None:
            return None
        attempt.status = BillEnhancementAttempt.Status.RUNNING
        attempt.run_token = run_token
        attempt.lease_expires_at = now + timedelta(
            seconds=settings.LLM_ENHANCEMENT_RUN_LEASE_SECONDS
        )
        attempt.started_at = attempt.started_at or now
        attempt.save(
            update_fields=[
                "status",
                "run_token",
                "lease_expires_at",
                "started_at",
                "updated_at",
            ]
        )
        BillEnhancement.objects.filter(pk=attempt.enhancement_id).update(
            status=BillEnhancement.Status.RUNNING,
            completed_at=None,
        )
    return run_token


def _finish_enhancement_attempt(
    *,
    attempt_id,
    run_token,
    attempt_status,
    failure_category="",
    failure_detail=None,
    usage=None,
    result_json=None,
    provider_response_id="",
    resolved_model="",
    citation_resolution=None,
    cached_preflight=None,
    milestone=False,
):
    usage = usage or ProviderUsage()
    now = timezone.now()
    with transaction.atomic():
        identity = (
            BillEnhancementAttempt.objects.select_related("enhancement")
            .filter(pk=attempt_id)
            .first()
        )
        source_first = (
            identity is not None
            and identity.enhancement.output_schema_version == "2.0-source-first"
        )
        fenced_publication = source_first or (
            identity is not None
            and (
                bool(identity.enhancement.source_manifest_json.get("glossary"))
                or identity.enhancement.output_schema_version == "1.4"
            )
        )
        if fenced_publication:
            # Match service lock ordering. Hold source/credential rows until the
            # publication commits so revocation or a version change cannot race it.
            Bill.objects.select_for_update().get(pk=identity.enhancement.bill_id)
            if identity.credential_id:
                list(
                    LLMCredential.objects.select_for_update().filter(
                        pk=identity.credential_id
                    )
                )
            list(
                BillDocument.objects.select_for_update().filter(
                    bill_id=identity.enhancement.bill_id
                )
            )
        attempt = (
            BillEnhancementAttempt.objects.select_for_update()
            .filter(
                pk=attempt_id,
                status=BillEnhancementAttempt.Status.RUNNING,
                run_token=run_token,
            )
            .first()
        )
        if attempt is None:
            return False
        enhancement = BillEnhancement.objects.select_for_update().get(
            pk=attempt.enhancement_id
        )
        if (
            fenced_publication
            and attempt_status == BillEnhancementAttempt.Status.SUCCEEDED
        ):
            _, _, publication_failure = _worker_preflight(
                attempt, cached_preflight=cached_preflight
            )
            if (
                publication_failure
                or not attempt.lease_expires_at
                or attempt.lease_expires_at <= timezone.now()
            ):
                attempt_status = BillEnhancementAttempt.Status.FAILED
                failure_category = publication_failure or "outcome_unknown"
                result_json = None
        def improves_claim_reader(candidate, *, allow_equal=False):
            from .enhancements.claim_execution import improves_publication
            from .enhancements.shared import _reader_result_valid

            prior = enhancement.result_json if enhancement.published_attempt_id else None
            if prior and enhancement.published_attempt_id != attempt.pk and not _reader_result_valid(enhancement):
                prior = None
            return improves_publication(prior, candidate, allow_equal=allow_equal)

        if milestone:
            if not result_json or attempt_status != BillEnhancementAttempt.Status.SUCCEEDED:
                return False
            if improves_claim_reader(result_json):
                attempt.result_json=result_json
                attempt.save(update_fields=["result_json","updated_at"])
                enhancement.published_attempt=attempt
                enhancement.result_json=result_json
                enhancement.result_completeness="partial"
                enhancement.save(update_fields=["published_attempt","result_json","result_completeness","updated_at"])
            return True
        attempt.status = attempt_status
        attempt.failure_category = failure_category
        attempt.failure_detail = failure_detail or {}
        attempt.input_tokens = usage.input_tokens
        attempt.output_tokens = usage.output_tokens
        attempt.total_tokens = usage.total_tokens
        attempt.provider_response_id = provider_response_id
        attempt.resolved_model = resolved_model
        if result_json is not None or enhancement.published_attempt_id != attempt.pk:
            attempt.result_json = result_json
        attempt.citation_resolution_json = citation_resolution or {}
        attempt.completed_at = now
        attempt.lease_expires_at = None
        attempt.save(
            update_fields=[
                "status",
                "failure_category",
                "failure_detail",
                "input_tokens",
                "output_tokens",
                "total_tokens",
                "provider_response_id",
                "resolved_model",
                "result_json",
                "citation_resolution_json",
                "completed_at",
                "lease_expires_at",
                "updated_at",
            ]
        )
        enhancement.status = attempt_status
        enhancement.completed_at = now
        if (
            result_json
            and result_json.get("schema_version") == "2.0-source-first"
            and attempt_status == BillEnhancementAttempt.Status.SUCCEEDED
        ):
            from .enhancements.source_first_worker import (
                replaces_invalid_publication,
                should_promote,
            )

            if should_promote(
                enhancement.result_json, result_json
            ) or replaces_invalid_publication(enhancement, result_json):
                enhancement.published_attempt = attempt
                enhancement.result_json = result_json
                enhancement.result_completeness = (
                    "partial"
                    if result_json["coverage"]["unresolved_unit_ids"]
                    else "complete"
                )
        if (
            attempt_status == BillEnhancementAttempt.Status.SUCCEEDED
            and enhancement.successful_attempt_id is None
            and enhancement.output_schema_version != "2.0-source-first"
        ):
            enhancement.successful_attempt = attempt
            if not enhancement.published_attempt_id:
                enhancement.result_json = result_json
        if (
            result_json
            and result_json.get("claim_contract") == "claims-1"
            and attempt_status == BillEnhancementAttempt.Status.SUCCEEDED
        ):
            if improves_claim_reader(result_json, allow_equal=enhancement.published_attempt_id == attempt.pk):
                enhancement.published_attempt = enhancement.successful_attempt = attempt
                enhancement.result_json = result_json
                enhancement.result_completeness = (
                    "partial"
                    if result_json["coverage_gaps"]
                    or not result_json["summary"]
                    or result_json["claim_inventory"].get("summary_pending")
                    or result_json["claim_inventory"].get("reference_pending")
                    or result_json["claim_inventory"].get("copy_pending")
                    else "complete"
                )
        if (
            enhancement.published_attempt_id
            and (enhancement.result_json or {}).get("claim_contract") == "claims-1"
        ):
            enhancement.status = BillEnhancementAttempt.Status.SUCCEEDED
        _refresh_enhancement_usage(enhancement)
        enhancement.save(
            update_fields=[
                "status",
                "completed_at",
                "successful_attempt",
                "published_attempt",
                "result_completeness",
                "result_json",
                "input_tokens",
                "output_tokens",
                "total_tokens",
                "updated_at",
            ]
        )
    return True


def _terminal_task_result(*, persisted, status, category=None):
    if not persisted:
        return {"status": "outcome_unknown", "category": "outcome_unknown"}
    result = {"status": status}
    if category:
        result["category"] = category
    return result


def _invalidate_rejected_credential(attempt):
    """Persist definitive auth/model rejection only for the exact revision used."""
    LLMCredential.objects.filter(
        pk=attempt.credential_id,
        revision=attempt.credential_revision,
        provider=attempt.enhancement.provider,
    ).update(
        validation_status=LLMCredential.ValidationStatus.INVALID,
        validated_revision=attempt.credential_revision,
        validated_provider=attempt.enhancement.provider,
        validated_model=attempt.enhancement.requested_model,
        validated_at=timezone.now(),
    )


def _require_quota_revalidation(attempt):
    """Require an explicit post-remediation validation for the used revision."""
    LLMCredential.objects.filter(
        pk=attempt.credential_id,
        revision=attempt.credential_revision,
        provider=attempt.enhancement.provider,
    ).update(
        validation_status=LLMCredential.ValidationStatus.UNVERIFIED,
        validated_revision=None,
        validated_provider="",
        validated_model="",
        validated_at=None,
    )


def _worker_preflight(attempt, cached_preflight=None):
    from .enhancements.model_selection import (
        planning_for,
        saved_claim_mode,
        saved_owned_token_target,
        selectable,
    )

    if not llm_feature_available():
        return None, None, "feature_disabled"
    pair = (attempt.enhancement.provider, attempt.enhancement.requested_model)
    legacy_router = (
        pair == ("openrouter", "openrouter/free") and not attempt.execution_config
    )
    if attempt.credential and not legacy_router and not selectable(pair):
        return None, None, "credential_changed"
    if attempt.execution_config:
        from .enhancements.model_capabilities import resolve_capabilities

        if (
            attempt.execution_config["capability_fingerprint"]
            != resolve_capabilities(*pair).fingerprint
        ):
            return None, None, "preflight_changed"
    with planning_for(
        pair,
        owned_target=saved_owned_token_target(attempt),
        claim_mode=saved_claim_mode(attempt.enhancement),
    ):
        return _selected_worker_preflight(attempt, cached_preflight)


def _selected_worker_preflight(attempt, cached_preflight=None):
    from .enhancements.service import attempt_credential_failure

    failure = attempt_credential_failure(attempt)
    if failure:
        return None, None, failure
    credential = attempt.credential
    enhancement = attempt.enhancement
    try:
        if (
            cached_preflight is not None
            and cached_preflight.output_schema_version == "1.4"
            and cached_preflight.worker_guard
        ):
            from .enhancements.reader_batches import reader_input_guard

            if reader_input_guard(enhancement.bill) != cached_preflight.worker_guard:
                return None, None, "source_unavailable"
            preflight = cached_preflight
        else:
            preflight = build_enhancement_preflight(
                enhancement.bill,
                reuse_result=attempt.reused_result_json,
                cached_preflight=cached_preflight,
                **({"reuse_publication": False} if enhancement.rerun_after else {}),
            )
    except PreflightUnavailable as exc:
        return None, None, exc.reason
    if "approved_claim_budget" in attempt.execution_config:
        from .enhancements.claim_schedule import apply_budget
        preflight=apply_budget(preflight,attempt.execution_config["approved_claim_budget"])
    identity = (
        preflight.request_fingerprint
        == (attempt.approved_request_fingerprint or enhancement.request_fingerprint)
        and preflight.source_fingerprint == enhancement.source_fingerprint
        and preflight.provider == enhancement.provider
        and preflight.requested_model == enhancement.requested_model
        and preflight.reasoning_effort == enhancement.reasoning_effort
        and preflight.prompt_version == enhancement.prompt_version
        and preflight.output_schema_version == enhancement.output_schema_version
        and preflight.source_packet_version == enhancement.source_packet_version
        and preflight.estimated_input_tokens == attempt.estimated_input_tokens
    )
    if not identity:
        return None, None, "source_unavailable"
    try:
        api_key = decrypt_credential(credential)
    except CredentialDecryptionError:
        return None, None, "encryption_error"
    return preflight, api_key, None


@shared_task(autoretry_for=())
@provider_session()
def run_bill_enhancement_attempt(attempt_id, dispatch_token):
    """Claim once: one generation and at most one bounded citation-only repair."""
    run_token = _claim_enhancement_attempt(attempt_id, dispatch_token)
    if run_token is None:
        return {"status": "not_claimed"}
    attempt = BillEnhancementAttempt.objects.select_related(
        "enhancement__bill",
        "credential",
    ).get(pk=attempt_id)
    preflight, api_key, failure = _worker_preflight(attempt)
    if failure:
        persisted = _finish_enhancement_attempt(
            attempt_id=attempt_id,
            run_token=run_token,
            attempt_status=BillEnhancementAttempt.Status.FAILED,
            failure_category=failure,
        )
        return _terminal_task_result(
            persisted=persisted,
            status="failed",
            category=failure,
        )

    try:
        adapter = attempt.execution_config.get("adapter", "existing")
        provider = (
            get_provider(attempt.enhancement.provider)
            if adapter == "existing"
            else get_provider(attempt.enhancement.provider, adapter=adapter)
        )
        if preflight.output_schema_version == "1.4":
            from .enhancements.reader_batches import execute_reader_batches
            from .enhancements.reader_steps import (
                DurableReaderProvider,
                ReaderBudgetPaused,
                ReaderDeliveryComplete,
            )
            from .enhancements.source_first_worker import step_usage

            provider = DurableReaderProvider(
                provider,
                attempt,
                run_token,
                preflight.source_manifest["budget"]["maximum_calls"],
            )

            def reader_checkpoint(completed, completed_calls):
                usage = step_usage(attempt.pk)
                attempt.refresh_from_db()
                _, _, changed = _worker_preflight(attempt, cached_preflight=preflight)
                if changed:
                    raise ProviderError(changed, usage=usage)
                now = timezone.now()
                updated = BillEnhancementAttempt.objects.filter(
                    pk=attempt.pk,
                    status=BillEnhancementAttempt.Status.RUNNING,
                    run_token=run_token,
                    lease_expires_at__gt=now,
                ).update(
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    total_tokens=usage.total_tokens,
                    provider_response_id=completed.response_id,
                    resolved_model=completed.resolved_model,
                    citation_resolution_json={
                        "reader": {
                            "completed_calls": completed_calls,
                            "total_calls": max(
                                completed_calls,
                                (completed.citation_resolution or {})
                                .get("reader", {})
                                .get(
                                    "total_calls",
                                    preflight.source_manifest["budget"][
                                        "planned_calls"
                                    ],
                                ),
                            ),
                        }
                    },
                    lease_expires_at=now
                    + timedelta(
                        seconds=max(
                            settings.LLM_ENHANCEMENT_RUN_LEASE_SECONDS,
                            settings.LLM_ENHANCEMENT_PROVIDER_TIMEOUT_SECONDS + 30,
                        )
                    ),
                )
                if not updated:
                    raise ProviderError(
                        "outcome_unknown", outcome_unknown=True, usage=usage
                    )

            def publish_progress(output):
                validated = validate_enhancement_output(output,preflight.source_snapshot,expected_version="1.4")
                if not _finish_enhancement_attempt(attempt_id=attempt.pk,run_token=run_token,
                    attempt_status=BillEnhancementAttempt.Status.SUCCEEDED,result_json=validated,
                    cached_preflight=preflight,milestone=True):
                    raise ProviderError("preflight_changed")

            provider.publish_progress = publish_progress

            try:
                result = execute_reader_batches(
                    preflight, provider, api_key, reader_checkpoint
                )
            except ReaderBudgetPaused:
                persisted = _finish_enhancement_attempt(
                    attempt_id=attempt_id,
                    run_token=run_token,
                    attempt_status=BillEnhancementAttempt.Status.PAUSED,
                    failure_category="budget_exhausted",
                    failure_detail={
                        "code": "budget_exhausted",
                        "message": "Progress saved. Confirm more usage to continue.",
                    },
                    usage=step_usage(attempt.pk),
                )
                return _terminal_task_result(
                    persisted=persisted, status="paused", category="budget_exhausted"
                )
            except ReaderDeliveryComplete:
                # Round-robin continuation, not a failed attempt or a paid retry.
                # Old broker messages cannot reclaim the new dispatch token.
                with transaction.atomic():
                    updated = BillEnhancementAttempt.objects.filter(
                        pk=attempt.pk,
                        status=BillEnhancementAttempt.Status.RUNNING,
                        run_token=run_token,
                        lease_expires_at__gt=timezone.now(),
                    ).update(
                        status=BillEnhancementAttempt.Status.PENDING,
                        run_token="",
                        lease_expires_at=None,
                        dispatch_token=uuid.uuid4().hex,
                        dispatch_lease_expires_at=None,
                        available_at=timezone.now(),
                    )
                    if not updated:
                        return {"status": "not_claimed"}
                    BillEnhancement.objects.filter(pk=attempt.enhancement_id).update(
                        status=BillEnhancement.Status.PENDING
                    )
                    transaction.on_commit(
                        lambda: dispatch_bill_enhancement_attempts.delay()
                    )
                return {"status": "pending", "resumable": True}
            except ProviderError as error:
                error.usage = step_usage(attempt.pk)
                raise
            validated = validate_enhancement_output(
                result.output, preflight.source_snapshot, expected_version="1.4"
            )
            persisted = _finish_enhancement_attempt(
                attempt_id=attempt_id,
                run_token=run_token,
                attempt_status=BillEnhancementAttempt.Status.SUCCEEDED,
                usage=step_usage(attempt.pk),
                result_json=validated,
                provider_response_id=result.response_id,
                resolved_model=result.resolved_model,
                citation_resolution=result.citation_resolution,
            )
            attempt.refresh_from_db()
            return _terminal_task_result(
                persisted=persisted,
                status=attempt.status,
                category=attempt.failure_category or None,
            )
        if preflight.output_schema_version == "2.0-source-first":
            from .enhancements.source_first_worker import (
                execute_source_first,
                step_usage,
            )

            try:
                analysis = execute_source_first(
                    attempt, run_token, preflight, provider, _worker_preflight
                )
            except ValueError:
                raise ProviderError(
                    "invalid_output",
                    validation_code="source_identity",
                    usage=step_usage(attempt.pk),
                ) from None
            except ProviderError as error:
                error.usage = step_usage(attempt.pk)
                raise
            persisted = _finish_enhancement_attempt(
                attempt_id=attempt_id,
                run_token=run_token,
                attempt_status=BillEnhancementAttempt.Status.SUCCEEDED,
                usage=step_usage(attempt.pk),
                result_json=analysis.output,
                cached_preflight=preflight,
            )
            attempt.refresh_from_db()
            return _terminal_task_result(
                persisted=persisted,
                status=attempt.status,
                category=attempt.failure_category or None,
            )
        try:
            provider_result = provider.enhance_bill(
                api_key=api_key,
                request=preflight,
                timeout_seconds=settings.LLM_ENHANCEMENT_PROVIDER_TIMEOUT_SECONDS,
            )
        except ProviderError as error:
            error.validation_detail = {
                **error.validation_detail,
                "stage": "main_analysis",
            }
            error.citation_resolution = {
                **error.citation_resolution,
                "failed_stage": "main_analysis",
            }
            raise

        def before_repair(audit):
            # Recheck credentials/source/feature before a second paid request.
            attempt.refresh_from_db()
            _, _, failure = _worker_preflight(attempt)
            if failure:
                raise ProviderError(failure, usage=ProviderUsage(0, 0, 0))
            now = timezone.now()
            updated = BillEnhancementAttempt.objects.filter(
                pk=attempt.pk,
                status=BillEnhancementAttempt.Status.RUNNING,
                run_token=run_token,
                lease_expires_at__gt=now,
            ).update(
                citation_resolution_json=audit,
                input_tokens=provider_result.usage.input_tokens,
                output_tokens=provider_result.usage.output_tokens,
                total_tokens=provider_result.usage.total_tokens,
                provider_response_id=provider_result.response_id,
                resolved_model=provider_result.resolved_model,
                lease_expires_at=now
                + timedelta(
                    seconds=max(
                        settings.LLM_ENHANCEMENT_RUN_LEASE_SECONDS,
                        settings.LLM_ENHANCEMENT_PROVIDER_TIMEOUT_SECONDS + 30,
                    )
                ),
            )
            if not updated:
                raise ProviderError(
                    "outcome_unknown",
                    outcome_unknown=True,
                    usage=ProviderUsage(0, 0, 0),
                )

        repair_method = getattr(provider, "repair_citations", None)
        from .enhancements.source_packet import canonical_json_bytes

        provider_result = resolve_citations(
            provider_result,
            attempt.enhancement.source_snapshot_json,
            repair=(
                (
                    lambda payload: repair_method(
                        api_key=api_key,
                        request=preflight,
                        payload=payload,
                        timeout_seconds=settings.LLM_ENHANCEMENT_PROVIDER_TIMEOUT_SECONDS,
                    )
                )
                if repair_method
                else None
            ),
            before_repair=before_repair,
            max_request_bytes=min(
                settings.LLM_ENHANCEMENT_MAX_REQUEST_BYTES,
                settings.LLM_ENHANCEMENT_MAX_ESTIMATED_INPUT_TOKENS,
                len(canonical_json_bytes(preflight.request_envelope)),
            ),
        )
        if preflight.glossary_batches:
            from .enhancements.glossary import execute_glossary_batches

            def glossary_checkpoint(completed, batch_index):
                attempt.refresh_from_db()
                _, _, failure = _worker_preflight(attempt)
                if failure:
                    raise ProviderError(failure, usage=completed.usage)
                now = timezone.now()
                audit = {
                    **completed.citation_resolution,
                    "glossary": {
                        "completed_batches": batch_index,
                        "total_batches": len(preflight.glossary_batches),
                    },
                }
                updated = BillEnhancementAttempt.objects.filter(
                    pk=attempt.pk,
                    status=BillEnhancementAttempt.Status.RUNNING,
                    run_token=run_token,
                    lease_expires_at__gt=now,
                ).update(
                    citation_resolution_json=audit,
                    input_tokens=completed.usage.input_tokens,
                    output_tokens=completed.usage.output_tokens,
                    total_tokens=completed.usage.total_tokens,
                    provider_response_id=completed.response_id,
                    resolved_model=completed.resolved_model,
                    lease_expires_at=now
                    + timedelta(
                        seconds=max(
                            settings.LLM_ENHANCEMENT_RUN_LEASE_SECONDS,
                            settings.LLM_ENHANCEMENT_PROVIDER_TIMEOUT_SECONDS + 30,
                        )
                    ),
                )
                if not updated:
                    raise ProviderError(
                        "outcome_unknown", outcome_unknown=True, usage=completed.usage
                    )

            provider_result = execute_glossary_batches(
                provider_result,
                preflight,
                provider,
                api_key,
                glossary_checkpoint,
            )
    except ProviderError as exc:
        from .enhancements.diagnostics import stored_provider_failure

        if exc.category in {"invalid_credentials", "model_access_denied"}:
            _invalidate_rejected_credential(attempt)
        elif exc.category == "quota_exhausted":
            _require_quota_revalidation(attempt)
        from apps.provider_requests import FailureKind, classify_failure

        if classify_failure(exc) == FailureKind.AMBIGUOUS:
            terminal_status = BillEnhancementAttempt.Status.OUTCOME_UNKNOWN
        elif exc.category == "content_refusal":
            terminal_status = BillEnhancementAttempt.Status.REFUSED
        else:
            terminal_status = BillEnhancementAttempt.Status.FAILED
        persisted = _finish_enhancement_attempt(
            attempt_id=attempt_id,
            run_token=run_token,
            attempt_status=terminal_status,
            failure_category=exc.category,
            failure_detail=stored_provider_failure(exc),
            usage=exc.usage,
            provider_response_id=exc.response_id,
            resolved_model=exc.resolved_model,
            citation_resolution=exc.citation_resolution,
        )
        return _terminal_task_result(
            persisted=persisted,
            status=terminal_status,
            category=exc.category,
        )

    try:
        validated = validate_enhancement_output(
            provider_result.output,
            attempt.enhancement.source_snapshot_json,
            expected_version=attempt.enhancement.output_schema_version,
            aggregate_glossary=bool(preflight.glossary_batches),
        )
    except ValidationError as error:
        persisted = _finish_enhancement_attempt(
            attempt_id=attempt_id,
            run_token=run_token,
            attempt_status=BillEnhancementAttempt.Status.FAILED,
            failure_category="invalid_output",
            failure_detail=validation_diagnostic(error),
            usage=provider_result.usage,
            provider_response_id=provider_result.response_id,
            resolved_model=provider_result.resolved_model,
            citation_resolution=provider_result.citation_resolution,
        )
        return _terminal_task_result(
            persisted=persisted,
            status="failed",
            category="invalid_output",
        )

    persisted = _finish_enhancement_attempt(
        attempt_id=attempt_id,
        run_token=run_token,
        attempt_status=BillEnhancementAttempt.Status.SUCCEEDED,
        usage=provider_result.usage,
        result_json=validated,
        provider_response_id=provider_result.response_id,
        resolved_model=provider_result.resolved_model,
        citation_resolution=provider_result.citation_resolution,
    )
    attempt.refresh_from_db()
    return _terminal_task_result(
        persisted=persisted,
        status=attempt.status,
        category=attempt.failure_category or None,
    )


@shared_task(autoretry_for=())
def refresh_enhancement_models():
    if settings.LLM_ENHANCEMENTS_ENABLED:
        from .enhancements.openrouter_catalog import refresh_catalog

        return len(refresh_catalog())
    return 0


@shared_task(autoretry_for=())
def recover_stale_bill_enhancement_attempts():
    """Expired provider calls are ambiguous and are never returned to pending."""
    from .models import BillEnhancementDiagnostic

    now = timezone.now()
    expired = list(
        BillEnhancementDiagnostic.objects.filter(expires_at__lte=now)
        .order_by("expires_at")
        .values_list("pk", flat=True)[:500]
    )
    if expired:
        BillEnhancementDiagnostic.objects.filter(
            pk__in=expired, expires_at__lte=now
        ).delete()
    ids = list(
        BillEnhancementAttempt.objects.filter(
            status=BillEnhancementAttempt.Status.RUNNING,
            lease_expires_at__lte=now,
        ).values_list("id", flat=True)[:100]
    )
    recovered = 0
    for attempt_id in ids:
        with transaction.atomic():
            attempt = (
                BillEnhancementAttempt.objects.select_for_update()
                .filter(
                    pk=attempt_id,
                    status=BillEnhancementAttempt.Status.RUNNING,
                    lease_expires_at__lte=now,
                )
                .first()
            )
            if attempt is None:
                continue
            attempt.status = BillEnhancementAttempt.Status.OUTCOME_UNKNOWN
            attempt.failure_category = "outcome_unknown"
            from .models import BillEnhancementStep

            BillEnhancementStep.objects.filter(
                attempt=attempt, status="dispatching"
            ).update(status="outcome_unknown")
            if (
                attempt.citation_resolution_json.get("repair", {}).get("status")
                == "requested"
            ):
                attempt.input_tokens = attempt.output_tokens = attempt.total_tokens = (
                    None
                )
                attempt.citation_resolution_json["repair"]["status"] = "outcome_unknown"
            attempt.completed_at = now
            attempt.lease_expires_at = None
            attempt.save(
                update_fields=[
                    "status",
                    "failure_category",
                    "input_tokens",
                    "output_tokens",
                    "total_tokens",
                    "citation_resolution_json",
                    "completed_at",
                    "lease_expires_at",
                    "updated_at",
                ]
            )
            enhancement = BillEnhancement.objects.select_for_update().get(
                pk=attempt.enhancement_id
            )
            enhancement.status = BillEnhancement.Status.OUTCOME_UNKNOWN
            enhancement.completed_at = now
            _refresh_enhancement_usage(enhancement)
            enhancement.save(
                update_fields=[
                    "status",
                    "completed_at",
                    "input_tokens",
                    "output_tokens",
                    "total_tokens",
                    "updated_at",
                ]
            )
            recovered += 1
    return {"recovered": recovered}
