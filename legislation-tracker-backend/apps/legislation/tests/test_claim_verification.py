"""Orchestration and mechanical checks; simulated verdicts do not measure auditor accuracy."""

import pytest

from apps.legislation.enhancements.claim_execution import (
    improves_publication,
    verified_summary,
)
from apps.legislation.enhancements.claim_reader import assess_batch
from apps.legislation.enhancements.financial_claims import usd_values


@pytest.mark.parametrize(
    ("source", "valid", "invalid"),
    [
        (
            "Pay the higher of the prevailing wage or $17 per hour.",
            "Staff earn whichever wage is higher.",
            "Staff earn whichever wage is lower.",
        ),
        (
            "The wage shall be $17 per hour.",
            "Workers earn $17 an hour.",
            "Workers earn $17 a day.",
        ),
        (
            "For projects costing at least $25 million, an agreement is required.",
            "The rule starts at $25 million.",
            "The agency must pay $25 million.",
        ),
        (
            "Reserve 20 percent of the remaining funds.",
            "Set aside 20% of what remains.",
            "Set aside 20% of the original total.",
        ),
        (
            "Authorize such sums each year. Separately appropriate $1 billion for administration.",
            "Administration gets $1 billion.",
            "Administration gets $1 billion each year.",
        ),
        (
            "No fee is due except for late applications.",
            "Only late applications can incur a fee.",
            "Applicants never owe a fee.",
        ),
    ],
)
def test_disputed_relationship_never_published(source, valid, invalid):
    evidence = {"x": source, "y": "The city must report."}

    def claim(owner, text):
        return dict(
            owner=owner,
            anchor=evidence[owner],
            text=text,
            title="Requirement",
            evidence=[owner],
            money=None,
            actor=None,
            recipient=None,
            modality="stated",
            conditions=[],
            exceptions=[],
        )

    def provider(stage, packet):
        if stage == "extract":
            return {"claims": [claim("x", invalid), claim("y", evidence["y"])]}
        if stage == "repair":
            assert packet["owned"] == ["x"]
            assert packet["disputed"][0]["text"] == invalid
            return {"claims": [claim("x", valid)]}
        return {
            "coverage": [dict(owner=x, status="complete") for x in packet["owned"]],
            "verdicts": [
                dict(
                    id=k,
                    status="contradicted" if c["text"] == invalid else "supported",
                    evidence=c["evidence"],
                    field="relationship",
                )
                for k, c in packet["candidates"].items()
            ],
            "omitted": [],
        }

    rows, gaps = assess_batch(evidence, evidence, provider)
    assert not gaps
    assert {r["text"] for r in rows} == {valid, evidence["y"]}


def test_adjacent_summary_citations_merge_only_across_source_whitespace():
    from apps.legislation.enhancements.serializers import summary_ranges

    text = "First.\n Second. Not cited. Last."

    def source(q):
        i = text.index(q)
        return dict(
            source_ref="p", quoted_text=q, start_char=100 + i, end_char=100 + i + len(q)
        )

    rows = summary_ranges(
        [source("First."), source("Second."), source("Last.")],
        {"p": {"quoted_text": text, "start_char": 100}},
    )
    assert [(r["quoted_text"], r["start_char"], r["end_char"]) for r in rows] == [
        ("First.\n Second.", 100, 115),
        ("Last.", 127, 132),
    ]


def test_missing_receipt_is_not_a_reviewed_empty_passage():
    def provider(stage, packet):
        if stage == "audit":
            return {"coverage": [], "omitted": [], "verdicts": []}
        return {"claims": []}

    assert assess_batch({"x": "Fund clinics."}, ["x"], provider) == ([], {"x"})


def test_standalone_list_labels_are_not_missing_provisions():
    evidence = {"a": "(A)", "b": "(ii)", "c": "(1) Employers must keep records."}

    def provider(stage, packet):
        if stage == "audit":
            return {"coverage": [], "omitted": [], "verdicts": []}
        return {"claims": []}

    assert assess_batch(evidence, evidence, provider) == ([], {"c"})


def test_partial_paid_leave_summary_cites_only_the_supporting_clause():
    from apps.legislation.enhancements.claim_execution import project, validate_saved
    from apps.legislation.enhancements.financial_claims import VERSION, fingerprint

    text = "An employee earns paid leave.\n(A) Pay continues during leave.\n(B) Employers must keep records."
    sources = [
        {"source_ref": "src_0001", "quoted_text": text, "claim_contract": VERSION}
    ]
    a, b, c = [f"src_0001:p0001.{i}" for i in range(1, 4)]
    evidence = dict(zip((a, b, c), text.splitlines(), strict=True))
    row = dict(
        owner=a,
        anchor=evidence[a],
        evidence=[a, b],
        title="Paid leave",
        text=evidence[a],
        money=None,
        actor=None,
        recipient=None,
        modality="stated",
        conditions=[],
        exceptions=[],
    )

    def send(stage, p):
        if stage == "summary":
            return {
                "sentences": [
                    {"text": "Employees earn paid leave.", "claim_ids": ["c1"]}
                ]
            }
        return {
            "verdicts": [
                {"id": "s1", "status": "supported", "field": "", "evidence": [a]}
            ],
            "omitted": [],
        }

    summary = verified_summary({fingerprint(row): row}, evidence, send)
    out = project(sources, [row], {c}, {a, b}, summary)
    assert validate_saved(out, sources)["summary"] == [
        {
            "text": "Employees earn paid leave.",
            "source_quotes": [
                {"source_ref": "src_0001", "quote": evidence[a], "local_start": 0}
            ],
        }
    ]
    assert out["coverage_gaps"][0]["source_quotes"][0]["quote"] == evidence[c]


def test_repair_audit_sees_verified_sibling_under_same_funding_intro():
    evidence = {
        "intro": "There are appropriated—",
        "a": "(1) backlog funds;",
        "b": "(2) such sums for each fiscal year.",
    }

    def claim(k):
        return dict(
            owner=k,
            evidence=["intro", k],
            title="Funding",
            text=evidence[k],
            money=None,
            actor=None,
            recipient=None,
            modality="stated",
            conditions=[],
            exceptions=[],
        )

    def provider(stage, p):
        if stage == "extract":
            return {"claims": [claim("a"), claim("b")]}
        if stage == "repair":
            return {"claims": [claim("b")]}
        repeat = p["owned"] == ["b"]
        if repeat:
            assert [r["owner"] for r in p["already_verified"]] == ["a"]
        return {
            "coverage": [dict(owner=k, status="complete") for k in p["owned"]],
            "omitted": [],
            "verdicts": [
                dict(
                    id=k,
                    status=(
                        "supported" if repeat or c["owner"] == "a" else "contradicted"
                    ),
                    field="scope",
                    evidence=c["evidence"],
                )
                for k, c in p["candidates"].items()
            ],
        }

    accepted, gaps = assess_batch(evidence, ["a", "b"], provider)
    assert len(accepted) == 2 and not gaps


@pytest.mark.parametrize(
    "failure", ["wrong_amount", "unknown_fact", "abstain", "missing_condition"]
)
def test_synthesis_cannot_upgrade_unverified_sentences(failure):
    claims = {
        "x": {
            "text": "The city may spend $30 unless funding lapses.",
            "evidence": ["p"],
        }
    }
    sentence = {
        "text": (
            "The city gets $900." if failure == "wrong_amount" else "The city gets $30."
        ),
        "claim_ids": ["z" if failure == "unknown_fact" else "c1"],
    }

    def provider(stage, packet):
        if stage == "summary":
            return {"sentences": [sentence]}
        assert failure not in {"wrong_amount", "unknown_fact"}
        return {
            "verdicts": [
                {
                    "id": next(iter(packet["candidates"])),
                    "status": (
                        "insufficient_evidence"
                        if failure == "abstain"
                        else "contradicted"
                    ),
                    "field": "conditions",
                    "evidence": ["p"],
                }
            ],
            "omitted": [],
        }

    assert verified_summary(claims, {"p": claims["x"]["text"]}, provider) == []


# First sentence of bill 1's saved summary (attempt 205).
BILL_ONE_DRAFT = (
    "The bill would bar people and organizations involved in federally funded research "
    "from using award funds for collaborations with entities on specified U.S. government "
    "restricted lists or people associated with them; “collaboration” covers activities "
    "such as joint research, sharing data, and co-writing work."
)


def test_summary_length_does_not_preempt_evidence_review():
    claim = {"text": BILL_ONE_DRAFT, "evidence": ["p"]}
    stages = []

    def send(stage, packet):
        stages.append(stage)
        if stage == "summary":
            return {"sentences": [{"text": BILL_ONE_DRAFT, "claim_ids": ["c1"]}]}
        assert packet["candidates"]["s1"]["text"] == BILL_ONE_DRAFT
        return {"omitted": [], "verdicts": [
            {"id": "s1", "status": "supported", "evidence": ["p"]},
        ]}

    rows = verified_summary({"rule": claim}, {"p": BILL_ONE_DRAFT}, send)
    assert stages == ["summary", "summary_audit"]
    assert rows == [{"text": BILL_ONE_DRAFT, "claim_ids": ["rule"], "evidence": ["p"]}]


def test_reader_request_schema_accepts_the_bill_one_summary():
    from jsonschema import validate

    from apps.legislation.enhancements.reader_citations import bounded_reader_schema

    schema = bounded_reader_schema([], [], {})
    validate(BILL_ONE_DRAFT, schema["properties"]["summary"]["items"]["properties"]["text"])


@pytest.mark.parametrize("marker", [" (c2, c1)", " [c2, c1]"])
def test_summary_audit_and_publication_get_prose_not_internal_labels(marker):
    clean = "The rule applies to 501(c)(3) groups."
    claims = {k: {"text": clean, "evidence": [p]} for k, p in [("alpha", "p"), ("beta", "q")]}
    def send(stage, packet):
        if stage == "summary":
            return {"sentences": [{"text": clean + marker, "claim_ids": ["c1", "c2"]}]}
        assert packet["candidates"]["s1"]["text"] == clean
        return {"verdicts": [{"id": "s1", "status": "supported", "evidence": ["p", "q"]}], "omitted": []}
    assert verified_summary(claims, {"p": clean, "q": clean}, send) == [
        {"text": clean, "claim_ids": ["alpha", "beta"], "evidence": ["p", "q"]}
    ]


def test_ambiguous_summary_label_gets_a_new_draft_without_erasing_real_identifiers():
    source = "The bill covers the classification (c1)."
    stages = []

    def send(stage, packet):
        stages.append(stage)
        if stage == "summary":
            text = source if "revision" in packet else "According to c9, " + source
            return {"sentences": [{"text": text, "claim_ids": ["c1"]}]}
        assert packet["candidates"]["s1"]["text"] == source
        return {"omitted": [], "verdicts": [{"id": "s1", "status": "supported", "evidence": ["p"]}]}

    result = verified_summary({"rule": {"text": source, "evidence": ["p"]}}, {"p": source}, send)
    assert stages == ["summary", "summary", "summary_audit"]
    assert result[0]["text"] == source


def test_currency_subunits_compare_in_the_same_unit():
    assert (
        usd_values("25¢ per trip")
        == usd_values("25 cents per trip")
        == usd_values("$0.25 per trip")
    )
    assert usd_values("25 cents") != usd_values("$25")


def test_open_ended_dollar_appropriation_is_not_zero_or_invalid():
    from apps.legislation.enhancements.financial_claims import (
        mechanically_supported,
        money_badge,
    )

    text = "Such sums as may be necessary for each fiscal year."
    m = dict(
        kind="appropriation",
        value=None,
        measure="USD",
        comparator="unspecified",
        unit=None,
        period="each fiscal year",
        base=None,
        recurrence="annual",
        purpose=None,
        benchmark=None,
    )
    claim = dict(
        owner="a",
        evidence=["a"],
        anchor=text,
        text=text,
        title="Annual funding",
        money=m,
        actor=None,
        recipient=None,
        modality="stated",
        conditions=[],
        exceptions=[],
    )
    assert mechanically_supported(claim, {"a": text}, ["a"])
    assert money_badge(m) == ""
    assert not mechanically_supported(
        {**claim, "money": {**m, "comparator": "exact"}}, {"a": text}, ["a"]
    )


def test_audit_partitions_keep_complete_evidence_without_rechecking_siblings():
    from apps.legislation.enhancements.claim_execution import audit_partitions

    packet = dict(
        owned=["a", "b", "c"],
        evidence={"a": "A", "b": "B", "c": "C", "parent": "Law"},
        candidates={"c1": {"owner": "a"}, "c2": {"owner": "b"}},
        already_verified=[{"owner": "b"}],
        original_disputes={"d1": {"owner": "b"}},
    )
    left, right = audit_partitions(packet)
    assert left["owned"] + right["owned"] == packet["owned"]
    assert left["evidence"] == right["evidence"] == packet["evidence"]
    assert left["candidates"].keys().isdisjoint(right["candidates"])
    assert (
        not left.get("original_disputes")
        and right["original_disputes"] == packet["original_disputes"]
    )


def test_provider_schema_constrains_only_id_fields_not_reader_text():
    from apps.legislation.enhancements.financial_claims import stage_schema

    fields = stage_schema(
        "extract", dict(owned=["a"], evidence={"a": "Act", "b": "Condition"})
    )["properties"]["claims"]["items"]["properties"]
    assert fields["owner"]["enum"] == ["a"]
    assert fields["evidence"]["items"]["enum"] == ["a", "b"]
    assert not {"enum"} & fields["text"].keys()
    v = stage_schema(
        "audit", dict(owned=["a"], evidence={"a": "Act"}, candidates={"c1": {}})
    )["properties"]["verdicts"]["items"]["properties"]
    assert v["id"]["enum"] == ["c1"] and v["evidence"]["items"]["enum"] == ["a"]


def test_omitted_default_and_effective_date_cannot_share_the_exceptions_coverage():
    from apps.legislation.enhancements.claim_execution import inventory

    text = "(1) The default is 24 cents per mile.\n(2) For volunteers, a higher minimum applies.\n(b) This applies after December 31, 2025."
    evidence = inventory([{"source_ref": "src_0001", "quoted_text": text}])
    default, exception, date = evidence

    def provider(stage, packet):
        if stage == "extract":
            return {
                "claims": [
                    dict(
                        owner=exception,
                        anchor=evidence[exception],
                        title="Special rate",
                        text="Volunteers get a higher minimum rate.",
                        evidence=[exception],
                        modality="required",
                        money=None,
                        actor=None,
                        recipient=None,
                        conditions=[],
                        exceptions=[],
                    )
                ]
            }
        if stage == "repair":
            assert set(packet["owned"]) == {default, date}
            return None
        return {
            "verdicts": [
                dict(id=k, status="supported", field="", evidence=v["evidence"])
                for k, v in packet["candidates"].items()
            ],
            "coverage": [dict(owner=exception, status="complete")],
            "omitted": [],
        }

    good, gaps = assess_batch(evidence, evidence, provider)
    assert len(good) == 1 and gaps == {default, date}


def test_same_owner_and_anchor_cannot_hide_lost_sibling_on_retry():
    def saved(texts, gaps):
        return {
            "claim_contract": "claims-1",
            "claim_inventory": {
                "accepted": [
                    {"owner": "x", "anchor": "shared", "text": t} for t in texts
                ],
                "gaps": gaps,
            },
        }

    prior = saved(["wages", "grant"], ["x"])
    assert not improves_publication(prior, saved(["grant"], []))
    assert improves_publication(prior, saved(["wages", "grant", "condition"], []))


def test_recorded_volunteer_mileage_correction_keeps_all_three_material_rules():
    import json
    from pathlib import Path

    fixture = (
        Path(__file__).parent / "fixtures/claim_reader/volunteer_mileage_replay.json"
    )
    rows = json.loads(fixture.read_text())
    initial = rows[0]

    def send(stage, packet):
        if stage == "recheck":
            # This historical recording predates adjudication. Test the
            # source/repair fallback when there is no second opinion.
            return None
        recorded = rows.pop(0)
        assert stage == recorded["stage"]
        if stage == "audit":
            assert {k: c["text"] for k, c in packet["candidates"].items()} == recorded[
                "candidates"
            ]
        return recorded["output"]

    accepted, gaps = assess_batch(initial["evidence"], initial["owned"], send)
    assert not rows
    texts = [c["text"].lower() for c in accepted]
    assert any("14 cents per mile" in s for s in texts)
    assert any(
        "other than the taxpayer" in s and "162" in s and "212" in s for s in texts
    )
    assert any("december 31, 2024" in s for s in texts)
    assert all(c["owner"] not in gaps for c in accepted)
