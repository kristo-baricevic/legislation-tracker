from __future__ import annotations

import copy

from rest_framework import serializers

from apps.legislation.models import BillEnhancement, BillEnhancementAttempt

from .citations import citation_spans
from .prompts import LEGAL_INFORMATION_DISCLAIMER, TRUNCATED_COVERAGE_NOTICE
from .service import retry_allowed, unfinished_part_count


class EnhancementConfirmationSerializer(serializers.Serializer):
    source_fingerprint = serializers.RegexField(r"^[a-f0-9]{64}$")
    request_fingerprint = serializers.RegexField(r"^[a-f0-9]{64}$")
    rerun_after = serializers.IntegerField(min_value=1, required=False)
    credential_revision = serializers.IntegerField(min_value=1)


def _attempt_payload(attempt: BillEnhancementAttempt) -> dict:
    return {
        "id": attempt.pk,
        "sequence": attempt.sequence,
        "status": attempt.status,
        "credential_revision": attempt.credential_revision,
        "estimated_input_tokens": attempt.estimated_input_tokens,
        "usage": {
            "input_tokens": attempt.input_tokens,
            "output_tokens": attempt.output_tokens,
            "total_tokens": attempt.total_tokens,
        },
        "resolved_model": attempt.resolved_model or None,
        "failure_category": attempt.failure_category or None,
        "failure_detail": {
            k: v for k, v in (attempt.failure_detail or {}).items() if k != "operator_error"
        } or None,
        "retry_allowed": retry_allowed(attempt),
        "started_at": attempt.started_at,
        "completed_at": attempt.completed_at,
        "created_at": attempt.created_at,
    }


def _expanded_result(enhancement: BillEnhancement, *, preview_only=False):
    if enhancement.result_json is None:
        return None
    raw = enhancement.result_json
    if preview_only and raw.get("schema_version") != "2.0-source-first":
        result = {
            key: copy.deepcopy(raw[key])
            for key in ("schema_version", "summary", "overview")
            if key in raw
        }
    else:
        result = copy.deepcopy(raw)
    if result.get("schema_version") == "2.0-source-first":
        return result
    sources = {
        source["source_ref"]: source for source in enhancement.source_snapshot_json
    }
    if result.get("schema_version") == "1.4" and not preview_only:
        from .reader_targets import snapshot_targets

        targets = {
            t["target_id"]: t
            for t in snapshot_targets(enhancement.source_snapshot_json)
        }
        result["identity"] = {
            key: enhancement.source_manifest_json[key]
            for key in (
                "document_id",
                "document_content_hash",
                "contract_id",
                "contract_hash",
            )
        }
        for item in result["explanations"]:
            target = targets[item["target_id"]]
            item.update(
                {
                    key: target[key]
                    for key in (
                        "kind",
                        "item_id",
                        "contract_id",
                        "contract_hash",
                        "document_id",
                        "document_content_hash",
                        "original_text",
                    )
                }
            )
    categories = (
        "overview",
        "key_impacts",
        "obligations",
        "funding_and_timing",
        "uncertain_language",
        "glossary",
        "summary",
        "explanations",
    )
    rows = [(category, result.get(category, [])) for category in categories]
    result.pop("claim_inventory", None)
    rows.append(("coverage_gaps", result.get("coverage_gaps", [])))
    if result.get("source_review"):
        # Typed maps and reconciliation receipts are durable validation state,
        # not reader copy. Keep them in the saved result without multiplying
        # public dashboard payloads by the number of source/dependency pages.
        result["source_review"].pop("factual_records", None)
        result["source_review"].pop("dependency_review", None)
        drafts = result["source_review"].pop("policy_drafts", None)
        if drafts is not None:
            from types import SimpleNamespace

            from .policy_compilation import group_policy_drafts

            # Old saved compiler output may have dropped or changed conditions.
            # Re-present its accepted drafts locally; never charge to repair UI.
            result["source_review"]["policy_changes"] = group_policy_drafts(
                SimpleNamespace(source_snapshot=enhancement.source_snapshot_json),
                drafts,
            )
        rows.extend(
            (category, result["source_review"].get(category, []))
            for category in ("financial_items", "additional_changes", "policy_changes")
        )
    for category, items in rows:
        for item in items:
            if category == "glossary":
                target = next(
                    (
                        t
                        for s in sources.values()
                        for t in s.get("glossary_targets", [])
                        if t["definition_id"] == item["definition_id"]
                    ),
                    None,
                )
                if target is None:
                    continue
                item["contract_id"] = target["contract_id"]
                item["term"] = target["term"]
                item["definition"] = target["definition"]
            if item.get("source_quotes"):
                item["cited_sources"] = []
                for quote in item["source_quotes"]:
                    source = sources.get(quote["source_ref"])
                    if not source:
                        continue
                    if raw.get("claim_contract") == "claims-1" and isinstance(
                        quote.get("local_start"), int
                    ):
                        left = quote["local_start"]
                        right = left + len(quote["quote"])
                        matches = (
                            [(left, right)]
                            if left >= 0
                            and source["quoted_text"][left:right] == quote["quote"]
                            else []
                        )
                    else:
                        matches = citation_spans(source["quoted_text"], quote["quote"])
                    if len(matches) != 1:
                        continue
                    local_start, local_end = matches[0]
                    offset = source.get("start_char")
                    start = offset + local_start if offset is not None else None
                    item["cited_sources"].append(
                        {
                            "source_ref": quote["source_ref"],
                            "label": "Cited source",
                            "quoted_text": source["quoted_text"][local_start:local_end],
                            "section_label": source.get("section_label"),
                            "start_char": start,
                            "end_char": (
                                offset + local_end if start is not None else None
                            ),
                        }
                    )
                    if (
                        category == "policy_changes"
                        and raw.get("claim_contract") == "claims-1"
                    ):
                        from .usc_headings import official_references

                        related = official_references(quote["quote"])
                        if related:
                            item["cited_sources"][-1]["referenced_laws"] = list(
                                related.values()
                            )
                if category == "summary" and raw.get("claim_contract") == "claims-1":
                    item["cited_sources"] = summary_ranges(
                        item["cited_sources"], sources
                    )
                continue
            item["cited_sources"] = [
                {
                    "source_ref": source_ref,
                    "label": "Cited source",
                    "quoted_text": sources[source_ref]["quoted_text"],
                    "section_label": sources[source_ref].get("section_label"),
                    "start_char": sources[source_ref].get("start_char"),
                    "end_char": sources[source_ref].get("end_char"),
                }
                for source_ref in item.get("source_refs", [])
                if source_ref in sources
            ]
    return result


def summary_ranges(passages, sources):
    """Rejoin adjoining cited fragments, never span a word the audit did not cite."""
    groups = {}
    for row in passages:
        groups.setdefault(row["source_ref"], []).append(row)
    out = []
    for ref, rows in groups.items():
        source = sources[ref]
        offset = source.get("start_char")
        if offset is None:
            out.extend(rows)
            continue
        for row in sorted(rows, key=lambda r: r["start_char"]):
            prev = out[-1] if out and out[-1]["source_ref"] == ref else None
            if prev and prev["end_char"] <= row["start_char"]:
                text = source["quoted_text"]
                between = text[prev["end_char"] - offset : row["start_char"] - offset]
                if not between.strip():
                    out[-1] = {
                        **prev,
                        "end_char": row["end_char"],
                        "quoted_text": text[
                            prev["start_char"] - offset : row["end_char"] - offset
                        ],
                    }
                    continue
            out.append(row)
    return out


def enhancement_payload(
    enhancement: BillEnhancement, *, detail: bool, viewer=None
) -> dict:
    attempts = getattr(enhancement, "ordered_attempts_cache", None)
    if attempts is None:
        attempts = list(enhancement.attempts.order_by("sequence"))
    unfinished = unfinished_part_count(enhancement)
    payload = {
        "id": enhancement.pk,
        "bill_id": enhancement.bill_id,
        "status": enhancement.status,
        "published_attempt_id": enhancement.published_attempt_id,
        "result_completeness": enhancement.result_completeness,
        "unfinished_part_count": unfinished,
        "has_unfinished_parts": unfinished > 0,
        "provider": enhancement.provider,
        "requested_model": enhancement.requested_model,
        "reasoning_effort": enhancement.reasoning_effort,
        "prompt_version": enhancement.prompt_version,
        "output_schema_version": enhancement.output_schema_version,
        "source_packet_version": enhancement.source_packet_version,
        "source_fingerprint": enhancement.source_fingerprint,
        "request_fingerprint": enhancement.request_fingerprint,
        "truncated": bool(enhancement.source_manifest_json.get("truncated")),
        "coverage_notice": (
            TRUNCATED_COVERAGE_NOTICE
            if enhancement.source_manifest_json.get("truncated")
            else None
        ),
        "disclaimer": LEGAL_INFORMATION_DISCLAIMER,
        "usage": {
            "input_tokens": enhancement.input_tokens,
            "output_tokens": enhancement.output_tokens,
            "total_tokens": enhancement.total_tokens,
        },
        "created_at": enhancement.created_at,
        "updated_at": enhancement.updated_at,
        "completed_at": enhancement.completed_at,
        "latest_attempt": _attempt_payload(attempts[-1]) if attempts else None,
    }
    if detail:
        from .shared import _reader_result_valid

        eligible = enhancement.result_json is None or _reader_result_valid(enhancement)
        payload["result"] = _expanded_result(enhancement) if eligible else None
        payload["attempts"] = [_attempt_payload(attempt) for attempt in attempts]
        payload["poll_after_seconds"] = (
            2
            if enhancement.status
            in {
                BillEnhancement.Status.PENDING,
                BillEnhancement.Status.RUNNING,
            }
            else None
        )
    if viewer is not None and (
        not viewer.is_authenticated or enhancement.user_id != viewer.pk
    ):
        payload["shared"] = True
        payload["latest_attempt"] = None
        payload["published_attempt_id"] = None
        payload["usage"] = {
            "input_tokens": None,
            "output_tokens": None,
            "total_tokens": None,
        }
        if detail:
            payload["attempts"] = []
    return payload
