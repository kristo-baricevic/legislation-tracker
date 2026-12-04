from decimal import Decimal

import pytest

from apps.legislation.enhancements.funding_roles import funding_decisions
from apps.legislation.enhancements.reader_integrity import validate_numbers


@pytest.mark.parametrize(
    "claim",
    [
        "Appropriates sums as may be necessary for each fiscal year from 2027 through 2037.",
        "Appropriates $1 billion for administrative costs, including technical assistance to grant applicants.",
        "The bill appropriates funding to address the public housing capital backlog, support this section in fiscal years 2027 through 2037, and cover administration and applicant technical assistance.",
    ],
)
def test_funding_list_keeps_unspecified_annual_amount_separate_from_admin_total(claim):
    source = (
        "Out of funds in the Treasury not otherwise appropriated, there are appropriated to carry out this section—"
        "(1) such sums as necessary to address the existing public housing capital backlog; "
        "(2) such sums as may be necessary for each of fiscal years 2027 through 2037; and "
        "(3) $1,000,000,000, to remain available until expended, for administrative costs relating to carrying out this section, including providing technical assistance to grant applicants."
    )
    validate_numbers({"text": claim, "source_quotes": [{"quote": source}]}, path=[])
    from jsonschema import ValidationError

    for wrong in (
        "Appropriates $1 billion annually for administrative costs.",
        "Appropriates sums as necessary for each fiscal year from 2027 through 2038.",
        "Appropriates $1 billion for construction costs.",
    ):
        with pytest.raises(ValidationError):
            validate_numbers(
                {"text": wrong, "source_quotes": [{"quote": source}]}, path=[]
            )


def test_stipend_ceiling_preserves_not_exceed_comparator():
    source = (
        "Public housing agencies may provide stipends to resident council officers "
        "who serve as volunteers in their public housing projects, which shall—\n"
        "(A) not exceed $1,000 per month per officer;\n"
        "(B) not be required for officers for whom receiving the stipend would affect "
        "other income-calculated benefits; and\n"
        "(C) be decided locally by the resident council and the public housing agency."
    )
    item = {
        "amount_display": "Up to $1,000 per month per officer",
        "text": "",
        "source_quotes": [{"quote": source}],
    }
    validate_numbers(item, path=[])
    from jsonschema import ValidationError

    with pytest.raises(ValidationError):
        validate_numbers(
            {**item, "amount_display": "At least $1,000 per month per officer"}, path=[]
        )


def test_list_authority_stops_at_independent_statement():
    rules = funding_decisions(
        [
            "There are appropriated—(1) $10 for grants; "
            "the estimated cost is $20; (2) $30 for research."
        ]
    )
    assert [r.authority for r in rules] == [
        "appropriated",
        "nonoperative",
        "nonoperative",
    ]


def test_list_inherits_parent_condition_and_keeps_distinct_purposes():
    source = (
        "If Congress approves, there are appropriated—(1) $10 for grants; "
        "and (2) $20 for research."
    )
    rules = funding_decisions([source])
    assert len(rules) == 2
    assert rules[0].prerequisites == rules[1].prerequisites
    assert rules[1].prerequisites
    assert rules[0].purpose == "grants"
    assert rules[1].purpose == "research"
    from jsonschema import ValidationError

    with pytest.raises(ValidationError):
        validate_numbers(
            {
                "text": "Appropriates $20 for research.",
                "source_quotes": [{"quote": source}],
            },
            path=[],
        )


@pytest.mark.parametrize(
    "governing,authority",
    [
        ("there are appropriated", "appropriated"),
        ("there are authorized to be appropriated", "authorization"),
        ("no funds are appropriated", "nonoperative"),
    ],
)
def test_numbered_funding_list_keeps_parent_authority_not_sibling_years(
    governing, authority
):
    source = (
        f"(k) Funding.—Out of funds in the Treasury not otherwise appropriated, {governing} to carry out this section—\n"
        "(1) such sums as necessary to address the existing public housing capital backlog at the Department of Housing and Urban Development;\n"
        "(2) such sums as may be necessary for each of fiscal years 2027 through 2037; and\n"
        "(3) $1,000,000,000, to remain available until expended, for administrative costs relating to carrying out this section, including providing technical assistance to grant applicants.\n"
        "The estimated cost of another project is $20."
    )
    rules = funding_decisions([source])
    billion = [r for r in rules if r.amount == Decimal("1000000000")]
    assert len(billion) == 1
    assert billion[0].authority == authority
    assert billion[0].timing == ()
    assert (
        next(r for r in rules if r.amount == Decimal("20")).authority == "nonoperative"
    )
    item = {
        "text": "Appropriates $1 billion for administrative costs of carrying out this section, including technical assistance to grant applicants; the funds remain available until expended.",
        "source_quotes": [{"quote": source}],
    }
    if authority == "appropriated":
        validate_numbers(item, path=["financial_items"])
    else:
        from jsonschema import ValidationError

        with pytest.raises(ValidationError):
            validate_numbers(item, path=["financial_items"])
