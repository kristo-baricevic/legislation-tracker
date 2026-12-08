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


def _confirm_api(client, bill, enhancement_id=None):
    from apps.legislation.models import BillEnhancementAttempt

    url = f"/api/bills/{bill.pk}/enhancements/"
    estimate = client.get(url + "estimate/")
    assert estimate.status_code == 200, estimate.data
    assert estimate.data["can_enhance"], estimate.data
    body = {
        key: estimate.data[key]
        for key in ("source_fingerprint", "request_fingerprint", "credential_revision")
    }
    if "rerun_after" in estimate.data:
        body["rerun_after"] = estimate.data["rerun_after"]
    response = client.post(
        url if enhancement_id is None else f"{url}{enhancement_id}/retry/",
        body,
        format="json",
    )
    assert response.status_code == 202, response.data
    return (
        BillEnhancementAttempt.objects.filter(enhancement_id=response.data["id"])
        .order_by("-sequence")
        .first()
    )


@pytest.mark.django_db
def test_normal_bill_with_text_does_not_require_an_nlp_contract(
    source_bill, enhancement_settings, enhancement_owner
):
    from apps.legislation.enhancements.source_packet import build_enhancement_preflight

    with enhancement_settings:
        p = build_enhancement_preflight(source_bill)
        assert p.source_manifest["execution_settings"]["claim_contract"] == "claims-1"
        assert p.reader_batches and p.source_manifest["coverage"]["complete_document"]
        from rest_framework.test import APIClient
        _valid_credential(enhancement_owner)
        client = APIClient()
        client.force_authenticate(enhancement_owner)
        estimate = client.get(f"/api/bills/{source_bill.pk}/enhancements/estimate/").data
        assert estimate["can_enhance"]
        assert estimate["claim_review_batches"] == len(p.reader_batches)
        assert estimate["reader_coverage"] is None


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
    from apps.legislation.tests.test_reader_enhancement_pipeline import install_reader

    _confirmation = _confirm_api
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
        url = f"/api/bills/{source_bill.pk}/enhancements/"
        assert client.get(url + "latest/").data["unfinished_part_count"] == 1
        assert client.get(url + "estimate/").data["unfinished_part_count"] == 1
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
        assert client.get(url + "latest/").data["unfinished_part_count"] == 0
        assert client.get(url + "estimate/").data["matching_enhancement"]["unfinished_part_count"] == 0
        result = enhancement_payload(final, detail=True, viewer=enhancement_owner)[
            "result"
        ]
        assert result["summary"] and len(result["source_review"]["policy_changes"]) == 3
        assert model.extracted == [key]


@pytest.mark.parametrize(
    "bad", [
        "The bill reduces risk \U0004e7c3.",
        "The bill reduces risk by",
        "The guidance explains the risks. It is advice,.",
        "The guidance is advice,. Agencies must publish it.",
    ]
)
def test_malformed_claim_summary_revised_and_saved_copy_rejected(bad):
    from jsonschema import ValidationError

    class BrokenDraft(OfflineModel):
        def enhance_bill(self, *, request, **kwargs):
            result = super().enhance_bill(request=request, **kwargs)
            envelope = request.request_envelope
            if (
                envelope["claim_stage"] == "summary"
                and "revision" not in envelope["source_packet"]
            ):
                result.output["sentences"][0]["text"] = bad
            return result

    plan = fixture(1)
    result = run(plan, BrokenDraft())
    assert result["summary"][0]["text"] == "The agencies must report their findings."
    result["summary"][0]["text"] = bad
    result["claim_inventory"]["summary"][0]["text"] = bad
    with pytest.raises(ValidationError):
        ce.validate_saved(result, plan.source_snapshot)


@pytest.mark.django_db
def test_saved_reader_rechecks_summary_approved_before_punctuation_fix():
    from hashlib import sha256

    from apps.legislation.enhancements.schema import validate_enhancement_output
    from apps.legislation.enhancements.shared import _reader_result_valid
    from apps.legislation.models import BillProcessingCache

    plan = fixture(1)
    result = run(plan, OfflineModel())
    for source in plan.source_snapshot:
        source["text_sha256"] = sha256(source["quoted_text"].encode()).hexdigest()
    validate_enhancement_output(result, plan.source_snapshot, expected_version="1.4")
    broken = "The agencies must report their findings,."
    result["summary"][0]["text"] = broken
    result["claim_inventory"]["summary"][0]["text"] = broken
    saved = SimpleNamespace(
        source_fingerprint="source", output_schema_version="1.4",
        validation_digest="old-digest", result_json=result,
        source_snapshot_json=plan.source_snapshot,
    )
    old_key = sha256(b"bill-validation:projection-21:source:1.4:2:old-digest").hexdigest()
    BillProcessingCache.objects.create(
        pk=old_key, kind="reader-validation",
        result_json={"valid": True, "preview": broken},
    )
    assert not _reader_result_valid(saved)
    assert saved.public_preview == ""


@pytest.mark.django_db
@pytest.mark.parametrize("old_inventory", [None, {"gaps": [{"invalid": "not a passage ID"}]}])
def test_invalid_partial_gets_an_executable_full_retry(
    source_bill, enhancement_owner, enhancement_settings, settings, monkeypatch, old_inventory
):
    from rest_framework.test import APIClient

    from apps.legislation.models import BillEnhancement
    from apps.legislation.tasks import run_bill_enhancement_attempt
    from apps.legislation.tests.test_reader_enhancement_pipeline import install_reader

    _confirmation = _confirm_api
    settings.LLM_READER_CALLS_PER_DELIVERY = 100
    monkeypatch.setattr("apps.legislation.tasks.dispatch_bill_enhancement_attempts.delay", lambda: None)
    monkeypatch.setattr("apps.legislation.tasks.get_provider", lambda *_: OfflineModel())
    install_reader(source_bill, count=0)
    client = APIClient()
    client.force_authenticate(enhancement_owner)
    url = f"/api/bills/{source_bill.pk}/enhancements/estimate/"
    with enhancement_settings:
        _valid_credential(enhancement_owner)
        full_budget = client.get(url).data["aggregate_budget"]
        first = _confirmation(client, source_bill)
        first.status = "succeeded"
        first.save(update_fields=["status"])
        BillEnhancement.objects.filter(pk=first.enhancement_id).update(
            status="succeeded", result_completeness="partial", published_attempt_id=first.pk,
            result_json={
                "schema_version": "1.4", "claim_contract": "claims-1",
                "claim_inventory": old_inventory,
            },
        )
        assert client.get(url).data["aggregate_budget"] == full_budget
        retry = _confirmation(client, source_bill, first.enhancement_id)
        assert not retry.execution_config.get("unfinished_only")
        assert run_bill_enhancement_attempt(retry.pk, retry.dispatch_token)["status"] == "succeeded"
        publication = BillEnhancement.objects.get(pk=first.enhancement_id)
        assert publication.published_attempt_id == retry.pk
        assert publication.result_json["summary"]


def test_split_repair_audit_preserves_verified_owner():
    from apps.legislation.enhancements.claim_coverage import review_batch

    evidence = {"one": "An agency shall report.", "two": "Annual reports are public."}
    prior = dict(
        owner="one", title="Report", text=evidence["one"], money=None, evidence=["one"]
    )
    halves = []

    def send(stage, packet):
        if stage == "repair":
            return {"claims": []}
        halves.extend(ce.audit_partitions(packet))
        return None

    review_batch(evidence, list(evidence), send, [prior], {}, repairing=True)
    left, right = halves
    assert [row["owner"] for row in left["already_verified"]] == ["one"]
    assert right["already_verified"] == []


@pytest.mark.django_db
def test_worker_resumes_paused_claims_attempt(
    source_bill, enhancement_owner, enhancement_settings
):
    from rest_framework.test import APIClient

    from apps.legislation.tasks import _worker_preflight
    from apps.legislation.tests.test_enhancement_tasks import _pending_attempt
    from apps.legislation.tests.test_reader_enhancement_pipeline import install_reader

    install_reader(source_bill, count=0)
    with enhancement_settings:
        attempt = _pending_attempt(enhancement_owner, source_bill)
        plan, _, failure = _worker_preflight(attempt)
        assert failure is None
        assert plan.request_fingerprint == attempt.enhancement.request_fingerprint
        assert _worker_preflight(attempt, cached_preflight=plan)[2] is None

        attempt.status = "paused"
        attempt.save(update_fields=["status"])
        attempt.enhancement.status = "paused"
        attempt.enhancement.save(update_fields=["status"])
        client = APIClient()
        client.force_authenticate(enhancement_owner)
        resumed = _confirm_api(client, source_bill, attempt.enhancement_id)
        assert resumed.sequence == attempt.sequence + 1
        assert _worker_preflight(resumed)[2] is None


@pytest.mark.django_db
def test_dashboard_and_bill_select_same_verified_reference_upgrade(
    source_bill, enhancement_owner, enhancement_settings, settings
):
    from apps.accounts.dashboard_bill_cards import add_card_summaries
    from apps.legislation.enhancements.shared import shared_enhancement
    from apps.legislation.tests.test_enhancement_tasks import _pending_attempt
    from apps.legislation.tests.test_reader_enhancement_pipeline import install_reader

    settings.LLM_CLAIM_READER_ENABLED = True
    install_reader(source_bill, count=0)
    from apps.legislation.tasks import _worker_preflight

    doc = source_bill.documents.get()
    doc.extracted_text = (
        "(a) Schools must file reports.\n(b) Cities must publish budgets."
    )
    doc.save()
    with enhancement_settings:
        attempt = _pending_attempt(enhancement_owner, source_bill)
        plan, _, failure = _worker_preflight(attempt)
        assert failure is None
    inventory = run(plan, OfflineModel())["claim_inventory"]
    claims = inventory["accepted"]
    for claim in claims:
        claim["title"] = "Duty under section 123(a)"
    key = ce.fingerprint(claims[0])
    sentence = {"text": "The agencies must report.", "claim_ids": [key]}
    inputs = (plan.source_snapshot, claims, [], inventory["checked"], [sentence])
    old = attempt.enhancement
    old.source_snapshot_json = plan.source_snapshot
    old.result_json = ce.project(*inputs)
    old.status = "succeeded"
    old.result_completeness = "complete"
    old.save()
    old_id = old.pk

    old.pk = None
    old.rerun_after = old_id
    old.result_json = ce.project(
        *inputs,
        reference_edits={
            key: {
                "title": "Reporting duty",
                "text": claims[0]["text"],
                "evidence": claims[0]["evidence"],
            }
        },
    )
    assert len(old.result_json["claim_inventory"]["reference_pending"]) == 1
    old.result_completeness = "partial"
    old.published_attempt = attempt
    old.save()
    assert shared_enhancement(source_bill).pk == old.pk
    card = add_card_summaries([{"bill": {"id": source_bill.pk}}])[0]["bill"]
    assert card["enhancement_id"] == old.pk
    assert card["card_summary"] == sentence["text"]
