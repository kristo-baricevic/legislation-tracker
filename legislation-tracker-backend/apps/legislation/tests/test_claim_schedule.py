"""Real reader orchestration; only the provider is offline."""

from types import SimpleNamespace

from apps.legislation.enhancements.claim_execution import execute

from .test_product_claim_reader import OfflineModel, fixture


def test_unfinished_retry_uses_work_items_not_partial_label_or_old_disputes():
    from apps.legislation.enhancements.financial_claims import fingerprint
    from apps.legislation.enhancements.service import unfinished_part_count

    claim = {"text": "Schools must report.", "evidence": ["p"]}
    key = fingerprint(claim)
    saved = SimpleNamespace(result_completeness="partial", output_schema_version="1.4")

    def check(**changes):
        saved.result_json = {
            "claim_contract": "claims-1",
            "claim_inventory": {
                "accepted": [claim],
                "summary": [{"text": "Schools must report."}],
                **changes,
            },
        }
        return unfinished_part_count(saved)

    assert not check()
    assert not check(gaps=[{"invalid": "not a passage ID"}])
    assert not check(reference_pending=None, copy_pending=[key])
    assert not check(copy_pending=["obsolete"], reference_feedback={key: "old dispute"})
    assert not check(accepted=[], summary=[])
    assert not check(copy_pending=[key], duplicate_of={key: "another"})
    assert check(gaps=["p"])
    assert check(summary=[])
    assert check(summary_pending=True)
    assert check(copy_pending=[key])
    assert check(reference_pending=[key])
    assert check(gaps=["p", "p"], copy_pending=[key], reference_pending=[key], summary=[]) == 3
    saved.result_completeness = "complete"
    assert not check(gaps=["p"])


def test_source_first_retry_requires_a_schedulable_unresolved_provision():
    from apps.legislation.enhancements.service import unfinished_part_count

    rows = [
        {"unit_id": "a", "status": "explained"},
        {"unit_id": "b", "status": "unresolved", "unresolved_reason": "input_limit"},
    ]
    saved = SimpleNamespace(
        result_completeness="partial",
        output_schema_version="2.0-source-first",
        result_json={"provisions": rows},
    )
    assert not unfinished_part_count(saved)
    saved.result_json["provisions"] = None
    assert not unfinished_part_count(saved)
    saved.result_json["provisions"] = rows
    rows.append(
        {
            "unit_id": "c",
            "status": "unresolved",
            "unresolved_reason": "combined_validation_failed",
        }
    )
    rows.append(rows[-1].copy())
    assert unfinished_part_count(saved) == 1


class CoverageModel(OfflineModel):
    def __init__(self):
        super().__init__(missing="src_0001:p0001.1")
        self.events = []
        self.attempt = SimpleNamespace(
            sequence=1, execution_config={"claim_schedule": 2}
        )

    def enhance_bill(self, *, request, **kw):
        env = request.request_envelope
        stage, packet = env["claim_stage"], env["source_packet"]
        self.events.append((stage, packet.get("owned", [])))
        result = super().enhance_bill(request=request, **kw)
        if stage == "audit" and "omitted" not in env["output_schema"]["properties"]:
            result.output.pop("omitted", None)
            for row in result.output["coverage"]:
                row["explained_by"] = [
                    k
                    for k, c in packet["candidates"].items()
                    if row["owner"] in c["evidence"]
                ]
                row["remaining_rules"] = (
                    ["The agency's reporting duty"]
                    if row["status"] == "missing"
                    else []
                )
        return result


def test_all_70_batches_reviewed_before_the_first_repair():
    provider = CoverageModel()
    out = execute(fixture(70), provider, None, lambda *_: None).output
    first_repair = next(
        i for i, (stage, _) in enumerate(provider.events) if stage == "repair"
    )
    assert sum(stage == "audit" for stage, _ in provider.events[:first_repair]) == 70
    ledger = out["claim_inventory"]["passage_coverage"]
    assert ledger[provider.missing]["status"] == "missing"
    assert ledger[provider.missing]["remaining_rules"] == [
        "The agency's reporting duty"
    ]
    assert len(out["source_review"]["policy_changes"]) == 69
    assert out["summary"]


def test_verified_first_read_survives_interruption_during_summary():
    import pytest

    class Interrupted(CoverageModel):
        def enhance_bill(self, *, request, **kw):
            if request.request_envelope["claim_stage"] == "summary":
                raise RuntimeError("worker stopped")
            return super().enhance_bill(request=request, **kw)

    model = Interrupted()
    seen = []
    model.publish_progress = seen.append
    with pytest.raises(RuntimeError, match="worker stopped"):
        execute(fixture(3), model, None, lambda *_: None)
    assert len(seen[0]["claim_inventory"]["accepted"]) == 2


def test_new_review_has_only_one_place_to_report_a_missing_rule():
    from apps.legislation.enhancements.financial_claims import stage_schema

    schema = stage_schema(
        "audit",
        {
            "coverage_version": 2,
            "owned": ["p"],
            "candidates": {},
            "evidence": {"p": "text"},
        },
    )
    assert "omitted" not in schema["properties"]
    assert "remaining_rules" in schema["properties"]["coverage"]["items"]["required"]


def test_reader_is_available_before_repairs_without_erasing_verified_rules():
    provider = CoverageModel()
    published = []
    provider.publish_progress = lambda out: published.append(
        (len(provider.events), out)
    )
    execute(fixture(3), provider, None, lambda *_: None)
    assert published
    count, out = published[0]
    assert all(stage != "repair" for stage, _ in provider.events[:count])
    assert len(out["source_review"]["policy_changes"]) == 2
    assert out["claim_inventory"]["gaps"] == [provider.missing]


def test_legacy_conflicting_receipt_is_not_accepted_as_coverage():
    from apps.legislation.enhancements.claim_coverage import reconcile_legacy

    report = reconcile_legacy(
        {"accepted": [], "checked": [], "gaps": ["p", "q", "r"]},
        [
            {"coverage": [{"owner": "p", "status": "complete"}], "omitted": ["p"]},
            {"claims": [{"owner": "r"}]},
        ],
    )
    assert {k: v["status"] for k, v in report.items()} == {
        "p": "uncertain",
        "q": "unread",
        "r": "unreviewed",
    }


def test_bill8_saved_receipts_do_not_close_unresolved_rules_or_mark_section_204_read():
    import json
    from pathlib import Path

    from apps.legislation.enhancements.claim_coverage import reconcile_legacy

    data = json.loads(
        (
            Path(__file__).parent / "fixtures/claim_reader/bill8_coverage.json"
        ).read_text()
    )
    rows = data["cases"]
    receipts = [
        {
            "coverage": [{"owner": r["owner"], "status": status}],
            "omitted": [r["owner"]] if omitted else [],
        }
        for r in rows
        for status, omitted in r["receipts"]
    ]
    ledger = reconcile_legacy(
        {"gaps": [r["owner"] for r in rows], "checked": []}, receipts
    )
    assert [ledger[r["owner"]]["status"] for r in rows] == [
        "uncertain",
        "uncertain",
        "uncertain",
        "unread",
    ]


def test_unfinished_estimate_and_first_read_reserve_skip_unchanged_batches():
    from dataclasses import replace

    from apps.legislation.enhancements.claim_schedule import unfinished_budget

    p = fixture(70)
    p = replace(
        p,
        source_manifest={
            "budget": {
                "maximum_calls": 306,
                "maximum_input": 306000,
                "maximum_output": 30600,
                "maximum_request_output": 100,
            }
        },
    )
    budget = unfinished_budget(
        p, {"gaps": ["src_0069:p0001.1"], "accepted": [], "summary": []}
    )
    assert 4 <= budget["maximum_calls"] < 306
    assert (
        budget["first_read_batches"] == 1
        and budget["maximum_input"] == 1000 * budget["maximum_calls"]
    )


def test_old_draft_dispute_is_not_a_content_gap_if_verified_text_covers_it():
    from apps.legislation.enhancements.claim_coverage import review_batch

    row = dict(
        owner="p",
        evidence=["p"],
        text="Schools must report injuries.",
        title="Injury reports",
        money=None,
        actor=None,
        recipient=None,
        modality="required",
        conditions=[],
        exceptions=[],
    )

    def send(stage, packet):
        if stage == "extract":
            return {"claims": [row, {**row, "text": "Schools cannot report injuries."}]}
        return {
            "verdicts": [
                {"id": "c1", "status": "supported", "evidence": ["p"]},
                {"id": "c2", "status": "contradicted", "evidence": ["p"]},
            ],
            "coverage": [
                {
                    "owner": "p",
                    "status": "complete",
                    "explained_by": ["c1"],
                    "remaining_rules": [],
                }
            ],
        }

    ledger = {}
    accepted = review_batch({"p": row["text"]}, ["p"], send, [], ledger)
    assert [c["text"] for c in accepted] == [row["text"]]
    assert ledger["p"]["status"] == "complete" and ledger["p"]["audit_disputes"]


def test_remaining_rule_is_not_closed_by_an_unrelated_supported_sibling():
    from apps.legislation.enhancements.claim_coverage import review_batch, state

    row = dict(
        owner="p",
        evidence=["p"],
        anchor="Schools must report injuries.",
        text="Schools must report injuries.",
        title="Injury reports",
        money=None,
        actor=None,
        recipient=None,
        modality="required",
        conditions=[],
        exceptions=[],
    )
    ledger = {"p": state("missing", rules=["When the school must notify parents"])}
    review_batch(
        {"p": row["text"]},
        ["p"],
        lambda *_: {
            "verdicts": [],
            "coverage": [
                dict(
                    owner="p",
                    status="complete",
                    explained_by=["v1"],
                    remaining_rules=[],
                    resolutions=[],
                )
            ],
        },
        [row],
        ledger,
        review_only=True,
    )
    assert ledger["p"]["remaining_rules"] == ["When the school must notify parents"]
    assert ledger["p"]["status"] == "uncertain"


def test_only_sources_with_a_finished_first_review_are_listed_as_reviewed():
    from apps.legislation.enhancements.claim_coverage import reviewed_sources, state

    rows = [{"source_ref": name} for name in ("s1", "s2", "s3")]
    assert reviewed_sources(
        rows,
        {
            "s1:p.1": state("complete"),
            "s1:p.2": state("unread"),
            "s2:p.1": state("missing"),
            "s3:p.1": state("unreviewed"),
        },
    ) == ["s2"]


def test_confirmed_missing_rule_goes_to_repair_not_another_first_read():
    p = fixture(3)
    first = CoverageModel()
    saved = execute(p, first, None, lambda *_: None).output
    retry = CoverageModel()
    execute(p, retry, None, lambda *_: None, summary_from=saved, recover_gaps=True)
    assert ("repair", [first.missing]) in retry.events
    assert not any(stage == "extract" for stage, _ in retry.events)
    assert all(
        set(owners) <= {first.missing}
        for stage, owners in retry.events
        if stage in {"repair", "audit"}
    )


def test_polishing_cannot_take_slots_needed_for_a_substantive_scoped_repair():
    from dataclasses import replace

    from apps.legislation.enhancements.claim_schedule import unfinished_budget

    p = replace(
        fixture(3),
        source_manifest={
            "budget": dict(
                maximum_calls=12,
                maximum_input=12000,
                maximum_output=1200,
                maximum_request_output=100,
                section_copy_reserve=4,
            )
        },
    )
    b = unfinished_budget(
        p, {"gaps": ["src_0001:p0001.1"], "copy_pending": list(range(50))}
    )
    assert (
        b["maximum_calls"] - b["section_copy_reserve"] >= 6
    )  # read, repair, summary and their audits


def test_editorial_only_retry_plans_a_draft_and_audit():
    from dataclasses import replace

    from apps.legislation.enhancements.claim_schedule import unfinished_budget
    from apps.legislation.enhancements.financial_claims import fingerprint

    plan = replace(
        fixture(1),
        source_manifest={
            "budget": dict(
                maximum_calls=12,
                maximum_input=12000,
                maximum_output=1200,
                maximum_request_output=100,
            )
        },
    )
    claim = {"text": "Schools must report.", "evidence": ["src_0001:p0001.1"]}
    budget = unfinished_budget(
        plan,
        {
            "summary": [{"text": "Schools must report."}],
            "accepted": [claim],
            "reference_pending": [fingerprint(claim)],
        },
    )
    assert budget["first_read_batches"] == 0
    assert budget["planned_calls"] == 2
    assert budget["maximum_calls"] == 4


def test_interrupted_repair_rechecks_summary_against_recovered_claims():
    import pytest

    from apps.legislation.enhancements.claim_execution import improves_publication

    plan = fixture(3)
    original = execute(plan, CoverageModel(), None, lambda *_: None).output

    class Interrupted(CoverageModel):
        def enhance_bill(self, *, request, **kwargs):
            if request.request_envelope["claim_stage"] == "summary":
                raise RuntimeError("stopped before synthesis")
            return super().enhance_bill(request=request, **kwargs)

    repair = Interrupted()
    repair.missing = None
    repair.attempt.sequence = 2
    checkpoints = []
    repair.publish_progress = checkpoints.append
    with pytest.raises(RuntimeError, match="stopped before synthesis"):
        execute(
            plan,
            repair,
            None,
            lambda *_: None,
            summary_from=original,
            recover_gaps=True,
        )
    saved = checkpoints[-1]
    assert improves_publication(original, saved)
    assert not saved["coverage_gaps"]
    assert saved["summary"] == original["summary"]
    assert saved["claim_inventory"]["summary_pending"]

    resume = CoverageModel()
    resume.attempt.sequence = 3
    result = execute(
        plan, resume, None, lambda *_: None, summary_from=saved, recover_gaps=True
    ).output
    assert ("summary", []) in resume.events
    assert not resume.extracted
    assert len(result["summary"][0]["source_quotes"]) == 3
    assert not result["claim_inventory"].get("summary_pending")
