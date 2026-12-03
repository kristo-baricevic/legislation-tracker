from copy import deepcopy

from apps.legislation.enhancements import reader_batches


def test_claim_failure_preserves_verified_siblings():
    from apps.legislation.enhancements.claim_reader import assess_batch

    evidence = {
        "a": "Workers must receive $17 per hour. The agency may spend $30 on training.",
        "b": "The Secretary must publish a report.",
    }
    calls = []

    def claim(owner, anchor, text, value=None):
        return dict(
            owner=owner,
            anchor=anchor,
            evidence=[owner],
            text=text,
            title=anchor,
            money=(
                None
                if not value
                else dict(
                    kind="payment",
                    value=value,
                    measure="USD",
                    comparator="exact",
                    benchmark=None,
                    base=None,
                    unit="hour",
                    period=None,
                    recurrence=None,
                    purpose="wages",
                )
            ),
            actor="Workers",
            recipient=None,
            modality="required",
            conditions=[],
            exceptions=[],
        )

    wage = claim(
        "a",
        "Workers must receive $17 per hour.",
        "Workers must earn $17 an hour.",
        "17",
    )
    bad = claim(
        "a", "The agency may spend $30 on training.", "Training costs $900.", "900"
    )
    report = claim("b", evidence["b"], "The Secretary must publish a report.")

    def send(stage, packet):
        calls.append((stage, deepcopy(packet)))
        if stage == "extract":
            return {"claims": [wage, bad, report]}
        if stage == "repair":
            assert wage not in packet["disputed"] and report not in packet["disputed"]
            return {"claims": [bad]}
        return {
            "verdicts": [
                {"id": k, "status": "supported", "field": "", "evidence": v["evidence"]}
                for k, v in packet["candidates"].items()
            ],
            "omitted": [],
            "coverage": [dict(owner=k, status="complete") for k in packet["owned"]],
        }

    accepted, gaps = assess_batch(evidence, list(evidence), send)
    assert {v["text"] for v in accepted} == {wage["text"], report["text"]}
    assert gaps == {"a"}
    assert [s for s, _ in calls].count("repair") == 1
    assert all("$900" not in v["text"] for v in accepted)


def test_estimates_default_to_existing_reader(settings):
    settings.LLM_CLAIM_READER_ENABLED = False
    assert "claim_contract" not in reader_batches.reader_execution_settings()
    settings.LLM_CLAIM_READER_ENABLED = True
    assert reader_batches.reader_execution_settings()["claim_contract"] == "claims-1"


def test_unreadable_extraction_gets_one_correction_not_a_second_repair_loop():
    from apps.legislation.enhancements.claim_reader import assess_batch

    stages = []

    def send(stage, packet):
        stages.append(stage)
        if stage == "extract":
            return None
        if stage == "repair":
            assert packet["omitted"] == ["a"]
            return {"claims": []}
        return {"verdicts": [], "coverage": [], "omitted": ["a"]}

    assert assess_batch({"a": "The city must report."}, ["a"], send) == ([], {"a"})
    assert stages == ["extract", "repair", "audit"]


def test_fixing_one_of_two_disputes_in_a_long_clause_does_not_clear_both():
    from apps.legislation.enhancements.claim_reader import assess_batch

    source = "A worker must report. " * 41 + "The employer must retain a copy."

    def claim(text):
        return dict(
            owner="x",
            evidence=["x"],
            text=text,
            title="Reporting",
            money=None,
            actor=None,
            recipient=None,
            conditions=[],
            exceptions=[],
            modality="required",
        )

    def send(stage, packet):
        if stage == "extract":
            return {
                "claims": [
                    claim("The worker must file weekly."),
                    claim("The employer may discard the copy."),
                ]
            }
        if stage == "repair":
            return {"claims": [claim("A worker must report.")]}
        fixing = "original_disputes" in packet
        return {
            "verdicts": [
                dict(
                    id=k,
                    status="supported" if fixing else "contradicted",
                    evidence=["x"],
                    field="requirement",
                )
                for k in packet["candidates"]
            ],
            "omitted": [],
            "coverage": [dict(owner="x", status="complete")],
            "resolutions": [dict(dispute_id="d1", candidate_id="c1")] if fixing else [],
        }

    rows, gaps = assess_batch({"x": source}, ["x"], send)
    assert [r["text"] for r in rows] == ["A worker must report."]
    assert gaps == {"x"}
