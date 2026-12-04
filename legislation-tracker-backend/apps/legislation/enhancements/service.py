from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounts.llm_credentials import llm_feature_available
from apps.accounts.models import LLMCredential, selected_credentials
from apps.legislation.models import Bill, BillEnhancement, BillEnhancementAttempt

from .dispatch import request_enhancement_dispatch
from .model_selection import (
    credential_target,
    planning_for,
    saved_claim_mode,
    saved_owned_token_target,
    selectable,
)
from .shared import shared_enhancement
from .source_packet import PreflightUnavailable, build_enhancement_preflight

ACTIVE_STATUSES = {
    BillEnhancementAttempt.Status.PENDING,
    BillEnhancementAttempt.Status.RUNNING,
}
USER_RETRYABLE_FAILURES = {
    # Invalid output remains unpublished and terminal for automatic workers,
    # but the user can explicitly confirm a new paid attempt.
    "invalid_output",
    "preflight_changed",
    "credential_changed",
    "credential_disabled",
    "encryption_error",
    "feature_disabled",
    "invalid_credentials",
    "model_access_denied",
    "provider_request_rejected",
    "provider_rate_limited",
    "provider_unavailable",
    "source_unavailable",
}


class EnhancementServiceError(RuntimeError):
    def __init__(self, code: str, *, http_status: int = 409):
        super().__init__(code)
        self.code = code
        self.http_status = http_status


@dataclass(frozen=True)
class AttemptCreation:
    enhancement: BillEnhancement
    attempt: BillEnhancementAttempt
    created: bool


def credential_is_current(credential: LLMCredential | None) -> bool:
    return bool(
        credential
        and credential.enabled
        and selectable(credential_target(credential))
        and credential.validation_status == LLMCredential.ValidationStatus.VALID
        and credential.validated_revision == credential.revision
        and credential.validated_provider == credential.provider
        and credential.validated_model == credential_target(credential)[1]
    )


def attempt_credential_failure(attempt):
    credential = attempt.credential
    enhancement = attempt.enhancement
    if (
        credential is None
        or credential.user_id != enhancement.user_id
        or credential.revision != attempt.credential_revision
        or credential.provider != enhancement.provider
    ):
        return "credential_changed"
    if not credential.enabled:
        return "credential_disabled"
    if not (
        credential.validation_status == LLMCredential.ValidationStatus.VALID
        and credential.validated_revision == credential.revision
        and credential.validated_provider == credential.provider
        and (
            credential.validated_model == enhancement.requested_model
            or attempt.execution_config.get("model") == enhancement.requested_model
        )
    ):
        return "credential_changed"
    return None


def reader_reconciliation_required(attempt):
    if (
        attempt is None
        or attempt.status != BillEnhancementAttempt.Status.OUTCOME_UNKNOWN
        or attempt.enhancement.output_schema_version != "1.4"
    ):
        return False
    from django.db.models import Q

    from apps.legislation.models import BillEnhancementCallCache, BillEnhancementStep

    # Earlier retries can have no steps of their own. Check the shared reservation
    # for the original dispatch as well as one encountered from another job.
    steps = BillEnhancementStep.objects.filter(
        attempt__enhancement_id=attempt.enhancement_id
    )
    blocked = attempt.citation_resolution_json.get("blocked_reservation")
    return (
        BillEnhancementCallCache.objects.filter(status="dispatching")
        .filter(Q(pk__in=steps.values("request_fingerprint")) | Q(pk=blocked))
        .exists()
    )


def unfinished_part_count(saved) -> int:
    if saved.result_completeness != "partial" or not isinstance(
        saved.result_json, dict
    ):
        return 0
    result = saved.result_json
    if result.get("claim_contract") == "claims-1":
        from .claim_schedule import unfinished_claim_work

        inventory = result.get("claim_inventory")
        if not isinstance(inventory, dict):
            return 0
        # Do not offer a targeted retry when a saved work list is malformed.
        for field in ("gaps", "copy_pending", "reference_pending"):
            ids = inventory.get(field, [])
            if not isinstance(ids, list) or not all(
                isinstance(k, str) and k for k in ids
            ):
                return 0
        if not isinstance(inventory.get("accepted", []), list) or not isinstance(
            inventory.get("duplicate_of", {}), dict
        ):
            return 0
        gaps, summary, pending = unfinished_claim_work(inventory)
        # A wording edit and a reference edit for one explanation are one part.
        from .financial_claims import fingerprint

        explanations = {fingerprint(claim) for claims in pending.values() for claim in claims}
        return len(gaps) + len(explanations) + int(summary)
    if saved.output_schema_version == "2.0-source-first":
        rows = result.get("provisions")
        if not isinstance(rows, list):
            return 0
        return len({
            row["unit_id"]
            for row in rows
            if isinstance(row, dict)
            and row.get("status") == "unresolved"
            and isinstance(row.get("unit_id"), str)
            and row["unit_id"]
            and isinstance(row.get("unresolved_reason"), str)
            and row.get("unresolved_reason")
            not in {
                "source_context_unresolved",
                "unexplained_source",
                "input_limit",
                "output_limit",
            }
        })
    return 0


def reusable_claim_inventory(saved):
    """Only budget unfinished work when the worker can reuse the publication."""
    from .shared import _reader_result_valid

    if (
        saved
        and saved.published_attempt_id
        and saved.result_completeness == "partial"
        and isinstance(saved.result_json, dict)
        and saved.result_json.get("claim_contract") == "claims-1"
        and _reader_result_valid(saved)
    ):
        return saved.result_json["claim_inventory"]
    return None


def retry_allowed(attempt: BillEnhancementAttempt | None) -> bool:
    if attempt is None:
        return False
    if attempt.status == BillEnhancementAttempt.Status.SUCCEEDED:
        from .shared import _reader_result_valid

        saved = attempt.enhancement
        return (
            unfinished_part_count(saved) > 0
            or saved.result_json is not None
            and not _reader_result_valid(saved)
        )
    if attempt.status == BillEnhancementAttempt.Status.OUTCOME_UNKNOWN:
        return not reader_reconciliation_required(attempt)
    if attempt.status == BillEnhancementAttempt.Status.PAUSED:
        return True
    if attempt.status != BillEnhancementAttempt.Status.FAILED:
        return False
    if attempt.failure_category == "quota_exhausted":
        credential = attempt.credential
        return bool(
            credential_is_current(credential)
            and attempt.completed_at
            and credential.validated_at
            and credential.validated_at > attempt.completed_at
        )
    return attempt.failure_category in USER_RETRYABLE_FAILURES


def reusable_publication(enhancement, credential):
    from .shared import source_first_reuse

    published = enhancement.published_attempt
    if (
        enhancement.output_schema_version == "2.0-source-first"
        and enhancement.result_completeness == "partial"
        and published
        and published.credential_id == credential.pk
        and published.credential_revision == credential.revision
    ):
        return source_first_reuse(enhancement)
    return None


def execution_config(provider, model, credential):
    from .model_capabilities import resolve_capabilities
    from .model_selection import owned_token_target
    from .provider_registry import adapter_for

    limits = resolve_capabilities(provider, model)
    return {
        "provider": provider,
        "model": model,
        "credential_id": credential.pk,
        "revision": credential.revision,
        "owned_token_target": owned_token_target(),
        "claim_schedule": 2,
        "adapter": adapter_for(provider),
        "capabilities": asdict(limits),
        "capability_fingerprint": limits.fingerprint,
    }


def confirmation_fingerprint(preflight, credential, rerun_after=None):
    config = execution_config(preflight.provider, preflight.requested_model, credential)
    identity = f"{preflight.request_fingerprint}:{credential.pk}:{credential.revision}:{config['adapter']}:{config['capability_fingerprint']}"
    if preflight.source_manifest.get("execution_settings", {}).get("claim_contract"):
        identity += ":first-read-2"
        budget = preflight.source_manifest.get("budget", {})
        if "first_read_batches" in budget:
            identity += f":unfinished:{budget['maximum_calls']}:{budget['maximum_input']}:{budget['first_read_batches']}"
    if rerun_after is not None:
        identity += f":rerun:{rerun_after}"
    return hashlib.sha256(identity.encode()).hexdigest()


def _validate_confirmation(preflight, credential, confirmed) -> None:
    if (preflight.provider, preflight.requested_model) == (
        "openrouter",
        "openrouter/free",
    ):
        raise EnhancementServiceError("concrete_model_required")
    if confirmed.get("source_fingerprint") != preflight.source_fingerprint:
        raise EnhancementServiceError("preflight_changed")
    if confirmed.get("credential_revision") != credential.revision:
        raise EnhancementServiceError("credential_changed")
    if confirmed.get("request_fingerprint") != confirmation_fingerprint(
        preflight, credential, confirmed.get("rerun_after")
    ):
        raise EnhancementServiceError("preflight_changed")


def _locked_credential(user) -> LLMCredential:
    type(user).objects.select_for_update().get(pk=user.pk)
    credential = selected_credentials(user).select_for_update().first()
    if credential is None:
        raise EnhancementServiceError("credential_not_configured")
    if not credential.enabled:
        raise EnhancementServiceError("credential_disabled")
    if not selectable(credential_target(credential)):
        raise EnhancementServiceError("credential_changed")
    return credential


def _require_current_validation(credential: LLMCredential) -> None:
    if not credential_is_current(credential):
        raise EnhancementServiceError("credential_unverified")


def _build_locked_preflight(
    bill_id: int,
    credential,
    *,
    owned_target=None,
    claim_mode=None,
    reuse_publication=True,
):
    bill = Bill.objects.select_for_update().get(pk=bill_id)
    try:
        with planning_for(
            credential_target(credential),
            owned_target=owned_target,
            claim_mode=claim_mode,
        ):
            return bill, build_enhancement_preflight(
                bill, reuse_publication=reuse_publication
            )
    except PreflightUnavailable as exc:
        raise EnhancementServiceError(exc.reason) from exc


def _new_enhancement(*, user, bill, preflight, rerun_after=None) -> BillEnhancement:
    from .provider_registry import adapter_for

    return BillEnhancement.objects.create(
        user=user,
        rerun_after=rerun_after,
        bill=bill,
        provider=preflight.provider,
        requested_model=preflight.requested_model,
        reasoning_effort=preflight.reasoning_effort,
        prompt_version=preflight.prompt_version,
        output_schema_version=preflight.output_schema_version,
        source_packet_version=preflight.source_packet_version,
        source_fingerprint=preflight.source_fingerprint,
        request_fingerprint=preflight.request_fingerprint,
        source_manifest_json={
            **preflight.source_manifest,
            "adapter": adapter_for(preflight.provider),
        },
        source_snapshot_json=preflight.source_snapshot,
    )


def _create_attempt(
    *,
    enhancement,
    credential,
    estimated_input_tokens,
    sequence,
    approved_request_fingerprint="",
    reused_result=None,
):
    attempt = BillEnhancementAttempt.objects.create(
        enhancement=enhancement,
        sequence=sequence,
        approved_request_fingerprint=approved_request_fingerprint,
        execution_config=execution_config(
            enhancement.provider, enhancement.requested_model, credential
        ),
        reused_result_json=reused_result,
        credential=credential,
        credential_revision=credential.revision,
        status=BillEnhancementAttempt.Status.PENDING,
        available_at=timezone.now(),
        estimated_input_tokens=estimated_input_tokens,
    )
    transaction.on_commit(lambda: request_enhancement_dispatch(attempt.pk))
    return attempt


def create_enhancement_attempt(*, user, bill, confirmed) -> AttemptCreation:
    if not llm_feature_available():
        raise EnhancementServiceError("feature_unavailable", http_status=503)

    with transaction.atomic():
        # The bill lock serializes requests across users, not just one payer.
        locked_bill = Bill.objects.select_for_update().get(pk=bill.pk)
        shared = shared_enhancement(locked_bill)
        rerun_after = confirmed.get("rerun_after")
        if rerun_after is not None:
            previous = (
                BillEnhancement.objects.filter(bill=locked_bill).order_by("-id").first()
            )
            replay = BillEnhancement.objects.filter(
                bill=locked_bill, rerun_after=rerun_after
            ).first()
            if replay:
                return AttemptCreation(
                    replay, replay.attempts.latest("sequence"), False
                )
            if (
                not previous
                or previous.pk != rerun_after
                or not shared
                or shared.status != "succeeded"
            ):
                raise EnhancementServiceError("preflight_changed")
            if BillEnhancement.objects.filter(
                bill=locked_bill, status__in=ACTIVE_STATUSES
            ).exists():
                raise EnhancementServiceError("preflight_changed")

        elif shared is not None:
            latest = shared.attempts.order_by("-sequence").first()
            if latest is not None:
                return AttemptCreation(shared, latest, False)
        credential = _locked_credential(user)
        if (
            rerun_after is not None
            and credential_target(credential)
            == (previous.provider, previous.requested_model)
            and reader_reconciliation_required(
                previous.attempts.order_by("-sequence").first()
            )
        ):
            raise EnhancementServiceError("reconciliation_required")
        locked_bill, preflight = _build_locked_preflight(
            bill.pk, credential, reuse_publication=rerun_after is None
        )
        _validate_confirmation(preflight, credential, confirmed)
        _require_current_validation(credential)
        enhancement = (
            BillEnhancement.objects.select_for_update()
            .filter(
                user=user,
                bill=locked_bill,
                request_fingerprint=preflight.request_fingerprint,
            )
            .first()
        )
        if rerun_after is None and enhancement is not None:
            latest = enhancement.attempts.order_by("-sequence").first()
            if (
                enhancement.status
                in {
                    BillEnhancement.Status.PENDING,
                    BillEnhancement.Status.RUNNING,
                }
                and latest is not None
            ):
                return AttemptCreation(enhancement, latest, False)
            raise EnhancementServiceError("retry_required")

        try:
            # Keep uniqueness races inside a savepoint so the outer transaction
            # remains usable when another request wins the same identity.
            with transaction.atomic():
                enhancement = _new_enhancement(
                    user=user,
                    bill=locked_bill,
                    preflight=preflight,
                    rerun_after=rerun_after,
                )
                attempt = _create_attempt(
                    enhancement=enhancement,
                    credential=credential,
                    estimated_input_tokens=preflight.estimated_input_tokens,
                    sequence=1,
                )
        except IntegrityError:
            enhancement = BillEnhancement.objects.get(
                user=user,
                bill=locked_bill,
                request_fingerprint=preflight.request_fingerprint,
                rerun_after=rerun_after,
            )
            attempt = enhancement.attempts.order_by("-sequence").first()
            if attempt is None:
                raise
            return AttemptCreation(enhancement, attempt, False)
        return AttemptCreation(enhancement, attempt, True)


def retry_enhancement_attempt(
    *,
    user,
    bill,
    enhancement_id: int,
    confirmed,
) -> AttemptCreation:
    if not llm_feature_available():
        raise EnhancementServiceError("feature_unavailable", http_status=503)

    with transaction.atomic():
        locked_bill = Bill.objects.select_for_update().get(pk=bill.pk)
        enhancement = (
            BillEnhancement.objects.select_for_update()
            .filter(pk=enhancement_id, user=user, bill=locked_bill)
            .first()
        )
        if enhancement is None:
            raise EnhancementServiceError("not_found", http_status=404)
        shared = shared_enhancement(locked_bill)
        if confirmed.get("rerun_after") != enhancement.rerun_after:
            raise EnhancementServiceError("preflight_changed")
        continuing_rerun = (
            enhancement.rerun_after
            and not BillEnhancement.objects.filter(
                bill=locked_bill, pk__gt=enhancement.pk
            ).exists()
        )
        if (
            shared is not None
            and shared.pk != enhancement.pk
            and not (continuing_rerun and shared.status == "succeeded")
        ):
            latest = shared.attempts.order_by("-sequence").first()
            if latest is not None:
                return AttemptCreation(shared, latest, False)
        credential = _locked_credential(user)
        latest = enhancement.attempts.order_by("-sequence").first()
        if reader_reconciliation_required(latest):
            raise EnhancementServiceError("reconciliation_required")
        paused = latest and latest.status == "paused"
        claim_mode = saved_claim_mode(enhancement) if paused else None
        owned_target = saved_owned_token_target(latest) if paused else None
        _, preflight = _build_locked_preflight(
            locked_bill.pk,
            credential,
            owned_target=owned_target,
            claim_mode=claim_mode,
            reuse_publication=not enhancement.rerun_after,
        )
        base_fingerprint = preflight.request_fingerprint
        if (
            confirmed.get("source_fingerprint") != preflight.source_fingerprint
            or enhancement.request_fingerprint != base_fingerprint
            or (enhancement.provider, enhancement.requested_model)
            != (preflight.provider, preflight.requested_model)
        ):
            raise EnhancementServiceError("preflight_changed")
        reused_result = reusable_publication(enhancement, credential)
        if reused_result:
            with planning_for(
                credential_target(credential),
                owned_target=owned_target,
                claim_mode=claim_mode,
            ):
                preflight = build_enhancement_preflight(
                    locked_bill, reuse_result=reused_result
                )
        inventory = reusable_claim_inventory(enhancement)
        if inventory is not None:
            from .claim_schedule import apply_budget, unfinished_budget

            preflight = apply_budget(
                preflight,
                unfinished_budget(preflight, inventory),
            )
        _validate_confirmation(preflight, credential, confirmed)
        _require_current_validation(credential)

        if latest is not None and latest.status in ACTIVE_STATUSES:
            return AttemptCreation(enhancement, latest, False)
        if not retry_allowed(latest):
            raise EnhancementServiceError("retry_not_allowed")

        with planning_for(
            credential_target(credential),
            owned_target=owned_target,
            claim_mode=claim_mode,
        ):
            attempt = _create_attempt(
                enhancement=enhancement,
                credential=credential,
                estimated_input_tokens=preflight.estimated_input_tokens,
                sequence=latest.sequence + 1,
                approved_request_fingerprint=preflight.request_fingerprint,
                reused_result=reused_result,
            )
            if inventory is not None:
                attempt.execution_config = {
                    **attempt.execution_config,
                    "unfinished_only": True,
                    "approved_claim_budget": preflight.source_manifest["budget"],
                    "baseline_attempt": enhancement.published_attempt_id,
                }
                attempt.save(update_fields=["execution_config"])
        if latest.status == BillEnhancementAttempt.Status.PAUSED:
            from apps.legislation.models import BillEnhancementWorkUnit

            BillEnhancementWorkUnit.objects.bulk_create(
                [
                    BillEnhancementWorkUnit(
                        attempt=attempt,
                        node_key=node.node_key,
                        parent_key=node.parent_key,
                        batch_index=node.batch_index,
                        request_json=node.request_json,
                        status=node.status,
                        result_json=node.result_json,
                        reason=node.reason,
                    )
                    for node in latest.work_units.all()
                ]
            )
            # The confirmed request fingerprint above fixes provider/model.
            # Rotating its API key must not switch models halfway through a plan.
            attempt.pinned_model = latest.pinned_model
            attempt.save(update_fields=["pinned_model"])
        enhancement.status = BillEnhancement.Status.PENDING
        enhancement.completed_at = None
        enhancement.save(update_fields=["status", "completed_at", "updated_at"])
        return AttemptCreation(enhancement, attempt, True)
