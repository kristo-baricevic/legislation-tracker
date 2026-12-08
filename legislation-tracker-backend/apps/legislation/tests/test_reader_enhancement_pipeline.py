# ruff: noqa: F401, F811
import pytest

from apps.legislation.enhancements.providers.base import ProviderResult, ProviderUsage
from apps.legislation.enhancements.reader_targets import snapshot_targets
from apps.legislation.enhancements.serializers import enhancement_payload
from apps.legislation.enhancements.source_packet import (
    PreflightUnavailable,
    build_enhancement_preflight,
)
from apps.legislation.models import BillContract, EvidenceSpan
from apps.legislation.tasks import run_bill_enhancement_attempt
from apps.legislation.tests.test_enhancement_service import (
    enhancement_owner,
    enhancement_settings,
    source_bill,
)
from apps.legislation.tests.test_enhancement_tasks import _pending_attempt


@pytest.mark.django_db(transaction=True)
def test_provider_rejection_keeps_private_reason_with_capture_off(
    source_bill, enhancement_owner, enhancement_settings, monkeypatch, settings,
):
    import json

    import httpx
    from openai import BadRequestError

    from apps.legislation.enhancements.providers.openai import OpenAIEnhancementProvider
    from apps.legislation.models import BillEnhancementDiagnostic

    from .test_enhancement_openai_provider import FakeClientFactory, FakeResponses

    settings.LLM_CLAIM_READER_ENABLED = True
    settings.LLM_DIAGNOSTIC_RETENTION_DAYS = 0
    install_reader(source_bill, count=0)
    error = BadRequestError(
        "SDK dump not for storage",
        response=httpx.Response(400, request=httpx.Request("POST", "https://example.test"),
                                headers={"x-request-id": "req_test8"}),
        body={"error": {"message": "Unsupported response format. Bearer other-secret",
                        "param": "text.format", "code": "invalid_prompt",
                        "input": "never persist the prompt"}},
    )
    provider = OpenAIEnhancementProvider(client_factory=FakeClientFactory(FakeResponses(error=error)))
    monkeypatch.setattr("apps.legislation.tasks.get_provider", lambda _: provider)
    with enhancement_settings:
        attempt = _pending_attempt(enhancement_owner, source_bill)
        run_bill_enhancement_attempt(attempt.pk, attempt.dispatch_token)
    attempt.refresh_from_db()
    step = attempt.steps.get()
    assert attempt.status == step.status == "failed"
    for detail in (step.diagnostics, attempt.failure_detail):
        reason = detail["operator_error"]
        assert reason["message"] == "Unsupported response format. Bearer [redacted]"
        assert reason["parameter"] == "text.format"
        assert reason["stage"] == "extract"
        assert detail["provider_request_id"] == "req_test8"
        assert detail["provider_error_code"] == "invalid_prompt"
        assert "other-secret" not in json.dumps(detail)
        assert "never persist" not in json.dumps(detail)
    assert not BillEnhancementDiagnostic.objects.filter(step=step).exists()
    payload = enhancement_payload(attempt.enhancement, detail=True, viewer=enhancement_owner)
    assert "operator_error" not in json.dumps(payload, default=str)
    assert "Unsupported response format" not in json.dumps(payload, default=str)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("partial", [True, False, "refused_copy"])
@pytest.mark.parametrize("delivery_limit", [1, 20])
def test_partial_claim_reader_publishes_only_supported_money(
    source_bill,
    enhancement_owner,
    enhancement_settings,
    monkeypatch,
    settings,
    partial,
    delivery_limit,
):
    from django.contrib.auth.models import AnonymousUser

    from apps.accounts.dashboard_bill_cards import add_card_summaries
    from apps.legislation.enhancements.shared import shared_enhancement

    settings.LLM_CLAIM_READER_ENABLED = True
    settings.LLM_READER_CALLS_PER_DELIVERY = delivery_limit
    paid_requests = []
    monkeypatch.setattr(
        "apps.legislation.tasks.dispatch_bill_enhancement_attempts.delay", lambda: None
    )
    install_reader(source_bill, count=0)
    doc = source_bill.documents.get()
    doc.extracted_text = "SEC. 1. Grants\nThe city may spend $30 on training. The city must publish a report."
    doc.save()

    class Provider:
        def enhance_bill(self, *, request, **kwargs):
            env = request.request_envelope
            stage = env.get("claim_stage")
            assert stage
            assert (
                request.request_bytes not in paid_requests
            ), "A completed step was billed again"
            paid_requests.append(request.request_bytes)
            packet = env["source_packet"]
            if stage == "summary":
                return ProviderResult(
                    {
                        "sentences": [
                            dict(
                                text="The city has to report its work.",
                                claim_ids=list(packet["claims"]),
                            )
                        ]
                    },
                    ProviderUsage(10, 5, 15),
                    "summary",
                    "test",
                )
            if stage == "section_copy":
                if partial == "refused_copy":
                    from apps.legislation.enhancements.providers.base import (
                        ProviderError,
                    )
                    error = ProviderError("provider_request_rejected")
                    error.operator_error = {"code": "invalid_prompt", "stage": stage}
                    raise error
                return ProviderResult(
                    {"edits": [
                        {"id": k, "text": v["text"], "kind": v["money"]["kind"]}
                        for k, v in packet["candidates"].items()
                    ]},
                    ProviderUsage(10, 5, 15), "section-copy", "test",
                )
            if stage in {"summary_audit", "section_audit"}:
                return ProviderResult(
                    {
                        "verdicts": [
                            dict(
                                id=k,
                                status="supported",
                                field="",
                                evidence=v["evidence"],
                            )
                            for k, v in packet["candidates"].items()
                        ],
                        "omitted": [],
                    },
                    ProviderUsage(10, 5, 15),
                    "summary-check",
                    "test",
                )
            owner = packet["owned"][0]
            if stage == "audit":
                out = {
                    "verdicts": [
                        dict(id=k, status="supported", field="", evidence=v["evidence"])
                        for k, v in packet["candidates"].items()
                    ],
                    "omitted": [],
                    "coverage": [
                        dict(owner=key, status="complete") for key in packet["owned"]
                    ],
                }
                if packet.get("coverage_version")==2:
                    del out["omitted"]
                    for row in out["coverage"]:
                        row["explained_by"]=[k for k,c in {**packet["active_explanations"],**packet["candidates"]}.items() if row["owner"] in c["evidence"]]
                        row["remaining_rules"]=["Permission to use $30 for training"] if partial is True else []
                        if row["remaining_rules"]:
                            row["status"]="missing"
                        if packet.get("outstanding_rules"):
                            row["resolutions"]=[]
            else:

                def entry(text, anchor):
                    return dict(
                        owner=owner,
                        anchor=anchor,
                        title="City rule",
                        text=text,
                        evidence=[owner],
                        actor="city",
                        recipient=None,
                        modality="required",
                        money=None,
                        conditions=[],
                        exceptions=[],
                    )

                bad = entry(
                    "The city must spend $900.", "The city may spend $30 on training."
                )
                good = entry(
                    "The city must publish a report.", "The city must publish a report."
                )
                funded = entry(
                    "The city may spend $30 on training.",
                    "The city may spend $30 on training.",
                )
                funded.update(
                    modality="permitted",
                    money=dict(
                        kind="payment",
                        value="30",
                        measure="USD",
                        comparator="at_most",
                        unit=None,
                        period=None,
                        base=None,
                        benchmark=None,
                        recurrence=None,
                        purpose="training",
                    ),
                )
                bad["money"] = {**funded["money"], "value": "900"}
                out = {
                    "claims": (
                        [bad]
                        if stage == "repair"
                        else [bad if partial is True else funded, good]
                    )
                }
            return ProviderResult(out, ProviderUsage(10, 5, 15), "receipt", "test")

    monkeypatch.setattr("apps.legislation.tasks.get_provider", lambda _: Provider())
    with enhancement_settings:
        attempt = _pending_attempt(enhancement_owner, source_bill)
        result = run_bill_enhancement_attempt(attempt.pk, attempt.dispatch_token)
        if delivery_limit == 1:
            assert result == {"status": "pending", "resumable": True}
            for _ in range(10):
                attempt.refresh_from_db()
                result = run_bill_enhancement_attempt(
                    attempt.pk, attempt.dispatch_token
                )
                if result["status"] != "pending":
                    break
    attempt.refresh_from_db()
    assert result["status"] == "succeeded", (
        attempt.failure_detail,
        list(attempt.steps.values_list("status", "diagnostics")),
    )
    shared = shared_enhancement(source_bill)
    assert shared.result_completeness == ("partial" if partial else "complete")
    packet = enhancement_payload(shared, detail=True, viewer=AnonymousUser())
    assert packet["attempts"] == []
    visible = packet["result"]
    assert "$900" not in str(visible)
    assert "claim_inventory" not in visible
    card = add_card_summaries([{"bill": {"id": source_bill.pk}}])[0]["bill"]
    assert card["enhancement_id"] == shared.pk
    if partial == "refused_copy":
        assert shared.result_json["claim_inventory"]["copy_pending"]
        assert visible["summary"][0]["text"] == "The city has to report its work."
        assert visible["source_review"]["financial_items"][0]["text"] == "The city may spend $30 on training."
        assert attempt.steps.filter(status="failed").count() == 1
    elif partial:
        assert visible["summary"][0]["text"] == "The city has to report its work."
        assert visible["summary"][0]["cited_sources"]
        assert "$900" not in card["card_summary"]
        assert (
            visible["source_review"]["policy_changes"][0]["text"]
            == "The city must publish a report."
        )
        assert visible["coverage_gaps"][0]["cited_sources"][0]["start_char"] == 0
        assert visible["coverage_gaps"][0]["possible_money"] is True
        assert "$30" in visible["coverage_gaps"][0]["cited_sources"][0]["quoted_text"]
    else:
        assert (
            card["card_summary"]
            == visible["summary"][0]["text"]
            == "The city has to report its work."
        )
        assert visible["coverage_gaps"] == []
        assert (
            visible["source_review"]["financial_items"][0]["text"]
            == "The city may spend $30 on training."
        )


def install_reader(bill, count=10):
    document = bill.documents.get()
    text = document.extracted_text
    lines = [
        {
            "id": f"line-{i}",
            "display_text": "Publish a report within 90 days.",
            "evidence_paths": [f"line_items[{i}].display_text"],
        }
        for i in range(count)
    ]
    c = BillContract.objects.create(
        bill=bill,
        document=document,
        contract_hash="reader-hash",
        schema_version="2.1-legal-nlp",
        contract_json={
            "schema_version": "2.1-legal-nlp",
            "line_items": lines,
            "financial_items": [],
            "definitions": [],
            "timeline_items": [],
        },
    )
    for i in range(count):
        EvidenceSpan.objects.create(
            bill=bill,
            document=document,
            contract=c,
            field_path=f"line_items[{i}].display_text",
            start_char=0,
            end_char=len(text),
            quoted_text=text,
        )
    bill.latest_contract = c
    bill.save()
    return c


@pytest.mark.django_db
def test_reader_checkpoint_reuses_plan_but_detects_changed_source(
    source_bill, enhancement_owner, enhancement_settings, monkeypatch
):
    from apps.legislation.tasks import _worker_preflight

    install_reader(source_bill)
    with enhancement_settings:
        attempt = _pending_attempt(enhancement_owner, source_bill)
        plan, _, failure = _worker_preflight(attempt)
        assert failure is None

        def forbidden(*args, **kwargs):
            pytest.fail("A checkpoint rebuilt the entire request plan")

        monkeypatch.setattr(
            "apps.legislation.tasks.build_enhancement_preflight", forbidden
        )
        assert _worker_preflight(attempt, cached_preflight=plan)[2] is None
        document = source_bill.documents.get()
        document.extracted_text += "\nA new funding rule."
        document.save()
        assert (
            _worker_preflight(attempt, cached_preflight=plan)[2] == "source_unavailable"
        )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "version",
    ["reader_cache.VALIDATOR_VERSION", "reader_dependencies.CONTEXT_PLANNER_VERSION"],
    ids=["output-validation", "source-ownership"],
)
def test_validation_upgrade_changes_confirmation_identity(
    source_bill, enhancement_settings, monkeypatch, version
):
    install_reader(source_bill, count=0)
    with enhancement_settings:
        before = build_enhancement_preflight(source_bill)
        monkeypatch.setattr(f"apps.legislation.enhancements.{version}", 999)
        after = build_enhancement_preflight(source_bill)
    assert after.request_fingerprint != before.request_fingerprint
    assert after.worker_guard != before.worker_guard


@pytest.mark.django_db
def test_source_compatibility_does_not_depend_on_execution_format(source_bill):
    import hashlib
    from types import SimpleNamespace

    from apps.legislation.enhancements.views import _source_compatible

    c = install_reader(source_bill)
    d = source_bill.documents.get()
    saved = SimpleNamespace(
        source_manifest_json={
            "document_id": d.pk,
            "document_content_hash": hashlib.sha256(
                d.extracted_text.encode()
            ).hexdigest(),
            "contract_id": c.pk,
            "contract_hash": c.contract_hash,
        },
        request_fingerprint="old-format",
        output_schema_version="1.4",
    )
    assert _source_compatible(saved, source_bill)
    saved.source_manifest_json["contract_hash"] = "other"
    assert not _source_compatible(saved, source_bill)


@pytest.mark.django_db
def test_impossible_output_budget_rejected_before_paid_calls(
    source_bill, enhancement_settings
):
    from django.test import override_settings

    install_reader(source_bill)
    with enhancement_settings, override_settings(LLM_READER_MAX_OUTPUT_TOKENS=100):
        with pytest.raises(PreflightUnavailable):
            build_enhancement_preflight(source_bill)


@pytest.mark.django_db
def test_status_freshness_does_not_build_request_plan(
    source_bill, enhancement_settings, monkeypatch
):
    from types import SimpleNamespace

    from django.test import override_settings

    from apps.legislation.enhancements.views import _is_stale

    install_reader(source_bill)
    with enhancement_settings:
        p = build_enhancement_preflight(source_bill)
        saved = SimpleNamespace(
            source_manifest_json=p.source_manifest,
            output_schema_version=p.output_schema_version,
            request_fingerprint=p.request_fingerprint,
            prompt_version=p.prompt_version,
            provider=p.provider,
            requested_model=p.requested_model,
            reasoning_effort=p.reasoning_effort,
        )

        def forbidden(*args, **kwargs):
            pytest.fail("Reading saved status must not rebuild the paid request plan")

        monkeypatch.setattr(
            "apps.legislation.enhancements.views.build_enhancement_preflight", forbidden
        )
        assert not _is_stale(saved, source_bill)
        with override_settings(LLM_READER_MAX_OUTPUT_TOKENS=12000):
            assert _is_stale(saved, source_bill)
        source_bill.latest_contract.contract_hash = "changed"
        assert _is_stale(saved, source_bill)
