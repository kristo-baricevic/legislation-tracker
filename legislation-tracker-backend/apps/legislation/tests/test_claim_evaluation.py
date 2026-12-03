from apps.legislation.evaluation.claim_gate import HOLDOUTS, paired_gate
from apps.legislation.evaluation.reader_quality import ai_items


def test_no_candidate_or_human_review_is_not_a_passing_release():
    report = paired_gate({})
    assert not report["passed"]
    assert [r["bill"] for r in report["results"]] == list(HOLDOUTS)
    assert all(
        r["reasons"] and r["pipelines"]["candidate"]["calls"] is None
        for r in report["results"]
    )


def test_evaluator_scores_reader_visible_facts_not_internal_gaps_or_audit_notes():
    q = {"source_ref": "s", "quote": "14 cents"}
    output = {
        "schema_version": "1.4",
        "summary": [],
        "source_review": {
            "financial_items": [{"text": "14 cents per mile", "source_quotes": [q]}]
        },
        "coverage_gaps": [{"source_quotes": [{"quote": "Wrong $9."}]}],
        "claim_inventory": {"disputed": "Invented $10."},
    }
    (item,) = ai_items(output)
    assert item["category"] == "financial" and item["source_refs"] == ["s"]
    assert item["text"] == "14 cents per mile"
