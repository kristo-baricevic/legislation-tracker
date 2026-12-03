"""Pinned fragments from document 1892, H.R. 9694 (bill 1474)."""

import pytest

from apps.legislation.enhancements.claim_execution import review_structure
from apps.legislation.enhancements.claim_reader import standalone_marker
from apps.legislation.enhancements.financial_claims import (
    mechanically_supported,
    money_badge,
)


def test_bill1474_summary_revises_in_context_without_regenerating_clauses():
    from apps.legislation.enhancements.claim_execution import verified_summary

    claims = {
        "a": {"text": "A victim may request their own records.", "evidence": ["p"]},
        "b": {
            "text": "A Member of Congress may request covered records.",
            "evidence": ["q"],
        },
    }
    evidence = {"p": claims["a"]["text"], "q": claims["b"]["text"]}
    stages = []

    def send(stage, packet):
        stages.append(stage)
        if stage == "summary":
            assert len(packet["claims"]) == 2
            if "revision" not in packet:
                return {
                    "sentences": [
                        {
                            "text": "Anyone can get these records.",
                            "claim_ids": ["c1", "c2"],
                        }
                    ]
                }
            assert packet["revision"]["review"][0]["field"] == "Unsupported scope"
            return {
                "sentences": [
                    {
                        "text": "Victims can ask for their own files. Members of Congress can also request records.",
                        "claim_ids": ["c1", "c2"],
                    }
                ]
            }
        return {
            "omitted": [],
            "verdicts": [
                {
                    "id": "s1",
                    "status": "contradicted" if len(stages) == 2 else "supported",
                    "field": "Unsupported scope" if len(stages) == 2 else "",
                    "evidence": ["p", "q"],
                }
            ],
        }

    result = verified_summary(claims, evidence, send)
    assert stages == ["summary", "summary_audit", "summary", "summary_audit"]
    assert result[0]["claim_ids"] == ["a", "b"]


@pytest.mark.parametrize(
    "source",
    [
        "(e) Congressional access.—",
        "(1) Compliance.—",
        "(f) Penalties.—",
        "(g) Definitions.—In this section:",
        "(1) Victim.—",
        "SEC. 1. Short title\nThis Act may be cited as the Epstein Files Transparency Act II.",
    ],
)
def test_structure_is_not_a_missing_explanation(source):
    assert not standalone_marker(
        source
    )  # No English matching: ask the contextual reviewer.

    def judge(stage, packet):
        assert stage == "structure" and packet["evidence"] == {"x": source}
        return {"decisions": [{"owner": "x", "role": "label", "implemented_by": []}]}

    assert review_structure({"x": source}, [], {"x"}, judge) == {"x"}


@pytest.mark.parametrize(
    "source",
    [
        "(3) Harm.—For purposes of this subsection, a State is considered harmed if the following apply:",
        "(3) Relief.—In an action brought under paragraph (2), the court may—",
        "(A) is authorized by law; and",
        "SEC. 1. Short title\nThis Act may be cited as the Access Act. The court shall act.",
    ],
)
def test_substantive_lead_ins_are_not_just_headings(source):
    assert not standalone_marker(source)


def test_amendment_introduction_requires_verified_children():
    src = {
        "s:1": "(c) Permitted withholdings.—Section 2(c)(1) of the Epstein Files Transparency Act (Public Law 119–38; 139 Stat. 657) is amended—",
        "s:2": "(1) in subparagraph (C), by striking the semicolon at the end and inserting ; or;",
        "s:3": "(2) by striking subparagraph (E).",
    }

    def judge(stage, packet):
        return {
            "decisions": [
                {
                    "owner": "s:1",
                    "role": "amendment_intro",
                    "implemented_by": ["s:2", "s:3"],
                }
            ]
        }

    assert not review_structure(src, [{"evidence": ["s:2"]}], {"s:1"}, judge)
    assert review_structure(src, [{"evidence": ["s:2", "s:3"]}], {"s:1"}, judge) == {
        "s:1"
    }
    assert not review_structure(
        src, [{"evidence": ["s:2", "s:3"]}], {"s:1", "s:3"}, judge
    )
    for role in ["substantive", "uncertain"]:
        assert not review_structure(
            src,
            [],
            {"s:1"},
            lambda *_, role=role: {
                "decisions": [{"owner": "s:1", "role": role, "implemented_by": []}]
            },
        )
    assert not review_structure(src, [], {"s:1"}, lambda *_: None)


@pytest.mark.parametrize(
    ("op", "word", "badge"),
    [
        ("greater_than", "in excess of", "More than $100"),
        ("less_than", "below", "Less than $100"),
    ],
)
def test_preserve_strict_boundary_without_inventing_a_cent(op, word, badge):
    source = f"financial harm {word} $100, or any other harm"
    money = dict(
        kind="threshold",
        value="100",
        measure="USD",
        comparator=op,
        benchmark=None,
        base=None,
        unit=None,
        period=None,
        recurrence=None,
        purpose="harm",
    )
    claim = dict(
        owner="harm",
        evidence=["harm"],
        anchor=source,
        text=source,
        title="When harm counts",
        actor=None,
        recipient=None,
        money=money,
        modality="stated",
        conditions=[],
        exceptions=[],
    )
    assert mechanically_supported(claim, {"harm": source}, {"harm"})
    assert money_badge(money) == badge
    money.update(value="100.01", comparator="at_least")
    assert not mechanically_supported(claim, {"harm": source}, {"harm"})
