"""Assemble a failed reader's publication from saved responses. No provider transport."""

from datetime import timedelta
from uuid import uuid4

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.legislation.enhancements.claim_execution import execute
from apps.legislation.enhancements.providers.base import ProviderResult, ProviderUsage
from apps.legislation.enhancements.reader_cache import call_identity
from apps.legislation.enhancements.reader_citations import cached_citations
from apps.legislation.enhancements.reader_steps import ReaderBudgetPaused
from apps.legislation.enhancements.schema import validate_enhancement_output
from apps.legislation.models import (
    Bill,
    BillEnhancement,
)
from apps.legislation.models import (
    BillEnhancementAttempt as Attempt,
)
from apps.legislation.tasks import _finish_enhancement_attempt, _worker_preflight


class SavedResponses:
    def __init__(self, attempt):
        self.attempt = attempt
        self.hits = self.misses = 0
        self.steps = {
            diag["logical_fingerprint"]: ProviderResult(
                out, ProviderUsage(0, 0, 0), rid, diag.get("resolved_model", "")
            )
            for diag, out, rid in attempt.steps.model.objects.filter(
                attempt__enhancement=attempt.enhancement,
                attempt__sequence__lte=attempt.sequence,
                status="validated",
            )
            .order_by("pk")
            .values_list("diagnostics", "result_json", "response_id")
            if diag.get("logical_fingerprint") and out
        }

    def enhance_bill(self, *, request, **kwargs):
        key, _ = call_identity(
            request, adapter=self.attempt.execution_config.get("adapter", "existing")
        )
        if key in self.steps:
            self.hits += 1
            return self.steps[key]
        self.misses += 1
        raise ReaderBudgetPaused()


class Command(BaseCommand):
    help = (
        "Recover verified reader work locally. Dry run unless --publish is specified."
    )

    def add_arguments(self, parser):
        parser.add_argument("attempt", type=int)
        parser.add_argument("--publish", action="store_true")

    def handle(self, attempt, publish, **options):
        source = Attempt.objects.select_related("credential", "enhancement__bill").get(
            pk=attempt
        )
        e = source.enhancement
        if (
            source.status != "failed"
            or e.published_attempt_id
            or e.source_manifest_json.get("execution_settings", {}).get(
                "claim_contract"
            )
            != "claims-1"
        ):
            raise CommandError("Requires a failed, unpublished claim-reader attempt.")
        plan, _, error = _worker_preflight(source)
        if error:
            raise CommandError(error)
        provider = SavedResponses(source)
        result = cached_citations(execute)(plan, provider, None, lambda *_: None)
        output = validate_enhancement_output(
            result.output, plan.source_snapshot, expected_version="1.4"
        )
        inv = output["claim_inventory"]
        self.stdout.write(
            f"Verified {len(inv['accepted'])} claims, {len(output['summary'])} summary sentences, "
            f"{len(inv.get('reader_copy', {}))} wording edits; {provider.hits} saved responses used. No API calls."
        )
        if not publish:
            return
        with transaction.atomic():
            Bill.objects.select_for_update().get(pk=e.bill_id)
            locked = BillEnhancement.objects.select_for_update().get(pk=e.pk)
            if (
                locked.published_attempt_id
                or locked.attempts.latest("sequence").pk != source.pk
                or BillEnhancement.objects.filter(
                    bill_id=e.bill_id, pk__gt=e.pk
                ).exists()
            ):
                raise CommandError("A newer attempt or publication exists.")
            now, token = timezone.now(), uuid4().hex
            recovered = Attempt.objects.create(
                enhancement=locked,
                credential=source.credential,
                credential_revision=source.credential_revision,
                estimated_input_tokens=source.estimated_input_tokens,
                execution_config=source.execution_config,
                approved_request_fingerprint=source.approved_request_fingerprint,
                reused_result_json=source.reused_result_json,
                sequence=source.sequence + 1,
                status="running",
                available_at=now,
                started_at=now,
                run_token=token,
                lease_expires_at=now + timedelta(minutes=5),
            )
            ok = _finish_enhancement_attempt(
                attempt_id=recovered.pk,
                run_token=token,
                attempt_status="succeeded",
                result_json=output,
                usage=ProviderUsage(0, 0, 0),
                resolved_model=result.resolved_model,
                cached_preflight=plan,
                citation_resolution={"offline_recovery_of": source.pk},
            )
            locked.refresh_from_db()
            if not ok or locked.published_attempt_id != recovered.pk:
                raise CommandError("Publication guards declined recovery.")
            self.stdout.write(
                f"Published {locked.result_completeness} result, attempt {recovered.pk}."
            )
