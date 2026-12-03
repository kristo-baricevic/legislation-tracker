"""Feed a real bill to the production scheduler with an always-missing *offline* provider.

Use manage.py shell and supply BILL_ID in the environment. Deliberately sends
no credential, never persists the simulated verdicts and stops at first repair.
This is an ordering check, not a legal accuracy evaluation.
"""

import json
import os
from collections import Counter
from time import monotonic
from types import SimpleNamespace

from apps.legislation.enhancements.claim_coverage import legacy_for_attempt
from apps.legislation.enhancements.claim_execution import execute, inventory
from apps.legislation.enhancements.claim_reader import standalone_marker
from apps.legislation.enhancements.model_selection import (
    planning_for,
    saved_owned_token_target,
)
from apps.legislation.enhancements.providers.base import ProviderResult, ProviderUsage
from apps.legislation.enhancements.source_packet import build_enhancement_preflight
from apps.legislation.models import BillEnhancement


class EndOfFirstPass(Exception):
    pass


class LocalOnly:
    attempt = SimpleNamespace(sequence=1, execution_config={"claim_schedule": 2})

    def __init__(self):
        self.calls = Counter()
        self.reviewed = set()

    def enhance_bill(self, *, request, api_key, **kwargs):
        assert api_key is None
        stage = request.request_envelope["claim_stage"]
        packet = request.request_envelope["source_packet"]
        if stage == "repair":
            raise EndOfFirstPass
        self.calls[stage] += 1
        if stage == "extract":
            output = {"claims": []}
        elif stage == "audit":
            self.reviewed.update(packet["owned"])
            output = {
                "verdicts": [],
                "coverage": [
                    dict(
                        owner=k,
                        status="missing",
                        explained_by=[],
                        remaining_rules=["Simulated missing rule"],
                    )
                    for k in packet["owned"]
                ],
            }
        else:
            raise AssertionError(stage)
        return ProviderResult(output, ProviderUsage(0, 0, 0), "offline", "offline")


def main():
    t = monotonic()
    row = BillEnhancement.objects.filter(
        bill_id=int(os.environ["BILL_ID"]),
        result_json__claim_contract="claims-1",
        published_attempt__isnull=False,
    ).latest("pk")
    with planning_for(
        (row.provider, row.requested_model),
        owned_target=saved_owned_token_target(row.published_attempt),
    ):
        p = build_enhancement_preflight(row.bill, reuse_publication=False)
        assert (
            p.source_fingerprint == row.source_fingerprint
        ), "Source changed; do not compare revisions"
        evidence = inventory(
            [s for s in p.source_snapshot if s.get("claim_contract") == "claims-1"]
        )
        ledger = legacy_for_attempt(
            row.result_json["claim_inventory"], row, row.published_attempt.sequence
        )
        unread = {k for k, v in ledger.items() if v["status"] == "unread"}
        model = LocalOnly()
        try:
            execute(p, model, None, lambda *_: None)
        except EndOfFirstPass:
            pass
        excluded = {k for k, v in evidence.items() if standalone_marker(v)}
        assert (
            model.reviewed | excluded == evidence.keys()
        ), "Repair attempted before all substantive passages were reviewed"
        print(
            json.dumps(
                dict(
                    bill=row.bill_id,
                    batches=len(p.reader_batches),
                    total=len(evidence),
                    reviewed_before_repair=len(model.reviewed),
                    structural=len(excluded),
                    previous_unread=len(unread),
                    previous_unread_now_reviewed=len(unread & model.reviewed),
                    simulated_calls=dict(model.calls),
                    elapsed_seconds=round(monotonic() - t, 1),
                    paid_calls=0,
                )
            )
        )


main()
