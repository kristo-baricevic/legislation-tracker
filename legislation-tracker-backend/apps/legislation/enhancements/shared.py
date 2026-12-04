"""Reuse bill-only analysis; payer credentials and attempt history remain private."""

from apps.legislation.models import BillEnhancement


def _source_first_inputs(saved, document):
    from .source_graph import document_fingerprint
    from .source_packet import PreflightUnavailable
    from .xml_sections import stored_xml_sections

    manifest = saved.source_manifest_json
    if (
        document is None
        or manifest.get("document_id") != document.pk
        or manifest.get("source_kind") != "pinned_passages"
        or manifest.get("document_version_label") != document.version_label
        or manifest.get("document_content_hash", document.reader_text_hash)
        != document.reader_text_hash
    ):
        return None
    from hashlib import sha256

    from django.core.cache import cache

    from .source_graph import NORMALIZATION_VERSION
    from .xml_sections import XML_SECTION_VERSION

    cache_key = None
    aligned = None
    if document.content_hash and document.object_storage_key:
        identity = (
            document.pk,
            document.version_label,
            document.content_hash,
            document.reader_text_hash,
            document.object_storage_key,
            document.content_type,
            NORMALIZATION_VERSION,
            XML_SECTION_VERSION,
        )
        cache_key = (
            "reader-section-identity:" + sha256(repr(identity).encode()).hexdigest()
        )
        aligned = cache.get(cache_key)
    if aligned is None:
        try:
            sections = stored_xml_sections(document, None)
        except PreflightUnavailable:
            return None
        aligned = (
            document_fingerprint(
                str(document.pk),
                document.version_label,
                document.reader_text_hash,
                sections,
            ),
            sections,
        )
        if cache_key:
            cache.set(cache_key, aligned, timeout=21600)
    fingerprint, sections = aligned
    if saved.source_fingerprint != fingerprint:
        return None
    return document, sections


def _source_first_graph(inputs):
    from .source_graph import build_source_graph

    document, sections = inputs
    text = document.extracted_text or document.raw_text or ""
    return build_source_graph(
        str(document.pk), document.version_label, text, xml_sections=sections
    )


def source_first_reuse(saved):
    """Reuse individually verified siblings even when an old partial reader fails."""
    from .provision_pipeline import verified_reuse_row
    from .source_first_schema import VERSION

    result = saved.result_json
    if not isinstance(result, dict) or result.get("schema_version") != VERSION:
        return None
    document = saved.bill.documents.filter(
        pk=saved.source_manifest_json.get("document_id")
    ).first()
    inputs = _source_first_inputs(saved, document)
    if inputs is None:
        return None
    if _reader_result_valid(saved, source_first_inputs=inputs):
        return result
    graph = _source_first_graph(inputs)
    if result.get("document_fingerprint") != graph.document_fingerprint:
        return None
    units = {unit.id: unit for unit in graph.units}
    provisions = result.get("provisions")
    if not isinstance(provisions, list):
        return None
    rows = []
    for row in provisions:
        if not isinstance(row, dict) or row.get("status") != "explained":
            continue
        try:
            verified_reuse_row(row, units, graph)
        except (KeyError, TypeError, ValueError):
            continue
        rows.append(row)
    if rows:
        return {
            "schema_version": VERSION,
            "document_fingerprint": graph.document_fingerprint,
            "provisions": rows,
        }
    return None


def _source_first_result_valid(saved, inputs):
    from .provision_pipeline import _publication, verified_reuse_row
    from .provision_validation import validate_combined
    from .source_graph import audit_graph

    graph = _source_first_graph(inputs)
    if audit_graph(graph, graph.source_text):
        return False
    result = saved.result_json
    units = {unit.id: unit for unit in graph.units}
    accepted, unresolved = {}, {}
    for row in result["provisions"]:
        if not isinstance(row, dict):
            return False
        uid = row["unit_id"]
        if row["status"] == "explained":
            accepted[uid] = verified_reuse_row(row, units, graph)
        elif row["status"] == "unresolved":
            unresolved[uid] = row["unresolved_reason"]
        else:
            return False
    completeness = "partial" if unresolved else "complete"
    if saved.result_completeness != completeness or validate_combined(
        list(accepted.values())
    ):
        return False
    synopsis = result["synopsis"]
    projected = _publication(
        graph,
        result["plan_fingerprint"],
        accepted,
        unresolved,
        {k: synopsis[k] for k in ("text", "explanation_ids")},
    )
    # Publications predating per-provision digests still receive the original
    # source, schema, and coverage checks above.
    for rebuilt, saved_row in zip(projected["provisions"], result["provisions"], strict=False):
        if "publication_digest" not in saved_row:
            rebuilt.pop("publication_digest", None)
    return projected == result


def validation_key(saved):
    import hashlib

    from .reader_cache import VALIDATOR_VERSION

    # Only the 1.4 readers changed their summary validation rules.
    projection = 22 if saved.output_schema_version == "1.4" else 21
    identity = f"bill-validation:projection-{projection}:{saved.source_fingerprint}:{saved.output_schema_version}:{VALIDATOR_VERSION}:{saved.validation_digest}"
    if saved.output_schema_version == "2.0-source-first":
        identity += f":{saved.result_completeness}"
    return hashlib.sha256(identity.encode()).hexdigest()


def _reader_result_valid(saved, *, source_first_inputs=None):
    import copy
    from types import SimpleNamespace

    from jsonschema import ValidationError

    from apps.legislation.models import BillProcessingCache

    from .schema import validate_enhancement_output

    if saved.output_schema_version == "2.0-source-first":
        if source_first_inputs is None:
            document = saved.bill.documents.filter(
                pk=saved.source_manifest_json.get("document_id")
            ).first()
            source_first_inputs = _source_first_inputs(saved, document)
            if source_first_inputs is None:
                return False
    fingerprint = validation_key(saved)
    cached = BillProcessingCache.objects.filter(pk=fingerprint).first()
    if cached:
        saved.public_preview = cached.result_json.get("preview", "")
        return cached.result_json["valid"]
    valid = True
    try:
        result = copy.deepcopy(saved.result_json)
        review = result.get("source_review") if isinstance(result, dict) else None
        if isinstance(review, dict) and review.get("policy_drafts") is not None:
            from .policy_compilation import group_policy_drafts

            # Validate the same lossless draft projection that readers receive,
            # not obsolete compiler prose. All other validation still applies.
            review["policy_changes"] = group_policy_drafts(
                SimpleNamespace(source_snapshot=saved.source_snapshot_json),
                review["policy_drafts"],
            )
        if saved.output_schema_version == "2.0-source-first":
            valid = _source_first_result_valid(saved, source_first_inputs)
        else:
            validate_enhancement_output(
                result,
                saved.source_snapshot_json,
                expected_version=saved.output_schema_version,
                aggregate_glossary=True,
            )
    except (ValidationError, KeyError, TypeError, ValueError):
        valid = False
    saved.public_preview = ""
    if valid:
        from .serializers import _expanded_result

        public = _expanded_result(saved, preview_only=True)
        if public.get("schema_version") == "2.0-source-first":
            saved.public_preview = public["synopsis"]["text"]
        else:
            saved.public_preview = " ".join(
                item["text"]
                for item in public.get("summary", public.get("overview", []))
            )
    saved.public_preview = saved.public_preview[:800]
    BillProcessingCache.objects.get_or_create(
        pk=fingerprint,
        defaults={
            "kind": "reader-validation",
            "result_json": {"valid": valid, "preview": saved.public_preview},
        },
    )
    return valid


def _source_identity(bill):
    from apps.legislation.models import BillContract

    documents = bill.documents.only(
        "id",
        "bill_id",
        "version_label",
        "reader_text_hash",
        "object_storage_key",
        "content_type",
        "content_hash",
    ).order_by("-created_at", "-id")
    document = (
        documents.filter(is_active_version=True).first()
        or documents.exclude(extracted_text__isnull=True)
        .exclude(extracted_text="")
        .first()
        or documents.exclude(raw_text__isnull=True).exclude(raw_text="").first()
    )
    contract = bill._state.fields_cache.get("latest_contract")
    if contract is None and bill.latest_contract_id:
        contract = (
            BillContract.objects.only("id", "document_id", "contract_hash")
            .filter(pk=bill.latest_contract_id)
            .first()
        )
    return document, contract


def source_compatible(enhancement, bill, *, identity=None):
    document, contract = identity if identity is not None else _source_identity(bill)
    manifest = enhancement.source_manifest_json
    if not document or manifest.get("document_id") != document.pk:
        return False
    if enhancement.output_schema_version == "2.0-source-first":
        return _source_first_inputs(enhancement, document) is not None
    if manifest.get("document_content_hash") != document.reader_text_hash:
        return False
    if enhancement.output_schema_version == "1.4":
        if (
            manifest.get("source_kind") in {"xml_full_review", "reader_targets"}
            and manifest.get("contract_id") is None
        ):
            if contract is None or contract.document_id != document.pk:
                return True
            if hasattr(contract, "json_version"):
                return (contract.schema_version, contract.json_version) != (
                    "2.1-legal-nlp",
                    "2.1-legal-nlp",
                )
            from .reader_targets import reader_contract

            return reader_contract(document) is None
        return bool(
            contract
            and contract.document_id == document.pk
            and manifest.get("contract_id") == contract.pk
            and manifest.get("contract_hash") == contract.contract_hash
        )
    return enhancement.output_schema_version in {"1.1", "1.2", "1.3"}


def shared_enhancement(bill, *, include_active=True):
    # Prefer an already validated result over another user's newer attempt.
    statuses = [BillEnhancement.Status.SUCCEEDED, "claim_partial"]
    if include_active:
        statuses += [BillEnhancement.Status.RUNNING, BillEnhancement.Status.PENDING]
    identity = _source_identity(bill)
    for status in statuses:
        rows = (
            BillEnhancement.objects.filter(bill=bill)
            .defer("result_json", "source_snapshot_json")
            .order_by("-created_at", "-id")
        )
        if status != "claim_partial":
            rows = rows.filter(status=status)
        if status == BillEnhancement.Status.SUCCEEDED:
            rows = rows.exclude(result_json=None).exclude(result_completeness="partial")
        elif status == "claim_partial":
            rows = rows.filter(
                published_attempt__isnull=False,
                result_completeness="partial",
                source_manifest_json__execution_settings__claim_contract="claims-1",
                result_json__isnull=False,
            )
        for saved in rows:
            inputs = None
            if saved.output_schema_version == "2.0-source-first":
                inputs = _source_first_inputs(saved, identity[0])
                if inputs is None:
                    continue
            elif not source_compatible(saved, bill, identity=identity):
                continue
            if status in (
                BillEnhancement.Status.SUCCEEDED,
                "claim_partial",
            ) and not _reader_result_valid(saved, source_first_inputs=inputs):
                continue
            if status == "claim_partial":
                saved.status = (
                    BillEnhancement.Status.SUCCEEDED
                )  # Publication view; do not write attempt state.
            elif status == BillEnhancement.Status.SUCCEEDED:
                return preferred_publications({bill.pk: saved})[bill.pk]
            return saved
    return None


def preferred_publications(selected):
    """Prefer a verified readability upgrade over an older complete claim reader."""
    from django.db.models import Q

    from .claim_execution import improves_publication

    eligible = Q()
    remaining = set()
    for bill_id, saved in selected.items():
        if (
            saved.status == BillEnhancement.Status.SUCCEEDED
            and saved.result_completeness != "partial"
            and saved.source_manifest_json.get("execution_settings", {}).get(
                "claim_contract"
            )
            == "claims-1"
        ):
            remaining.add(bill_id)
            eligible |= Q(
                bill_id=bill_id,
                pk__gt=saved.pk,
                source_fingerprint=saved.source_fingerprint,
            )
    if not eligible:
        return selected
    upgrades = BillEnhancement.objects.filter(
        eligible,
        status=BillEnhancement.Status.SUCCEEDED,
        published_attempt__isnull=False,
        result_completeness="partial",
        result_json__claim_inventory__reference_pending__0__isnull=False,
    ).order_by("-pk")
    preferred = dict(selected)
    for newer in upgrades.iterator():
        if newer.bill_id not in remaining:
            continue
        saved = selected[newer.bill_id]
        candidate = newer.result_json
        if (
            candidate.get("claim_contract") == "claims-1"
            and not candidate.get("coverage_gaps")
            and candidate.get("summary")
            and not candidate["claim_inventory"].get("summary_pending")
            and _reader_result_valid(newer)
            and improves_publication(saved.result_json, candidate)
        ):
            preferred[newer.bill_id] = newer
            remaining.remove(newer.bill_id)
            if not remaining:
                break
    return preferred
