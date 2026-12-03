import copy

import pytest
from jsonschema import ValidationError

from apps.legislation.enhancements.diagnostics import validation_diagnostic
from apps.legislation.enhancements.reader_discovery import resolve_discovery

# S. 5284, bill 15621: these are expedited-review criteria, not spending.
PASSAGE = """(3) Expedited review.—The Secretary shall ensure a timely review of applications submitted by eligible entities that own or manage public housing in a congressional district—
(A) with an aggregate total of not less than 5,000 public housing residents;
(B) in which—
(i) not less than 40 percent of the residents are not less than 62 years old;
(ii) not less than 25 percent of the residents are disabled; or
(iii) not less than 5 percent of all heads of household are not more than 24 years old; or
(C) with an average household income of less than $40,000."""


@pytest.mark.parametrize(
    "suffix, required",
    [
        ("", False),
        (" Applicants must pay a fee of $100.", True),
        (" The Secretary shall reserve 5 percent of grant funds.", True),
        (" Grants shall be $40,000 per recipient.", True),
        (" Participants receive guaranteed income of at least $40,000.", True),
    ],
)
def test_income_threshold_does_not_hide_real_funding(suffix, required):
    from apps.legislation.enhancements.reader_integrity import requires_financial_item

    assert requires_financial_item(PASSAGE + suffix) is required


@pytest.mark.parametrize("classification", ["not_financial", "financial"])
def test_money_coverage_repair_identifies_passage_and_revalidates_both_outcomes(
    classification,
):
    from apps.legislation.enhancements.reader_discovery import financial_repair_context

    text = (
        PASSAGE
        if classification == "not_financial"
        else "The Secretary shall reserve 5 percent of grant funds for training."
    )
    source = {
        "source_ref": "src_0083",
        "quoted_text": text,
        "start_char": 0,
        "end_char": len(text),
        "document_id": 18407,
        "review_quote_ids": ["p0001"],
        "policy_review": True,
    }
    quote = {"source_ref": "src_0083", "quote_id": "p0001"}
    output = {
        "financial_items": [],
        "additional_changes": [],
        "money_checks": {"src_0083:p0001": "financial"},
        "policy_checks": {"src_0083:p0001": "explained"},
        "policy_changes": [
            {
                "title": "Review applications",
                "text": "The Secretary must review qualifying applications promptly.",
                "source_quotes": [quote],
            }
        ],
    }
    with pytest.raises(ValidationError) as failure:
        resolve_discovery(output, [source])
    detail = validation_diagnostic(failure.value)
    assert detail["financial_coverage_gaps"] == ["src_0083:p0001"]
    context = financial_repair_context([source], detail)
    assert context["passages"] == [
        {
            "source_ref": "src_0083",
            "quote_id": "p0001",
            "text": text,
            "financial_required": classification == "financial",
        }
    ]
    repaired = copy.deepcopy(output)
    repaired["money_checks"]["src_0083:p0001"] = classification
    if classification == "financial":
        repaired["financial_items"] = [
            {
                "label": "Training",
                "amount_display": "5%",
                "text": text,
                "fiscal_years": [],
                "source_quotes": [quote],
            }
        ]
    result = resolve_discovery(repaired, [source])
    assert len(result["financial_items"]) == (classification == "financial")
    # A classification repair must not silently drop the underlying policy.
    repaired["policy_changes"] = []
    with pytest.raises(ValidationError):
        resolve_discovery(repaired, [source])


def test_project_cost_threshold_is_required_in_repair_and_validation():
    from apps.legislation.enhancements.reader_discovery import financial_repair_context

    text = "With respect to a project that costs not less than $25,000,000, consent to a project labor agreement."
    source = {
        "source_ref": "src_0082",
        "quoted_text": text,
        "review_quote_ids": ["p0001"],
        "policy_review": True,
    }
    quote = {"source_ref": "src_0082", "quote_id": "p0001"}
    context = financial_repair_context([source], {})
    assert context["passages"][0]["financial_required"] is True
    output = {
        "financial_items": [
            {
                "label": "Project labor agreement threshold",
                "amount_display": "At least $25 million",
                "text": text,
                "fiscal_years": [],
                "source_quotes": [quote],
            }
        ],
        "additional_changes": [],
        "money_checks": {"src_0082:p0001": "financial"},
        "policy_checks": {"src_0082:p0001": "explained"},
        "policy_changes": [
            {"title": "Labor agreements", "text": text, "source_quotes": [quote]}
        ],
    }
    assert resolve_discovery(output, [source])["financial_items"]
    output["money_checks"]["src_0082:p0001"] = "not_financial"
    with pytest.raises(ValidationError):
        resolve_discovery(output, [source])
