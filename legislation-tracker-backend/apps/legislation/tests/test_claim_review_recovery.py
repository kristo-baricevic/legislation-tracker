import json
from pathlib import Path

import pytest

from apps.legislation.enhancements import claim_reader

FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures/claim_reader/housing_review.json").read_text()
)


def test_housing_wage_has_one_reader_row_with_both_alternatives():
    f = FIXTURE["wage"]
    claims = [{**c, "anchor": f["evidence"][c["owner"]]} for c in f["claims"]]

    def send(stage, packet):
        assert stage == "consolidate"
        return f["review"]

    rows = claim_reader.consolidate(claims, f["evidence"], send)
    assert len(rows) == 1 and rows[0]["money"]["comparator"] == "higher_of"
    assert set(rows[0]["evidence"]) >= set(claims[2]["evidence"])


@pytest.mark.parametrize(
    "outcome", ["faithful", "material_error", "foreign_citation", "no_decision"]
)
def test_housing_report_conflicting_review_requires_independent_evidence(outcome):
    f = FIXTURE["report"]
    c = f["claims"][0]

    def send(stage, packet):
        if stage == "extract":
            return {"claims": [c]}
        if stage == "repair":
            return None
        if stage == "recheck":
            if outcome == "no_decision":
                return None
            if outcome == "faithful":
                return f["review"]
            d = f["review"]["decisions"][0]
            return {
                "decisions": [
                    {
                        **d,
                        **(
                            {"finding": outcome}
                            if outcome == "material_error"
                            else {"source_ids": [c["owner"], "unrelated"]}
                        ),
                    }
                ]
            }
        return {
            "verdicts": f["votes"],
            "omitted": [],
            "coverage": [{"owner": c["owner"], "status": "complete"}],
        }

    rows, gaps = claim_reader.assess_batch(f["evidence"], [c["owner"]], send)
    uphold = outcome == "faithful"
    assert [r["text"] for r in rows] == ([c["text"]] if uphold else [])
    assert gaps == (set() if uphold else {c["owner"]})
    if uphold:
        assert any("biannual reports" in f["evidence"][r] for r in rows[0]["evidence"])


def test_distinct_money_rules_are_not_merged_even_on_bad_duplicate_verdict():
    from copy import deepcopy

    f = FIXTURE["wage"]
    c = deepcopy(f["claims"][0])
    other = deepcopy(c)
    other["money"]["period"] = "the second fiscal year"
    other["money"]["value"] = "19.00"
    other["text"] = "A different wage applies for the second fiscal year."
    rows = claim_reader.consolidate(
        [c, other], f["evidence"], lambda *args: f["review"]
    )
    assert rows == [c, other]


def test_cleanup_preserves_raw_verified_inventory_for_partial_publication():
    from apps.legislation.enhancements.claim_execution import improves_publication
    from apps.legislation.enhancements.financial_claims import VERSION, fingerprint

    f = FIXTURE["wage"]
    rows = f["claims"]
    aliases = {}
    visible = claim_reader.consolidate(
        rows, f["evidence"], lambda *args: f["review"], duplicate_of=aliases
    )
    assert set(aliases) == {fingerprint(r) for r in rows} - {fingerprint(visible[0])}
    assert set(aliases.values()) == {fingerprint(visible[0])}
    old = {
        "claim_contract": VERSION,
        "claim_inventory": {"accepted": rows, "gaps": ["unrelated"]},
    }
    new = {
        **old,
        "claim_inventory": {**old["claim_inventory"], "duplicate_of": aliases},
    }
    assert improves_publication(old, new)
    assert not improves_publication(new, old)
    new["claim_inventory"]["accepted"] = visible
    assert not improves_publication(old, new)
