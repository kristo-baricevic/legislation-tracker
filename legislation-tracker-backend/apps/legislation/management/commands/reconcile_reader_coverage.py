"""Reconcile reader coverage from local records. Never queues a job or calls a provider."""

import json
from collections import Counter
from copy import deepcopy

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.legislation.enhancements.claim_coverage import (
    legacy_for_attempt,
    reviewed_sources,
)
from apps.legislation.enhancements.claim_execution import validate_saved
from apps.legislation.enhancements.shared import source_compatible
from apps.legislation.models import (
    Bill,
    BillDocument,
    BillEnhancement,
)


class Command(BaseCommand):
    help = "Report unread passages separately from content gaps, without changing reader wording."

    def add_arguments(self, parser):
        parser.add_argument("bill", type=int)
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Store operator coverage metadata on this publication only",
        )
        parser.add_argument(
            "--details", action="store_true", help="Include per-passage dispositions"
        )

    def handle(self, bill, apply, details, **options):
        with transaction.atomic():
            directory = Bill.objects.select_for_update() if apply else Bill.objects
            owner = directory.get(pk=bill)
            if apply:
                list(
                    BillDocument.objects.select_for_update()
                    .filter(bill=owner)
                    .values_list("pk", flat=True)
                )
            qs = (
                BillEnhancement.objects.select_for_update()
                if apply
                else BillEnhancement.objects
            )
            row = (
                qs.filter(
                    bill=owner,
                    published_attempt__isnull=False,
                    result_json__claim_contract="claims-1",
                )
                .order_by("-pk")
                .first()
            )
            if not row or not source_compatible(row, owner):
                raise CommandError("No compatible published claim reader")
            if (
                apply
                and BillEnhancement.objects.filter(
                    bill=owner, status__in=["pending", "running"]
                ).exists()
            ):
                raise CommandError(
                    "An enhancement is active; leave its publication untouched"
                )
            value = deepcopy(validate_saved(row.result_json, row.source_snapshot_json))
            inv = value["claim_inventory"]
            ledger = inv.get("passage_coverage")
            changed = ledger is None
            if changed:
                ledger = legacy_for_attempt(inv, row, row.published_attempt.sequence)
                inv["passage_coverage"] = ledger
                value["source_review"]["reviewed_sources"] = reviewed_sources(
                    [
                        s
                        for s in row.source_snapshot_json
                        if s.get("claim_contract") == "claims-1"
                    ],
                    ledger,
                )
                validate_saved(value, row.source_snapshot_json)
                if apply:
                    row.result_json = value
                    row.save(update_fields=["result_json", "updated_at"])
            report = dict(
                bill=bill,
                publication=row.published_attempt_id,
                written=bool(apply and changed),
                outcomes=Counter(v["status"] for v in ledger.values()),
                approved=len(inv["accepted"]),
                summary_sentences=len(value["summary"]),
                financial_rows=len(value["source_review"]["financial_items"]),
            )
            if details:
                report["passages"] = {
                    k: {"status": v["status"], "reason": v.get("reason", v["status"])}
                    for k, v in ledger.items()
                }
            self.stdout.write(json.dumps(report, sort_keys=True))
