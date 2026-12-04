from __future__ import annotations

from django.conf import settings
from django.db.models import Prefetch, Q
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from apps.accounts.llm_credentials import llm_feature_available
from apps.accounts.models import selected_credentials
from apps.legislation.models import Bill, BillEnhancement, BillEnhancementAttempt

from .model_selection import (
    credential_target,
    planning_for,
    reasoning_effort,
    saved_claim_mode,
    saved_owned_token_target,
)
from .prompts import TRUNCATED_COVERAGE_NOTICE
from .serializers import EnhancementConfirmationSerializer, enhancement_payload
from .service import (
    EnhancementServiceError,
    confirmation_fingerprint,
    create_enhancement_attempt,
    credential_is_current,
    reader_reconciliation_required,
    retry_allowed,
    retry_enhancement_attempt,
    reusable_claim_inventory,
    reusable_publication,
)
from .shared import shared_enhancement, source_compatible
from .source_packet import PreflightUnavailable, build_enhancement_preflight


class PrivateEnhancementMixin:
    permission_classes = (IsAuthenticated,)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response

    def bill(self, bill_id):
        return get_object_or_404(Bill, pk=bill_id)


class LLMEnhancementThrottle(UserRateThrottle):
    scope = "llm_enhancement"


class EnhancementHistoryPagination(PageNumberPagination):
    page_size = 20
    max_page_size = 100
    page_size_query_param = "page_size"


ATTEMPT_PREFETCH = Prefetch(
    "attempts",
    queryset=BillEnhancementAttempt.objects.select_related("credential").order_by(
        "sequence"
    ),
    to_attr="ordered_attempts_cache",
)


def _service_error(exc: EnhancementServiceError):
    return Response({"error": exc.code}, status=exc.http_status)


def _is_stale(enhancement, bill) -> bool:
    # Display freshness must never rebuild every prompt on page load or polling.
    # Exact request identity is still checked by estimate/create and the worker.
    from .reader_batches import reader_execution_settings
    from .reader_citations import READER_PROMPT_VERSION

    return not (
        _source_compatible(enhancement, bill)
        and enhancement.output_schema_version == "1.4"
        and enhancement.prompt_version == READER_PROMPT_VERSION
        and enhancement.provider == settings.LLM_ENHANCEMENT_PROVIDER
        and enhancement.requested_model == settings.LLM_ENHANCEMENT_MODEL
        and enhancement.reasoning_effort == reasoning_effort()
        and enhancement.source_manifest_json.get("execution_settings")
        == reader_execution_settings()
    )


def _source_compatible(enhancement, bill) -> bool:
    return source_compatible(enhancement, bill)


def _active_reader_payload(user, bill):
    saved = shared_enhancement(bill, include_active=False)
    if saved:
        payload = enhancement_payload(saved, detail=True, viewer=user)
        payload["source_compatible"] = True
        return payload
    return None


def resumable_rerun(user, bill):
    latest = BillEnhancement.objects.filter(bill=bill).order_by("-pk").first()
    if (
        latest
        and (
            latest.rerun_after
            or (
                latest.status == "succeeded"
                and latest.result_completeness == "partial"
                and (latest.result_json or {}).get("claim_contract") == "claims-1"
            )
        )
        and latest.user_id == user.pk
        and latest.status not in {"pending", "running"}
        and retry_allowed(latest.attempts.order_by("-sequence").first())
        and source_compatible(latest, bill)
    ):
        return latest
    return None


class BillEnhancementEstimateView(PrivateEnhancementMixin, APIView):
    def get(self, request, bill_id):
        bill = self.bill(bill_id)
        base = {
            "feature_available": llm_feature_available(),
            "can_enhance": False,
            "unavailable_reason": None,
            "credential_revision": None,
            "requested_model": settings.LLM_ENHANCEMENT_MODEL,
        }
        shared = shared_enhancement(bill)
        rerun = (
            request.query_params.get("rerun") == "1"
            and shared
            and shared.status == "succeeded"
        )
        continuation = resumable_rerun(request.user, bill) if not rerun else None
        if rerun:
            latest_row = (
                BillEnhancement.objects.filter(bill=bill).order_by("-id").first()
            )
            active = BillEnhancement.objects.filter(
                bill=bill, status__in=["pending", "running"]
            ).first()
            if active:
                return Response(
                    {
                        **base,
                        "unavailable_reason": "shared_enhancement_available",
                        "matching_enhancement": enhancement_payload(
                            active, detail=False, viewer=request.user
                        ),
                    }
                )
            base["rerun_after"] = latest_row.pk
        elif continuation and continuation.rerun_after:
            base["rerun_after"] = continuation.rerun_after
        elif shared is not None and not continuation:
            return Response(
                {
                    **base,
                    "unavailable_reason": "shared_enhancement_available",
                    "matching_enhancement": enhancement_payload(
                        shared, detail=False, viewer=request.user
                    ),
                }
            )
        if not base["feature_available"]:
            return Response({**base, "unavailable_reason": "feature_unavailable"})
        if str(bill.jurisdiction or "").strip().lower() != "federal":
            return Response({**base, "unavailable_reason": "unsupported_jurisdiction"})
        credential = selected_credentials(request.user).first()
        base["credential_revision"] = credential.revision if credential else None
        base["requested_model"] = credential_target(credential)[1]
        if credential_target(credential) == ("openrouter", "openrouter/free"):
            return Response({**base, "unavailable_reason": "concrete_model_required"})
        if not credential_is_current(credential):
            if credential is None:
                reason = "credential_not_configured"
            elif not credential.enabled:
                reason = "credential_disabled"
            else:
                reason = "credential_unverified"
            return Response({**base, "unavailable_reason": reason})
        pair = credential_target(credential)
        if (
            rerun
            and (latest_row.provider, latest_row.requested_model) == pair
            and reader_reconciliation_required(
                latest_row.attempts.order_by("-sequence").first()
            )
        ):
            return Response({**base, "unavailable_reason": "reconciliation_required"})
        paused = (
            BillEnhancementAttempt.objects.filter(
                enhancement__user=request.user,
                enhancement__bill=bill,
                enhancement__status="paused",
                enhancement__provider=pair[0],
                enhancement__requested_model=pair[1],
                status="paused",
            )
            .select_related("enhancement")
            .only(
                "execution_config",
                "enhancement__request_fingerprint",
                "enhancement__source_manifest_json",
            )
            .order_by("-pk")
            .first()
        )
        preflight = None
        reuse_publication = "rerun_after" not in base
        if (
            paused
            and not rerun
            and (not continuation or paused.enhancement_id == continuation.pk)
        ):
            with planning_for(
                pair,
                owned_target=saved_owned_token_target(paused),
                claim_mode=saved_claim_mode(paused.enhancement),
            ):
                try:
                    candidate = build_enhancement_preflight(
                        bill, reuse_publication=reuse_publication
                    )
                except PreflightUnavailable:
                    pass
                else:
                    if (
                        candidate.request_fingerprint
                        == paused.enhancement.request_fingerprint
                    ):
                        preflight = candidate
        try:
            if preflight is None:
                with planning_for(pair):
                    preflight = build_enhancement_preflight(
                        bill, reuse_publication=reuse_publication
                    )
        except PreflightUnavailable as exc:
            return Response(
                {
                    **base,
                    "unavailable_reason": exc.reason,
                    "source_coverage": exc.coverage,
                }
            )
        if continuation and (
            pair != (continuation.provider, continuation.requested_model)
            or preflight.request_fingerprint != continuation.request_fingerprint
        ):
            # The estimate describes a different job. Confirm a new generation
            # against the latest row rather than retrying the previous model.
            if shared and shared.status == "succeeded":
                base["rerun_after"] = continuation.pk
                rerun = True
            else:
                base.pop("rerun_after", None)
                try:
                    with planning_for(pair):
                        preflight = build_enhancement_preflight(bill)
                except PreflightUnavailable as exc:
                    return Response(
                        {
                            **base,
                            "unavailable_reason": exc.reason,
                            "source_coverage": exc.coverage,
                        }
                    )
            continuation = None
        matching = continuation
        if not rerun and matching is None:
            matching = (
                BillEnhancement.objects.filter(
                    user=request.user,
                    bill=bill,
                    request_fingerprint=preflight.request_fingerprint,
                )
                .order_by("-created_at")
                .first()
            )
        matching_payload = (
            enhancement_payload(matching, detail=False) if matching else None
        )
        latest = matching_payload.get("latest_attempt") if matching_payload else None
        if (
            latest
            and latest["status"] == "outcome_unknown"
            and not latest["retry_allowed"]
        ):
            return Response(
                {
                    **base,
                    "unavailable_reason": "reconciliation_required",
                    "matching_enhancement": matching_payload,
                }
            )
        reused = reusable_publication(matching, credential) if matching else None
        if reused and not rerun:
            with planning_for(credential_target(credential)):
                preflight = build_enhancement_preflight(bill, reuse_result=reused)
        inventory = None if rerun else reusable_claim_inventory(matching)
        if inventory is not None:
            from .claim_schedule import apply_budget, unfinished_budget

            preflight = apply_budget(
                preflight,
                unfinished_budget(preflight, inventory),
            )
        from .model_capabilities import resolve_capabilities
        from .openrouter_catalog import zero_price

        capabilities = resolve_capabilities(
            preflight.provider, preflight.requested_model
        )
        claim_reader = (
            preflight.source_manifest.get("execution_settings", {}).get("claim_contract")
            == "claims-1"
        )
        return Response(
            {
                **base,
                "cost_status": (
                    "free"
                    if capabilities.pricing and zero_price(capabilities.pricing)
                    else "unknown"
                ),
                "unfinished_part_count": matching_payload["unfinished_part_count"]
                if matching_payload and not rerun and (reused or inventory is not None)
                else 0,
                "estimator": "Conservative UTF-8 byte estimate",
                "can_enhance": True,
                "provider": preflight.provider,
                "requested_model": preflight.requested_model,
                "reasoning_effort": preflight.reasoning_effort,
                "prompt_version": preflight.prompt_version,
                "output_schema_version": preflight.output_schema_version,
                "source_packet_version": preflight.source_packet_version,
                "source_fingerprint": preflight.source_fingerprint,
                "request_fingerprint": confirmation_fingerprint(
                    preflight, credential, base.get("rerun_after")
                ),
                "serialized_request_bytes": len(preflight.request_bytes),
                "estimated_input_tokens": preflight.estimated_input_tokens,
                "max_output_tokens": max(
                    preflight.source_manifest.get("budget", {}).get(
                        "maximum_request_output", 0
                    ),
                    max(
                        p.request_envelope.get(
                            "max_output_tokens",
                            settings.LLM_ENHANCEMENT_MAX_OUTPUT_TOKENS,
                        )
                        for p in (preflight, *preflight.reader_batches)
                    ),
                ),
                "aggregate_budget": preflight.source_manifest.get("budget"),
                "glossary_coverage": preflight.source_manifest.get("glossary"),
                "reader_coverage": None if claim_reader else preflight.source_manifest.get("reader"),
                "claim_review_batches": (
                    preflight.source_manifest.get("budget", {}).get("first_read_batches", len(preflight.reader_batches))
                    if claim_reader else None
                ),
                "source_coverage": preflight.source_manifest.get("coverage"),
                "unresolved_unit_ids": preflight.source_manifest.get(
                    "unresolved_unit_ids", []
                ),
                "max_output_includes_reasoning": True,
                "truncated": preflight.truncated,
                "coverage_notice": (
                    TRUNCATED_COVERAGE_NOTICE if preflight.truncated else None
                ),
                "source_description": preflight.source_manifest.get("source_kind"),
                "matching_enhancement": None if rerun else matching_payload,
            }
        )


class BillEnhancementListCreateView(PrivateEnhancementMixin, APIView):
    def get(self, request, bill_id):
        bill = self.bill(bill_id)
        enhancements = (
            BillEnhancement.objects.filter(user=request.user, bill=bill)
            .prefetch_related(ATTEMPT_PREFETCH)
            .order_by("-created_at", "-id")
        )
        paginator = EnhancementHistoryPagination()
        page = paginator.paginate_queryset(enhancements, request, view=self)
        return paginator.get_paginated_response(
            [enhancement_payload(item, detail=False) for item in page]
        )

    def get_throttles(self):
        return [LLMEnhancementThrottle()] if self.request.method == "POST" else []

    def post(self, request, bill_id):
        bill = self.bill(bill_id)
        serializer = EnhancementConfirmationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            result = create_enhancement_attempt(
                user=request.user,
                bill=bill,
                confirmed=serializer.validated_data,
            )
        except EnhancementServiceError as exc:
            return _service_error(exc)
        payload = enhancement_payload(
            result.enhancement, detail=True, viewer=request.user
        )
        if result.enhancement.rerun_after:
            payload["active_reader"] = _active_reader_payload(request.user, bill)
        return Response(
            payload,
            status=status.HTTP_202_ACCEPTED if result.created else status.HTTP_200_OK,
        )


class PublicBillReaderView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    def get(self, request, bill_id):
        bill = get_object_or_404(Bill, pk=bill_id)
        reader = (
            _active_reader_payload(request.user, bill)
            if llm_feature_available() and bill.jurisdiction == "federal"
            else None
        )
        return (
            Response(reader, headers={"Cache-Control": "no-store"})
            if reader
            else Response(status=status.HTTP_404_NOT_FOUND)
        )


class BillEnhancementLatestView(PrivateEnhancementMixin, APIView):
    def get(self, request, bill_id):
        bill = self.bill(bill_id)
        shared = shared_enhancement(bill)
        active_rerun = (
            BillEnhancement.objects.filter(
                Q(rerun_after__isnull=False)
                | Q(user=request.user, published_attempt__isnull=False),
                bill=bill,
                status__in=["pending", "running"],
            )
            .order_by("-pk")
            .first()
        )
        enhancement = (
            active_rerun
            or resumable_rerun(request.user, bill)
            or shared
            or (
                BillEnhancement.objects.filter(user=request.user, bill=bill)
                .prefetch_related(ATTEMPT_PREFETCH)
                .order_by("-created_at", "-id")
                .first()
            )
        )
        if enhancement is None:
            return Response({"error": "not_found"}, status=status.HTTP_404_NOT_FOUND)
        payload = enhancement_payload(enhancement, detail=True, viewer=request.user)
        payload["source_compatible"] = enhancement == shared or _source_compatible(
            enhancement, bill
        )
        payload["stale"] = not payload["source_compatible"]
        payload["active_reader"] = _active_reader_payload(request.user, bill)
        return Response(payload)


class BillEnhancementDetailView(PrivateEnhancementMixin, APIView):
    def get(self, request, bill_id, enhancement_id):
        bill = self.bill(bill_id)
        enhancement = get_object_or_404(
            BillEnhancement.objects.prefetch_related(ATTEMPT_PREFETCH),
            pk=enhancement_id,
            bill=bill,
        )
        payload = enhancement_payload(enhancement, detail=True, viewer=request.user)
        payload["source_compatible"] = _source_compatible(enhancement, bill)
        payload["stale"] = not payload["source_compatible"]
        payload["active_reader"] = _active_reader_payload(request.user, bill)
        return Response(payload)


class BillEnhancementDiagnosticView(PrivateEnhancementMixin, APIView):
    def get(self, request, bill_id, step_id):
        from django.utils import timezone

        from apps.legislation.models import BillEnhancementDiagnostic

        artifact = get_object_or_404(
            BillEnhancementDiagnostic,
            owner=request.user,
            step_id=step_id,
            step__attempt__enhancement__bill_id=bill_id,
            expires_at__gt=timezone.now(),
        )
        return Response(artifact.payload)


class BillEnhancementRetryView(PrivateEnhancementMixin, APIView):
    throttle_classes = (LLMEnhancementThrottle,)

    def post(self, request, bill_id, enhancement_id):
        bill = self.bill(bill_id)
        serializer = EnhancementConfirmationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            result = retry_enhancement_attempt(
                user=request.user,
                bill=bill,
                enhancement_id=enhancement_id,
                confirmed=serializer.validated_data,
            )
        except EnhancementServiceError as exc:
            return _service_error(exc)
        payload = enhancement_payload(
            result.enhancement, detail=True, viewer=request.user
        )
        if result.enhancement.rerun_after or result.enhancement.published_attempt_id:
            payload["active_reader"] = _active_reader_payload(request.user, bill)
        return Response(
            payload,
            status=status.HTTP_202_ACCEPTED if result.created else status.HTTP_200_OK,
        )
