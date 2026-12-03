import pytest
from jsonschema import ValidationError

from apps.legislation.enhancements.reader_integrity import validate_numbers

SOURCE = """(VII) the establishment or improvement, and painting, of community centers and other shared community spaces, the personnel of which shall earn the higher of—
(aa) the local prevailing wage; or
(bb) a wage of $17 per hour;
"""


@pytest.mark.parametrize(
    "text",
    [
        "Personnel at established or improved community centers and other shared spaces must be paid the higher of the local prevailing wage or $17 per hour.",
        "Staff must earn at least the local prevailing wage or $17 an hour, whichever is higher.",
    ],
)
def test_numbered_wage_alternatives_preserve_governing_payment_rule(text):
    validate_numbers({"text": text, "source_quotes": [{"quote": SOURCE}]}, path=[])


@pytest.mark.parametrize(
    "text",
    [
        "Staff must be paid $17 per hour.",
        "Staff must be paid the lower of the local prevailing wage or $17 per hour.",
        "Staff must be paid the higher of the local prevailing wage or $18 per hour.",
    ],
)
def test_wage_comparison_does_not_accept_changed_alternative_or_amount(text):
    with pytest.raises(ValidationError):
        validate_numbers({"text": text, "source_quotes": [{"quote": SOURCE}]}, path=[])
