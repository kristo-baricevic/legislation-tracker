# Shared pytest fixtures are intentionally imported and injected by name.
# ruff: noqa: F401, F811
import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.utils import timezone

from apps.legislation.models import BillEnhancementDiagnostic, BillEnhancementStep
from apps.legislation.tests.test_enhancement_service import (
    enhancement_owner,
    enhancement_settings,
    source_bill,
)  # noqa: F401
from apps.legislation.tests.test_enhancement_tasks import _pending_attempt


@pytest.mark.django_db
@pytest.mark.parametrize(
    "case",
    [
        "valid",
        "invalid",
        "different_request",
        "expired",
        "other_owner",
        "truncated",
        "different_pinned_model",
    ],
)
def test_retained_response_revalidates_exact_private_request(
    case, source_bill, enhancement_owner, enhancement_settings
):
    from apps.legislation.enhancements.reader_steps import _retained_response

    with enhancement_settings:
        attempt = _pending_attempt(enhancement_owner, source_bill)
    source = {
        "source_ref": "src_0001",
        "quoted_text": "The Secretary shall publish a report.",
        "policy_review": True,
    }
    envelope = {
        "source_review": True,
        "instructions": "Explain the bill.",
        "bill": {"id": source_bill.pk},
        "source_packet": {"sources": [source]},
    }
    output = {
        "financial_items": [],
        "additional_changes": [],
        "money_checks": {},
        "policy_checks": {"src_0001:p0001": "explained"},
        "policy_changes": [
            {
                "title": "Publish a report",
                "text": "The Secretary must publish a report.",
                "source_quotes": [{"source_ref": "src_0001", "quote_id": "p0001"}],
            }
        ],
    }
    if case == "invalid":
        output["policy_changes"][0][
            "text"
        ] = "The Secretary must spend $900 on a report."
    step = BillEnhancementStep.objects.create(
        attempt=attempt,
        step_index=1,
        stage="reader",
        request_fingerprint="a" * 64,
        status="failed",
        diagnostics={"logical_fingerprint": "a" * 64},
        response_id="saved-response",
    )
    packet = (
        {"sources": []} if case == "different_request" else envelope["source_packet"]
    )
    BillEnhancementDiagnostic.objects.create(
        owner=enhancement_owner,
        step=step,
        expires_at=timezone.now() + timedelta(days=-1 if case == "expired" else 1),
        payload={
            "messages": [
                {
                    "instructions": envelope["instructions"],
                    "input": {"bill": envelope["bill"], "source_packet": packet},
                }
            ],
            "visible_output": json.dumps(output),
            "model": "test-model",
            "finish_reason": "length" if case == "truncated" else "completed",
        },
    )
    result = _retained_response(
        SimpleNamespace(
            request_envelope=envelope,
            source_snapshot=[source],
            provider="openrouter",
            requested_model=(
                "different-model" if case == "different_pinned_model" else "test-model"
            ),
        ),
        "a" * 64,
        enhancement_owner.pk + (1 if case == "other_owner" else 0),
    )
    if case == "valid":
        assert result.output == output
        assert result.usage.total_tokens == 0
    else:
        assert result is None
