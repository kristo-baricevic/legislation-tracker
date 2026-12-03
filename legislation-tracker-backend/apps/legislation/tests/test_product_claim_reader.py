# ruff: noqa: F401, F811  (imported Django fixtures)
"""Normal worker entry point with an offline provider. No chosen bill IDs."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from apps.legislation.enhancements import claim_execution as ce
from apps.legislation.enhancements.providers.base import ProviderResult, ProviderUsage
from apps.legislation.enhancements.reader_batches import execute_reader_batches
from apps.legislation.enhancements.reader_citations import citation_passages
from apps.legislation.enhancements.types import EnhancementPreflight
from apps.legislation.tests.test_enhancement_service import (
    _valid_credential,
    enhancement_owner,
    enhancement_settings,
    source_bill,
)
from apps.legislation.tests.test_large_bill_planning_regression import (
    _stored_document,
    offline_large_bill_settings,
)


@pytest.mark.django_db
def test_normal_bill_with_text_does_not_require_an_nlp_contract(
    source_bill, enhancement_settings, settings
):
    from apps.legislation.enhancements.source_packet import build_enhancement_preflight

    settings.LLM_CLAIM_READER_ENABLED = True
    with enhancement_settings:
        p = build_enhancement_preflight(source_bill)
        assert p.source_manifest["execution_settings"]["claim_contract"] == "claims-1"
        assert p.reader_batches and p.source_manifest["coverage"]["complete_document"]


def fixture(n):
    sources = [
        dict(
            source_ref=f"src_{i:04}",
            claim_contract="claims-1",
            quoted_text=f"Agency {i} must publish its findings.",
        )
        for i in range(1, n + 1)
    ]
    p = EnhancementPreflight(
        "openai",
        "test",
        "none",
        "test",
        "1.4",
        "test",
        "source",
        "request",
        {"execution_settings": {"claim_contract": "claims-1"}},
        sources,
        {},
        b"",
        0,
        False,
    )
    batches = tuple(
        replace(
            p,
            source_snapshot=[s],
            request_envelope={
                "source_packet": {
                    "sources": [{**s, "citation_passages": citation_passages(s)}]
                }
            },
        )
        for s in sources
    )
    return replace(p, reader_batches=batches)


@pytest.mark.django_db
def test_long_document_from_official_format_to_cited_whole_bill_summary(
    tmp_path, offline_large_bill_settings, settings
):
    from apps.legislation.enhancements.model_selection import planning_for
    from apps.legislation.enhancements.schema import validate_enhancement_output
    from apps.legislation.enhancements.source_packet import build_document_preflight

    settings.LLM_CLAIM_READER_ENABLED = True
    # Every office has its own duty. Repeated phrasing must not erase a section.
    sections = []
    for office in range(1, 251):
        lines = "".join(
            f"<paragraph><enum>({i})</enum><text>Office {office} must report category {i} to the public each year.</text></paragraph>"
            for i in range(1, 10)
        )
        sections.append(
            f'<section id="office-{office}"><enum>{office}.</enum><header>Office {office}</header>{lines}</section>'
        )
    doc = _stored_document(
        ("<bill><legis-body>" + "".join(sections) + "</legis-body></bill>").encode(),
        tmp_path,
    )
    assert len(doc.extracted_text) > 120000

    class ReportingModel(OfflineModel):
        def enhance_bill(self, **kwargs):
            request = kwargs["request"]
            result = super().enhance_bill(**kwargs)
            if request.request_envelope["claim_stage"] in {"extract", "repair"}:
                # Stand-in for the external model, *not* the source inventory:
                # one claim per owned passage, retaining its exact evidence IDs.
                for c in result.output["claims"]:
                    c["text"] = c["text"].split(")", 1)[-1].strip()
            return result

    with planning_for(("openai", "offline-large-bill"), owned_target=0):
        plan = build_document_preflight(doc, reuse_publication=False)
        model = ReportingModel()
        output = run(plan, model)
        validate_enhancement_output(
            output, plan.source_snapshot, expected_version="1.4"
        )
    assert not output["coverage_gaps"]
    visible = {row["text"] for row in output["source_review"]["policy_changes"]}
    assert {
        f"Office {o} must report category {i} to the public each year."
        for o in range(1, 251)
        for i in range(1, 10)
    } <= visible
    assert output["summary"] and len(model.audits) > 1


class OfflineModel:
    def __init__(self, missing=None):
        self.missing, self.extracted = missing, []
        self.audits = []

    def enhance_bill(self, *, request, **_):
        stage, packet = (
            request.request_envelope[k] for k in ("claim_stage", "source_packet")
        )
        if stage in {"extract", "repair"}:
            self.extracted.extend(packet["owned"])
            out = {
                "claims": [
                    dict(
                        owner=k,
                        evidence=[k],
                        text=packet["evidence"][k],
                        title="Reporting",
                        money=None,
                        actor=None,
                        recipient=None,
                        modality="required",
                        conditions=[],
                        exceptions=[],
                    )
                    for k in packet["owned"]
                    if k != self.missing
                ]
            }
        elif stage == "structure":
            out = {
                "decisions": [
                    dict(owner=k, role="substantive", implemented_by=[])
                    for k in packet["owned"]
                ]
            }
        elif stage == "audit":
            out = {
                "verdicts": [
                    dict(id=k, status="supported", field="", evidence=c["evidence"])
                    for k, c in packet["candidates"].items()
                ],
                "coverage": [
                    dict(owner=k, status="missing" if k == self.missing else "complete")
                    for k in packet["owned"]
                ],
                "omitted": [k for k in packet["owned"] if k == self.missing],
            }
            if packet.get("coverage_version")==2:
                del out["omitted"]
                for row in out["coverage"]:
                    row["explained_by"]=[cid for cid,c in {**packet["active_explanations"],**packet["candidates"]}.items() if row["owner"] in c["evidence"]]
                    row["remaining_rules"]=["The remaining duty"] if row["status"]=="missing" else []
                    if packet.get("outstanding_rules"):
                        row["resolutions"]=[dict(rule_id=rid,explanation_id=row["explained_by"][0]) for rid in packet["outstanding_rules"].get(row["owner"],{}) if row["status"]=="complete" and row["explained_by"]]
        elif stage == "summary":
            out = {
                "sentences": [
                    {
                        "text": "The agencies must report their findings.",
                        "claim_ids": list(packet["claims"]),
                    }
                ]
            }
        elif stage in {"summary_audit", "section_audit"}:
            self.audits.append(packet)
            out = {
                "verdicts": [
                    dict(id=k, status="supported", field="", evidence=c["evidence"])
                    for k, c in packet["candidates"].items()
                ],
                "omitted": [],
            }
        elif stage == "consolidate":
            out = {"duplicates": []}
        elif stage == "section_copy":
            out = {"edits": [{"id": k, "text": c["text"].split(") ", 1)[-1]}
                             for k, c in packet["candidates"].items()]}
        else:
            pytest.fail(stage)
        return ProviderResult(out, ProviderUsage(1, 1, 2), "offline", "test")


def run(p, model):
    return execute_reader_batches(p, model, "unused", lambda *_: None).output


def test_content_refusal_in_one_source_does_not_discard_approved_siblings():
    from apps.legislation.enhancements.providers.base import ProviderError
    class Refused(OfflineModel):
        def enhance_bill(self, *, request, **kwargs):
            env = request.request_envelope
            if env["source_packet"].get("owned") == ["src_0002:p0001.1"]:
                assert env["claim_stage"] == "extract", "do not retry a rejected batch automatically"
                raise ProviderError("content_refusal")
            return super().enhance_bill(request=request, **kwargs)
    out = run(fixture(3), Refused())
    assert len(out["source_review"]["policy_changes"]) == 2
    assert out["summary"] and out["claim_inventory"]["gaps"] == ["src_0002:p0001.1"]


def test_editorial_retry_does_not_revisit_unrelated_copy_or_pending_summary():
    from apps.legislation.enhancements.financial_claims import fingerprint

    p = fixture(2)
    baseline = run(p, OfflineModel())
    baseline["claim_inventory"]["summary_pending"] = True
    key = fingerprint(baseline["claim_inventory"]["accepted"][0])

    class NoUnrelatedCalls:
        def enhance_bill(self, *, request, **_):
            pytest.fail(
                f"Unexpected editorial call: {request.request_envelope['claim_stage']}"
            )

    output = ce.execute(
        p,
        NoUnrelatedCalls(),
        "unused",
        lambda *_: None,
        summary_from=baseline,
        revisit_clauses={key},
    ).output
    assert output["summary"] == baseline["summary"]
    assert output["claim_inventory"]["summary_pending"]


@pytest.mark.parametrize("count", [1, 3, 12])
def test_whole_bill_and_every_clause_under_bounded_requests(monkeypatch, count):
    p, model = fixture(count), OfflineModel()
    monkeypatch.setattr(
        ce, "fits", lambda env, **_: len(env["source_packet"].get("claims", {})) <= 4
    )
    out = run(p, model)
    assert (
        len(out["source_review"]["policy_changes"]) == count
        and not out["coverage_gaps"]
    )
    assert len(out["summary"]) == 1
    assert {q["quote"] for q in out["summary"][0]["source_quotes"]} == {
        s["quoted_text"] for s in p.source_snapshot
    }


def test_failed_half_is_not_published_as_a_whole_bill_summary(monkeypatch):
    p = fixture(12)
    monkeypatch.setattr(
        ce, "fits", lambda env, **_: len(env["source_packet"].get("claims", {})) <= 4
    )

    class RejectOneLeaf(OfflineModel):
        def enhance_bill(self, **kwargs):
            env = kwargs["request"].request_envelope
            if env["claim_stage"] == "summary" and any(
                "Agency 12" in c["text"]
                for c in env["source_packet"]["claims"].values()
            ):
                return ProviderResult(
                    {"sentences": []}, ProviderUsage(1, 1, 2), "offline", "test"
                )
            return super().enhance_bill(**kwargs)

    out = run(p, RejectOneLeaf())
    assert not out["summary"]
    assert len(out["source_review"]["policy_changes"]) == 12


def test_oversize_enclosing_bill_does_not_hide_self_contained_rules(monkeypatch):
    p = fixture(12)
    p = replace(
        p,
        reader_batches=tuple(
            replace(
                batch,
                source_snapshot=[
                    {**batch.source_snapshot[0], "section_context_complete": False}
                ],
            )
            for batch in p.reader_batches
        ),
    )
    monkeypatch.setattr(
        ce, "fits", lambda env, **_: len(env["source_packet"].get("evidence", {})) <= 4
    )
    out = run(p, OfflineModel())
    assert (
        not out["coverage_gaps"] and len(out["source_review"]["policy_changes"]) == 12
    )
    assert out["summary"]


def test_retry_through_normal_worker_only_extracts_unresolved_clause(monkeypatch):
    p = fixture(3)
    monkeypatch.setattr(ce, "fits", lambda *_, **__: True)
    missing = "src_0002:p0001.1"
    partial = run(p, OfflineModel(missing))
    assert partial["claim_inventory"]["gaps"] == [missing]
    again = OfflineModel()
    again.attempt = SimpleNamespace(
        sequence=2,
        enhancement=SimpleNamespace(
            result_json=partial,
            published_attempt_id=1,
            result_completeness="partial",
            source_snapshot_json=p.source_snapshot,
            source_fingerprint=p.source_fingerprint,
            provider=p.provider,
            requested_model=p.requested_model,
        ),
    )
    out = run(p, again)
    assert again.extracted == [missing]
    assert not out["coverage_gaps"] and len(out["summary"][0]["source_quotes"]) == 3
    # Same bill, new source identity: a previous publication is not authority.
    again.extracted.clear()
    run(replace(p, source_fingerprint="new-version"), again)
    assert len(again.extracted) == 3


def test_recovered_clauses_do_not_mark_a_stale_summary_complete(monkeypatch):
    p = fixture(3)
    monkeypatch.setattr(ce, "fits", lambda *_, **__: True)
    prior = run(p, OfflineModel("src_0002:p0001.1"))

    class NoDraft(OfflineModel):
        def enhance_bill(self, **kwargs):
            if kwargs["request"].request_envelope["claim_stage"] == "summary":
                return ProviderResult(
                    {"sentences": []}, ProviderUsage(1, 1, 2), "offline", "test"
                )
            return super().enhance_bill(**kwargs)

    model = NoDraft()
    saved = SimpleNamespace(
        result_json=prior,
        published_attempt_id=1,
        result_completeness="partial",
        source_snapshot_json=p.source_snapshot,
        source_fingerprint=p.source_fingerprint,
        provider=p.provider,
        requested_model=p.requested_model,
    )
    model.attempt = SimpleNamespace(sequence=2, enhancement=saved)
    partial = run(p, model)
    assert not partial["coverage_gaps"] and partial["summary"] == prior["summary"]
    assert partial["claim_inventory"]["summary_pending"]
    saved.result_json = partial
    final = OfflineModel()
    final.attempt = SimpleNamespace(sequence=3, enhancement=saved)
    result = run(p, final)
    assert not final.extracted and not result["claim_inventory"].get("summary_pending")
    assert ce.improves_publication(partial, result)


@pytest.mark.django_db(transaction=True)
def test_confirm_partial_retry_and_read_shared_publication(
    source_bill, enhancement_settings, enhancement_owner, monkeypatch, settings
):
    from rest_framework.test import APIClient

    from apps.legislation.enhancements.serializers import enhancement_payload
    from apps.legislation.enhancements.shared import shared_enhancement
    from apps.legislation.tasks import run_bill_enhancement_attempt
    from apps.legislation.tests.test_large_bill_staged_flow import _confirmation
    from apps.legislation.tests.test_reader_enhancement_pipeline import install_reader

    settings.LLM_CLAIM_READER_ENABLED = True
    settings.LLM_READER_CALLS_PER_DELIVERY = 100
    monkeypatch.setattr(
        "apps.legislation.tasks.dispatch_bill_enhancement_attempts.delay", lambda: None
    )
    install_reader(source_bill, count=0)
    doc = source_bill.documents.get()
    doc.extracted_text = "(a) Schools must file reports.\n(b) Cities must publish budgets.\n(c) Libraries must hold hearings."
    doc.save()
    model = OfflineModel()
    first = True

    def respond(**kwargs):
        if first and kwargs["request"].request_envelope["claim_stage"] == "extract":
            model.missing = kwargs["request"].request_envelope["source_packet"][
                "owned"
            ][-1]
        return model.enhance_bill(**kwargs)

    monkeypatch.setattr(
        "apps.legislation.tasks.get_provider",
        lambda *_: SimpleNamespace(enhance_bill=respond),
    )
    with enhancement_settings:
        _valid_credential(enhancement_owner)
        client = APIClient()
        client.force_authenticate(enhancement_owner)
        initial = _confirmation(client, source_bill)
        assert (
            run_bill_enhancement_attempt(initial.pk, initial.dispatch_token)["status"]
            == "succeeded"
        )
        partial = shared_enhancement(source_bill)
        assert partial.result_completeness == "partial"
        key = model.missing
        first = False
        model.missing = None
        model.extracted.clear()
        retry = _confirmation(client, source_bill, partial.pk)
        latest = client.get(f"/api/bills/{source_bill.pk}/enhancements/latest/").data
        assert latest["status"] == "pending"
        assert latest["active_reader"]["result"]["summary"]
        assert (
            run_bill_enhancement_attempt(retry.pk, retry.dispatch_token)["status"]
            == "succeeded"
        )
        final = shared_enhancement(source_bill)
        assert final.result_completeness == "complete"
        result = enhancement_payload(final, detail=True, viewer=enhancement_owner)[
            "result"
        ]
        assert result["summary"] and len(result["source_review"]["policy_changes"]) == 3
        assert model.extracted == [key]
