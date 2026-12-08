import pytest

from apps.legislation.enhancements.providers.e2e import E2EEnhancementProvider
from apps.legislation.enhancements.reader_batches import execute_reader_batches
from apps.legislation.enhancements.schema import validate_enhancement_output
from apps.legislation.enhancements.source_packet import build_enhancement_preflight
from apps.legislation.models import Bill, BillDocument


@pytest.mark.django_db
@pytest.mark.parametrize(
    "text",
    [
        "SEC. 1. GRANTS\nThe Secretary shall award $100 in grants to rural hospitals.",
        "SEC. 1. Grants.\nThe Secretary shall award $100 in grants to rural hospitals. "
        + "Additional program terms. " * 20,
    ],
)
def test_e2e_provider_output_passes_the_worker_schema(text, settings):
    settings.LLM_ENHANCEMENT_PROVIDER = "e2e"
    settings.LLM_ENHANCEMENT_MODEL = "e2e-model"
    bill = Bill.objects.create(
        jurisdiction="federal",
        session=119,
        bill_number="HR E2E TEST",
        title="E2E Test",
        status="introduced",
    )
    BillDocument.objects.create(
        bill=bill,
        version_label="IH",
        is_active_version=True,
        extracted_text=text,
        content_hash="e2e-test",
    )
    preflight = build_enhancement_preflight(bill)
    result = execute_reader_batches(
        preflight, E2EEnhancementProvider(), "e2e-test-key", lambda *_: None
    )
    output = validate_enhancement_output(
        result.output, preflight.source_snapshot, expected_version="1.4"
    )
    assert output["claim_contract"] == "claims-1"
    assert output["summary"][0]["text"] == "Rural hospitals would receive $100 in grants."
    assert output["source_review"]["financial_items"][0]["amount_display"] == "$100"
