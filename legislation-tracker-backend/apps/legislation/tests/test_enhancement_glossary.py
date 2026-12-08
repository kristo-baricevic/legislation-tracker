import hashlib
from types import SimpleNamespace

import pytest
from jsonschema import ValidationError

from apps.legislation.enhancements.schema import validate_enhancement_output
from apps.legislation.enhancements.serializers import _expanded_result


def packet():
    text = "Commission means the Equal Employment Opportunity Commission. Secretary means the Secretary of Labor."
    return [
        {
            "source_ref": "src_0001",
            "quoted_text": text,
            "text_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "start_char": 0,
            "end_char": len(text),
            "glossary_targets": [
                {
                    "definition_id": "definition-1",
                    "contract_id": 10,
                    "term": "Commission",
                    "definition": "the Equal Employment Opportunity Commission",
                    "scope": [],
                    "start_char": 0,
                    "end_char": 61,
                }
            ],
        }
    ]


def output():
    return {
        "schema_version": "1.3",
        "overview": [],
        "key_impacts": [],
        "obligations": [],
        "funding_and_timing": [],
        "uncertain_language": [],
        "glossary": [
            {
                "definition_id": "definition-1",
                "text": "The Equal Employment Opportunity Commission.",
                "source_refs": ["src_0001"],
                "source_quotes": [
                    {
                        "source_ref": "src_0001",
                        "quote": "Commission means the Equal Employment Opportunity Commission.",
                    }
                ],
            }
        ],
    }


def test_glossary_accepts_an_exact_scoped_definition_citation():
    assert (
        validate_enhancement_output(output(), packet())["glossary"][0]["definition_id"]
        == "definition-1"
    )


def test_glossary_rejects_unknown_definition_and_neighboring_citation():
    wrong_id = output()
    wrong_id["glossary"][0]["definition_id"] = "definition-2"
    with pytest.raises(ValidationError):
        validate_enhancement_output(wrong_id, packet())
    neighbor = output()
    neighbor["glossary"][0]["source_quotes"][0][
        "quote"
    ] = "Secretary means the Secretary of Labor."
    with pytest.raises(ValidationError):
        validate_enhancement_output(neighbor, packet())


def test_legacy_analysis_without_glossary_remains_readable():
    old = output()
    old["schema_version"] = "1.2"
    del old["glossary"]
    assert validate_enhancement_output(old, packet()) == old


def test_serialization_binds_server_owned_definition_identity():
    expanded = _expanded_result(
        SimpleNamespace(result_json=output(), source_snapshot_json=packet())
    )
    term = expanded["glossary"][0]
    assert (term["contract_id"], term["term"]) == (10, "Commission")
    assert term["cited_sources"][0]["start_char"] == 0
    assert term["cited_sources"][0]["end_char"] == 61


def test_duplicate_glossary_targets_are_rejected():
    duplicate = output()
    duplicate["glossary"] *= 2
    with pytest.raises(ValidationError):
        validate_enhancement_output(duplicate, packet())


def test_combined_batches_can_exceed_the_single_response_item_limit():
    import copy

    sources, combined = packet(), output()
    target, item = sources[0]["glossary_targets"][0], combined["glossary"][0]
    sources[0]["glossary_targets"] = [
        {**copy.deepcopy(target), "definition_id": f"d{i}"} for i in range(70)
    ]
    combined["glossary"] = [
        {**copy.deepcopy(item), "definition_id": f"d{i}"} for i in range(70)
    ]
    assert (
        len(
            validate_enhancement_output(combined, sources, aggregate_glossary=True)[
                "glossary"
            ]
        )
        == 70
    )
    with pytest.raises(ValidationError):
        validate_enhancement_output(combined, sources)
