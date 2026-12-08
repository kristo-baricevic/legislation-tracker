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


def test_consolidate_allows_comprehensive_claim_to_subsume_narrower_subclaims():
    from apps.legislation.enhancements.claim_execution import project
    from apps.legislation.enhancements.financial_claims import fingerprint

    evidence = {
        "src_0001:p0001.1": "(a) Carbon credit applies to solid carbon capture facilities.",
        "src_0001:p0001.2": "(b) A solid carbon capture facility captures carbon in solid form.",
        "src_0001:p0001.3": "(c) Effective after enactment.",
    }
    full = {
        "owner": "src_0001:p0001.1",
        "anchor": evidence["src_0001:p0001.1"],
        "title": "Expand carbon capture tax credit",
        "text": "Solid carbon capture facilities that capture carbon in solid form qualify for the credit after enactment.",
        "evidence": ["src_0001:p0001.1", "src_0001:p0001.2", "src_0001:p0001.3"],
        "money": None,
        "actor": None,
        "recipient": None,
        "modality": "stated",
        "conditions": [],
        "exceptions": [],
    }
    definition = {
        **full,
        "owner": "src_0001:p0001.2",
        "anchor": evidence["src_0001:p0001.2"],
        "title": "Define solid carbon capture facility",
        "text": "A solid carbon capture facility captures carbon in solid form.",
        "evidence": ["src_0001:p0001.2"],
    }
    effective = {
        **full,
        "owner": "src_0001:p0001.3",
        "anchor": evidence["src_0001:p0001.3"],
        "title": "Effective date",
        "text": "The change applies after enactment.",
        "evidence": ["src_0001:p0001.3"],
    }
    seen_packets = []

    def send(stage, packet):
        assert stage == "consolidate"
        seen_packets.append(packet)
        keep_id = next(
            cid
            for cid, c in packet["candidates"].items()
            if c["owner"] == "src_0001:p0001.1"
        )
        return {
            "duplicates": [
                {"repeat": cid, "keep": keep_id}
                for cid in packet["candidates"]
                if cid != keep_id
            ]
        }

    aliases = {}
    rows = claim_reader.consolidate(
        [full, definition, effective], evidence, send, duplicate_of=aliases
    )
    assert len(seen_packets) == 1
    assert [r["owner"] for r in rows] == ["src_0001:p0001.1"]
    assert set(aliases) == {fingerprint(definition), fingerprint(effective)}
    assert set(aliases.values()) == {fingerprint(full)}

    # Verify project() accepts the directed subsumption aliases in duplicate_of.
    text = "\n".join(evidence.values())
    sources = [
        {
            "source_ref": "src_0001",
            "claim_contract": "claims-1",
            "quoted_text": text,
            "citation_passages": [{"quote_id": "p0001", "text": text}],
        }
    ]
    projected = project(
        sources,
        [full, definition, effective],
        [],
        list(evidence),
        duplicate_of=aliases,
    )
    assert len(projected["source_review"]["policy_changes"]) == 1


def test_money_range_badge_and_new_kinds_are_validated():
    from apps.legislation.enhancements.financial_claims import (
        mechanically_supported,
        money_badge,
    )

    evidence = {
        "src_0001:p0001.1": "A state housing finance agency's first grant shall be not less than $100,000,000 and not more than $200,000,000.",
    }
    money = {
        "kind": "grant",
        "value": "100000000",
        "measure": "USD",
        "comparator": "between",
        "benchmark": "200000000",
        "base": None,
        "unit": None,
        "period": None,
        "recurrence": None,
        "purpose": "first housing grant",
    }
    claim = {
        "owner": "src_0001:p0001.1",
        "anchor": evidence["src_0001:p0001.1"],
        "evidence": ["src_0001:p0001.1"],
        "title": "First grant range",
        "text": "A state housing finance agency's first grant is between $100,000,000 and $200,000,000.",
        "money": money,
        "actor": None,
        "recipient": None,
        "modality": "required",
        "conditions": [],
        "exceptions": [],
    }
    assert money_badge(money) == "$100,000,000–$200,000,000"
    assert mechanically_supported(claim, evidence, evidence)
    bad = {**claim, "money": {**money, "benchmark": "999000000"}}
    assert not mechanically_supported(bad, evidence, evidence)
    credit = {**money, "kind": "tax_credit", "comparator": "exact", "benchmark": None}
    assert money_badge(credit) == "$100,000,000"
