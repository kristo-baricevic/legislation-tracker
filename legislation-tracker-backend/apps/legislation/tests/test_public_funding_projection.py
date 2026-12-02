"""A citation may cover an entire short bill. It is separate from reader prose."""

from types import SimpleNamespace

import pytest

from apps.legislation.enhancements.serializers import _expanded_result


@pytest.mark.parametrize("version", ["1.1", "1.3", "1.4"])
@pytest.mark.parametrize("preview", [False, True])
def test_shared_whole_bill_citation_preserves_each_summary_paragraph(version, preview):
    study = "The Secretary shall seek an arrangement to study maternal morbidity."
    authorization = "There is authorized to be appropriated $15,000,000 for each of fiscal years 2027 through 2029."
    source = f"SEC. 1. Protect Moms From Domestic Violence Act.\nSEC. 2. Study.\n{study}\nSEC. 3. Grants.\n{authorization}"
    paragraphs = [
        "The bill calls for a maternal health study and grants to eligible organizations.",
        "The bill authorizes $15 million annually for grants during fiscal years 2027 through 2029.",
    ]
    key = "summary" if version == "1.4" else "overview"
    rows = [
        {"text": text, "source_quotes": [{"source_ref": "s", "quote": quote}]}
        for text, quote in zip(paragraphs, [study, authorization])
    ]
    saved = SimpleNamespace(
        result_json={"schema_version": version, key: rows, "explanations": []},
        source_snapshot_json=[{"source_ref": "s", "quoted_text": source}],
        source_manifest_json=dict.fromkeys(
            ["document_id", "document_content_hash", "contract_id", "contract_hash"]
        ),
    )
    public = _expanded_result(saved, preview_only=preview)[key]
    assert [item["text"] for item in public] == paragraphs
    assert [item["cited_sources"][0]["quoted_text"] for item in public] == [
        study,
        authorization,
    ]
