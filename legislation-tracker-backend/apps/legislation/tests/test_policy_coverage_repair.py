import pytest
from jsonschema import ValidationError

from apps.legislation.enhancements.diagnostics import (
    provider_validation_diagnostic,
    validation_diagnostic,
)
from apps.legislation.enhancements.reader_discovery import resolve_discovery


def test_missing_policy_reports_exact_passage_and_repairs_only_owned_evidence():
    from apps.legislation.enhancements.reader_discovery import policy_repair_context

    text = "The Secretary of Labor shall make technical assistance available to eligible entities applying for grants under this paragraph."
    source = {
        "source_ref": "src_0080",
        "quoted_text": text,
        "policy_review": True,
        "review_quote_ids": ["p0001"],
    }
    output = {
        "financial_items": [],
        "additional_changes": [],
        "money_checks": {},
        "policy_checks": {"src_0080:p0001": "explained"},
        "policy_changes": [],
    }
    with pytest.raises(ValidationError) as caught:
        resolve_discovery(output, [source])
    detail = validation_diagnostic(caught.value)
    assert detail["policy_coverage_gaps"] == ["src_0080:p0001"]
    from apps.legislation.enhancements.providers.base import ProviderError

    public = provider_validation_diagnostic(
        ProviderError(
            "invalid_output",
            validation_code=detail["code"],
            validation_detail={
                **detail,
                "policy_coverage_gaps": ["src_0080:p0001", "private model text"],
            },
        )
    )
    assert public["policy_coverage_gaps"] == ["src_0080:p0001"]
    context = policy_repair_context([source], detail)
    assert context["passages"] == [
        {"source_ref": "src_0080", "quote_id": "p0001", "text": text}
    ]
    output["policy_changes"] = [
        {
            "title": "Application help",
            "text": "The Labor Department must offer technical help to grant applicants.",
            "source_quotes": [{"source_ref": "src_0080", "quote_id": "p0001"}],
        }
    ]
    assert resolve_discovery(output, [source])["policy_changes"]
    assert (
        policy_repair_context([{**source, "review_quote_ids": []}], detail)["passages"]
        == []
    )
