"""A summary may omit the dollar figure while still asserting a funding decision."""

from hashlib import sha256

import pytest
from jsonschema import ValidationError

from apps.legislation.enhancements.reader_citations import resolve_reader_citations


def _check_funding_statement(evidence, statement, valid):
    source = {
        "source_ref": "src_0001",
        "quoted_text": evidence,
        "text_sha256": sha256(evidence.encode()).hexdigest(),
    }
    output = {
        "schema_version": "1.4",
        "explanations": [],
        "summary": [
            {
                "text": statement,
                "source_quotes": [{"source_ref": "src_0001", "quote_id": "p0001"}],
            }
        ],
    }
    if valid:
        assert (
            resolve_reader_citations(output, [], [source])["summary"][0][
                "source_quotes"
            ][0]["quote"]
            == evidence
        )
    else:
        with pytest.raises(ValidationError) as error:
            resolve_reader_citations(output, [], [source])
        assert error.value.validator == "reader_amount_conflict"


@pytest.mark.parametrize(
    "source,statement,valid",
    [
        (
            "There is authorized to be appropriated $100 for grants.",
            "The bill appropriates funds for grants.",
            False,
        ),
        (
            "There is authorized to be appropriated $100 for grants.",
            "The bill provides funding for grants.",
            False,
        ),
        (
            "There is appropriated $100 for grants.",
            "The Secretary must spend the funds for grants.",
            False,
        ),
        (
            "There is appropriated $100 for grants.",
            "The bill appropriates funds for grants.",
            True,
        ),
        (
            "There is authorized to be appropriated $100 for grants.",
            "The bill authorizes funding for grants.",
            True,
        ),
        (
            "The Secretary shall spend $100 for grants.",
            "The Secretary must spend the funds for grants.",
            True,
        ),
        (
            "There is authorized to be appropriated $100 for grants. There is appropriated $100 for salaries.",
            "The bill provides funds for grants.",
            False,
        ),
        (
            "The bill appropriates funds for grants. The filing fee is $100.",
            "The bill provides funds for grants.",
            True,
        ),
        (
            "The bill authorizes funding for grants. The filing fee is $100.",
            "The Secretary must spend funds for grants.",
            False,
        ),
        (
            "There is appropriated $100 for grants only if the governor approves.",
            "The bill appropriates funds for grants.",
            False,
        ),
        (
            "The bill authorizes funding for grants. The filing fee is $100.",
            "The bill authorizes funding for grants.",
            True,
        ),
        (
            "There is authorized to be appropriated funding for grants. The filing fee is $100.",
            "The bill authorizes funding for grants.",
            True,
        ),
        (
            "There is appropriated funding for grants. The filing fee is $100.",
            "The bill provides funds for grants.",
            True,
        ),
    ],
)
def test_funding_language_without_a_dollar_figure(source, statement, valid):
    _check_funding_statement(source, statement, valid)


@pytest.mark.parametrize("amount", ["100 dollars", "USD 100", "100 USD"])
@pytest.mark.parametrize("bound,valid", [("up to", True), ("exactly", False)])
def test_spelled_currency_preserves_amount_and_comparator(amount, bound, valid):
    source = "There is appropriated not more than $100 for grants."
    statement = f"The bill appropriates {bound} {amount} for grants."
    _check_funding_statement(source, statement, valid)


@pytest.mark.parametrize(
    "source_verb,valid",
    [("appropriated", True), ("authorized to be appropriated", False)],
)
@pytest.mark.parametrize("object_phrase", ["a $100 payment", "a total of $100"])
def test_provided_payment_needs_funding_authority(source_verb, valid, object_phrase):
    _check_funding_statement(
        f"There is {source_verb} $100 for grants.",
        f"The bill provides {object_phrase} for grants.",
        valid,
    )
