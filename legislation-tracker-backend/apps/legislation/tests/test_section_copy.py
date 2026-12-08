from types import SimpleNamespace

from jsonschema import validate

from apps.legislation.enhancements import claim_execution as pipeline
from apps.legislation.enhancements.financial_claims import (
    VERSION,
    fingerprint,
    stage_schema,
)


def test_cross_reference_uses_only_citable_passages_from_wire_packet():
    wire = {
        "source_ref": "src_0021",
        "citation_passages": [
            {"quote_id": None, "text": "context only"},
            {"quote_id": "p0003", "text": "A school must report its spending."},
        ],
    }
    assert list(pipeline.wire_evidence(wire).values()) == [
        "A school must report its spending."
    ]


def test_money_reader_publishes_the_audited_description_and_action_together():
    source = "There are authorized to be appropriated such sums as are necessary to inform workers about paid leave."
    sources = [dict(source_ref="src_0001", quoted_text=source, claim_contract=VERSION)]
    evidence = pipeline.inventory(sources)
    (owner,) = evidence
    claim = dict(
        title="Worker awareness",
        text=source,
        owner=owner,
        anchor=source,
        evidence=[owner],
        actor=None,
        recipient=None,
        modality="permitted",
        conditions=[],
        exceptions=[],
        money=dict(
            kind="appropriation",
            measure="unspecified",
            comparator="unspecified",
            **dict.fromkeys(
                (
                    "value",
                    "benchmark",
                    "base",
                    "unit",
                    "period",
                    "recurrence",
                    "purpose",
                )
            ),
        ),
    )
    key = fingerprint(claim)
    short = "Congress could fund a campaign to explain paid leave to workers. The bill sets no dollar amount."

    def send(stage, packet):
        if stage == "section_copy":
            reply = {"edits": [{"id": "c1", "text": short, "kind": "authorization"}]}
        else:
            assert packet["candidates"]["c1"]["money"]["kind"] == "authorization"
            reply = {
                "verdicts": [
                    {"id": "c1", "status": verdict, "field": "", "evidence": [owner]}
                ],
                "omitted": [],
            }
        validate(reply, stage_schema(stage, packet))
        return reply

    for verdict in ("contradicted", "supported"):
        kinds = {}
        edits = pipeline.verified_section_copy(
            {key: claim}, evidence, send, money_kinds=kinds
        )
        result = pipeline.project(
            sources, [claim], [], [owner], reader_copy=edits, money_kinds=kinds
        )
        (row,) = result["source_review"]["financial_items"]
        assert row["text"] == (short if verdict == "supported" else source)
        assert row["label"] == (
            "Authorization" if verdict == "supported" else "Appropriation"
        )
        assert row["source_quotes"][0]["quote"] == source
        assert pipeline.validate_saved(result, sources) == result
        if verdict == "supported":
            legacy = pipeline.project(sources, [claim], [], [owner])
            preflight = SimpleNamespace(
                source_snapshot=sources,
                source_fingerprint="v1",
                provider="p",
                requested_model="m",
            )
            saved = SimpleNamespace(
                result_json=legacy,
                source_snapshot_json=sources,
                published_attempt_id=1,
                result_completeness="complete",
                source_fingerprint="v1",
                provider="p",
                requested_model="m",
            )
            attempt = SimpleNamespace(enhancement=saved)
            assert pipeline.compatible_partial(preflight, attempt) == legacy
            assert pipeline.improves_publication(legacy, result)
            saved.result_json = result
            assert pipeline.compatible_partial(preflight, attempt) is None


def test_verified_reader_edits_keep_the_evidence_and_do_not_promote_a_rejected_rewrite():
    original = "The amendment strikes subparagraph (E) from the list of reasons records may be withheld."
    evidence = {"p": "by striking subparagraph (E)", "q": "within 7 days"}
    claims = {
        "hash": {"title": "Withholding records", "text": original, "evidence": ["p"]},
        "other": {
            "title": "Time to respond",
            "text": "The agency must respond within 7 days.",
            "evidence": ["q"],
        },
    }

    def send(stage, packet):
        assert "other" not in str(packet)
        if stage == "section_copy":
            return {
                "edits": [
                    {
                        "id": "c1",
                        "text": "The bill removes one reason the agency can use to withhold records.",
                    }
                ]
            }
        assert packet["evidence"] == {"p": evidence["p"]}
        return {
            "verdicts": [
                {"id": "c1", "status": verdict, "field": "", "evidence": ["p"]}
            ],
            "omitted": [],
        }

    verdict = "contradicted"
    pending_after_reject = set()
    assert pipeline.verified_section_copy(claims, evidence, send, pending=pending_after_reject) == {}
    assert pending_after_reject == set()
    pending_after_refusal = set()
    assert pipeline.verified_section_copy(claims, evidence, lambda *_: None, pending=pending_after_refusal) == {}
    assert pending_after_refusal == {"hash"}
    verdict = "supported"
    assert pipeline.verified_section_copy(claims, evidence, send) == {
        "hash": "The bill removes one reason the agency can use to withhold records."
    }


def test_overlong_money_edit_retries_only_that_row():
    claims = {
        k: dict(title=k, text=k, evidence=[k], money={"kind": "other"})
        for k in ("refund", "damages")
    }
    evidence = {k: k for k in claims}
    drafts = []

    def send(stage, p):
        if stage == "section_audit":
            return {
                "verdicts": [
                    dict(id=i, status="supported", field="", evidence=c["evidence"])
                    for i, c in p["candidates"].items()
                ],
                "omitted": [],
            }
        drafts.append([c["title"] for c in p["candidates"].values()])
        return {
            "edits": [
                dict(
                    id=i,
                    kind="damages" if c["title"] == "damages" else "payment",
                    text=(
                        "long " * 70
                        if c["title"] == "damages" and len(drafts) == 1
                        else c["title"]
                    ),
                )
                for i, c in p["candidates"].items()
            ]
        }

    kinds = {}
    assert (
        pipeline.verified_section_copy(claims, evidence, send, money_kinds=kinds)
        == evidence
    )
    assert drafts == [["refund", "damages"], ["damages"]]
