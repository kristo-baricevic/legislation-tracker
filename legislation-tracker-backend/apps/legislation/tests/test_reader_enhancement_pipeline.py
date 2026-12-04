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


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("financial", [False, True, "project_threshold"])
def test_financial_repair_pipeline_publishes_corrected_classification_or_explanation(
    source_bill, enhancement_owner, enhancement_settings, monkeypatch, financial
):
    from apps.legislation.tests.test_financial_coverage_repair import PASSAGE

    install_reader(source_bill, count=0)
    document = source_bill.documents.get()
    document.extracted_text = (
        "SEC. 1. Applications\n" + PASSAGE
        if not financial
        else "SEC. 1. Training\nThe Secretary shall reserve 5 percent of grant funds for training."
    )
    if financial == "project_threshold":
        document.extracted_text = "SEC. 1. Labor\nFor projects costing at least $25 million, contractors must consent to a project labor agreement."
    document.save()
    calls = []

    class Provider:
        def enhance_bill(self, *, request, **kwargs):
            calls.append(request.request_envelope)
            ref = request.source_snapshot[0]["source_ref"]
            quote = {"source_ref": ref, "quote_id": "p0001"}
            text = (
                "The Secretary must review qualifying housing applications promptly."
                if not financial
                else "The Secretary must reserve 5 percent of grant funds for training."
            )
            if financial == "project_threshold":
                text = "Contractors must consent to a project labor agreement for projects costing at least $25 million."
            if request.request_envelope.get("source_review"):
                repaired = request.request_envelope.get("financial_coverage_repair")
                if repaired:
                    assert (
                        request.request_envelope["source_packet"][
                            "financial_coverage_repair"
                        ]
                        == repaired
                    )
                    assert repaired["passages"][0]["source_ref"] == ref
                    assert repaired["passages"][0]["quote_id"] == "p0001"
                    assert repaired["passages"][0]["financial_required"] is bool(
                        financial
                    )
                output = {
                    "financial_items": (
                        [
                            {
                                "label": (
                                    "Project threshold"
                                    if financial == "project_threshold"
                                    else "Training"
                                ),
                                "amount_display": (
                                    "At least $25 million"
                                    if financial == "project_threshold"
                                    else "5%"
                                ),
                                "text": text,
                                "fiscal_years": [],
                                "source_quotes": [quote],
                            }
                        ]
                        if financial and repaired
                        else []
                    ),
                    "additional_changes": [],
                    "money_checks": {
                        ref
                        + ":p0001": (
                            "financial"
                            if (financial and repaired)
                            or (not repaired and financial != "project_threshold")
                            else "not_financial"
                        )
                    },
                    "policy_checks": {ref + ":p0001": "explained"},
                    "policy_changes": [
                        {
                            "title": "Training" if financial else "Review applications",
                            "text": text,
                            "source_quotes": [quote],
                        }
                    ],
                }
            else:
                output = {
                    "schema_version": "1.4",
                    "summary": [{"text": text, "source_quotes": [quote]}],
                    "explanations": [],
                }
            return ProviderResult(
                output, ProviderUsage(10, 5, 15), "test-repair", "test"
            )

    monkeypatch.setattr("apps.legislation.tasks.get_provider", lambda _: Provider())
    with enhancement_settings:
        attempt = _pending_attempt(enhancement_owner, source_bill)
        outcome = run_bill_enhancement_attempt(attempt.pk, attempt.dispatch_token)
    assert outcome["status"] == "succeeded"
    attempt.enhancement.refresh_from_db()
    review = attempt.enhancement.result_json["source_review"]
    assert len(review["financial_items"]) == int(bool(financial))
    assert review["policy_changes"]
    assert len([r for r in calls if r.get("source_review")]) == 2


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("failure", ["once", "persistent", "timeout", "policy"])
def test_reader_recovers_one_explicit_server_error_or_targeted_policy_gap(
    source_bill, enhancement_owner, enhancement_settings, monkeypatch, failure
):
    from apps.legislation.enhancements.providers.base import ProviderError

    install_reader(source_bill, count=0)
    requests = []

    class Provider:
        def enhance_bill(self, *, request, **kwargs):
            requests.append(request)
            env = request.request_envelope
            ref = request.source_snapshot[0]["source_ref"]
            quote = {"source_ref": ref, "quote_id": "p0001"}
            text = "The Secretary must publish a report within 90 days."
            if env.get("source_review"):
                if failure != "policy" and (
                    failure != "once" or not env.get("provider_server_retry")
                ):
                    raise ProviderError(
                        (
                            "outcome_unknown"
                            if failure == "timeout"
                            else "provider_unavailable"
                        ),
                        outcome_unknown=failure == "timeout",
                        validation_code=(
                            "provider_timeout" if failure == "timeout" else ""
                        ),
                        validation_detail=(
                            {}
                            if failure == "timeout"
                            else {
                                "provider_http_status": 500,
                                "provider_error_code": "server_error",
                            }
                        ),
                    )
                repaired = env.get("source_packet", {}).get("policy_coverage_repair")
                if repaired:
                    assert repaired["passages"][0]["quote_id"] == "p0001"
                output = {
                    "financial_items": [],
                    "additional_changes": [],
                    "money_checks": {},
                    "policy_checks": {ref + ":p0001": "explained"},
                    "policy_changes": (
                        []
                        if failure == "policy" and not repaired
                        else [
                            {
                                "title": "Publish a report",
                                "text": text,
                                "source_quotes": [quote],
                            }
                        ]
                    ),
                }
            else:
                output = {
                    "schema_version": "1.4",
                    "summary": [{"text": text, "source_quotes": [quote]}],
                    "explanations": [],
                }
            return ProviderResult(output, ProviderUsage(10, 5, 15), "test", "test")

    monkeypatch.setattr("apps.legislation.tasks.get_provider", lambda _: Provider())
    with enhancement_settings:
        attempt = _pending_attempt(enhancement_owner, source_bill)
        outcome = run_bill_enhancement_attempt(attempt.pk, attempt.dispatch_token)
    attempt.enhancement.refresh_from_db()
    if failure in {"once", "policy"}:
        assert outcome["status"] == "succeeded"
        assert attempt.enhancement.result_json["source_review"]["policy_changes"]
        assert len(requests) == 3
    else:
        assert outcome["status"] == (
            "outcome_unknown" if failure == "timeout" else "failed"
        )
        assert attempt.enhancement.result_json is None
        assert len(requests) == (1 if failure == "timeout" else 2)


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


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("asserts_duty_to_award", [False, True])
def test_discovery_publishes_new_money_with_citations_when_nlp_found_none(
    source_bill,
    enhancement_owner,
    enhancement_settings,
    monkeypatch,
    asserts_duty_to_award,
):
    c = install_reader(source_bill)
    document = source_bill.documents.get()
    document.extracted_text = (
        "SEC. 1. Housing\nThe first housing grant shall be $100,000,000."
    )
    document.save()
    c.contract_json.update(line_items=[], financial_items=[])
    c.save()

    class Provider:
        def enhance_bill(self, *, request, **kwargs):
            if request.request_envelope.get("policy_compilation"):
                pytest.fail("Grouping must not make another paid prose-rewrite call")
            source = request.source_snapshot[0]
            quote = {"source_ref": source["source_ref"], "quote_id": "p0001"}
            if request.request_envelope.get("source_review"):
                output = {
                    "financial_items": [
                        {
                            "label": "Housing grants",
                            "amount_display": "$100 million",
                            "text": "The first housing grant must be $100 million.",
                            "fiscal_years": [],
                            "source_quotes": [quote],
                        }
                    ],
                    "additional_changes": [],
                    "money_checks": {source["source_ref"] + ":p0001": "financial"},
                    "policy_changes": [
                        {
                            "title": "Help build homes",
                            "text": (
                                "The government must provide a $100 million first housing grant."
                                if asserts_duty_to_award
                                else "The bill sets the first housing grant at $100 million."
                            ),
                            "source_quotes": [quote],
                        }
                    ],
                    "policy_checks": {source["source_ref"] + ":p0001": "explained"},
                }
            else:
                output = {
                    "schema_version": "1.4",
                    "summary": [
                        {
                            "text": "The bill sets the first housing grant at $100 million.",
                            "source_quotes": [quote],
                        }
                    ],
                    "explanations": [],
                }
            return ProviderResult(output, ProviderUsage(10, 5, 15), "review", "test")

    monkeypatch.setattr("apps.legislation.tasks.get_provider", lambda _: Provider())
    with enhancement_settings:
        attempt = _pending_attempt(enhancement_owner, source_bill)
        outcome = run_bill_enhancement_attempt(attempt.pk, attempt.dispatch_token)
    if asserts_duty_to_award:
        assert outcome["status"] == "failed"
        attempt.enhancement.refresh_from_db()
        assert attempt.enhancement.result_json is None
        return
    assert outcome["status"] == "succeeded"
    attempt.enhancement.refresh_from_db()
    result = enhancement_payload(attempt.enhancement, detail=True)["result"]
    assert result["explanations"] == []
    money = result["source_review"]["financial_items"]
    assert money[0]["amount_display"] == "$100 million"
    assert "$100,000,000" in money[0]["cited_sources"][0]["quoted_text"]
    assert money[0]["cited_sources"][0]["start_char"] == 0
    policy = result["source_review"]["policy_changes"]
    assert policy[0]["title"] == "Help build homes"
    assert "policy_drafts" not in result["source_review"]
    assert "$100,000,000" in policy[0]["cited_sources"][0]["quoted_text"]
    with enhancement_settings:
        reuse = build_enhancement_preflight(source_bill)
        fresh = build_enhancement_preflight(source_bill, reuse_publication=False)
        assert fresh.request_fingerprint != reuse.request_fingerprint
        assert not fresh.reader_reuse
        assert any(
            batch.request_envelope.get("source_review")
            for batch in fresh.reader_batches
        )
    assert (
        reuse.reader_reuse["source_review"]["financial_items"]
        == attempt.enhancement.result_json["source_review"]["financial_items"]
    )
    assert (
        reuse.reader_reuse["source_review"]["policy_changes"]
        == attempt.enhancement.result_json["source_review"]["policy_drafts"]
    )
    assert not any(
        r.request_envelope.get("source_review") for r in reuse.reader_batches
    )
    from django.test import override_settings

    with enhancement_settings, override_settings(LLM_READER_MAX_CALLS=2):
        cached = build_enhancement_preflight(source_bill)
    assert cached.source_manifest["budget"]["planned_calls"] == 1
    with enhancement_settings, override_settings(LLM_READER_MAX_CALLS=1):
        cached = build_enhancement_preflight(source_bill)
    assert cached.source_manifest["budget"]["planned_calls"] == 1
    assert cached.source_manifest["budget"]["maximum_calls"] == 1

    from rest_framework.test import APIClient

    from apps.legislation.models import BillEnhancementAttempt

    client = APIClient()
    client.force_authenticate(enhancement_owner)
    url = f"/api/bills/{source_bill.pk}/enhancements/"
    with enhancement_settings:
        estimate = client.get(url + "estimate/?rerun=1").data
        body = {
            key: estimate[key]
            for key in (
                "source_fingerprint",
                "request_fingerprint",
                "credential_revision",
                "rerun_after",
            )
        }
        assert estimate["aggregate_budget"]["planned_calls"] > 1
        created = client.post(url, body, format="json")
        assert created.status_code == 202
        rerun = BillEnhancementAttempt.objects.get(enhancement_id=created.data["id"])
        assert (
            run_bill_enhancement_attempt(rerun.pk, rerun.dispatch_token)["status"]
            == "succeeded"
        )
        assert rerun.steps.filter(status="validated").count() > 1


@pytest.mark.django_db
def test_reader_preflight_pins_contract_and_exposes_all_targets(
    source_bill, enhancement_settings
):
    from django.test import override_settings

    c = install_reader(source_bill)
    with enhancement_settings:
        p = build_enhancement_preflight(source_bill)
        assert p.output_schema_version == "1.4"
        assert p.source_manifest["reader"]["selected_count"] == 10
        assert p.source_manifest["reader"]["unavailable_count"] == 0
        assert len(p.reader_batches) == 2
        assert p.reader_batches[-1].request_envelope["source_review"]
        # Shared enclosing text appears once per request, not once per target.
        assert len(p.reader_batches[0].source_snapshot) == 1
        assert len(snapshot_targets(p.reader_batches[0].source_snapshot)) == 10
        rules = p.reader_batches[0].request_envelope["source_packet"][
            "target_citations"
        ]
        assert {r["target_id"] for r in rules} == {
            t["target_id"]
            for t in snapshot_targets(p.reader_batches[0].source_snapshot)
        }
        assert all(
            r["allowed_source_refs"]
            == [p.reader_batches[0].source_snapshot[0]["source_ref"]]
            for r in rules
        )
        assert all(r["own_evidence"] for r in rules)
        assert p.source_manifest["budget"]["planned_calls"] == 3
        assert p.source_manifest["budget"]["maximum_calls"] == 11
        assert p.reader_batches[0].request_envelope["max_output_tokens"] >= 8000
        assert (
            p.source_manifest["budget"]["maximum_output"]
            == sum(
                r.request_envelope["max_output_tokens"] for r in (p, *p.reader_batches)
            )
            + 8 * 24000
        )
        wire_source = p.request_envelope["source_packet"]["sources"][0]
        assert "citation_passages" in wire_source
        assert "quoted_text" not in wire_source  # Do not send the text twice.
        assert wire_source["citation_passages"][0]["quote_id"] == "p0001"
        c.contract_hash = "new-contract"
        c.save()
        assert (
            build_enhancement_preflight(source_bill).source_fingerprint
            != p.source_fingerprint
        )
        with (
            override_settings(LLM_READER_MAX_CALLS=1),
            pytest.raises(PreflightUnavailable),
        ):
            build_enhancement_preflight(source_bill)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "mode",
    [
        "success",
        "split",
        "policy_repair",
        "missing",
        "revoked",
        "changed",
        "yield",
        "policy_repair_yield",
        "policy_repair_period",
        "policy_repair_period_yield",
        "policy_repair_pattern",
        "policy_repair_pattern_yield",
        "policy_repair_language",
        "policy_repair_language_yield",
        "policy_repair_language_persistent",
        "split_yield",
        "split_deep_yield",
        "summary_repair",
        "summary_repair_yield",
        "summary_bad",
        "summary_truncated",
    ],
)
def test_reader_pipeline_publishes_only_complete_current_targets(
    source_bill, enhancement_owner, enhancement_settings, monkeypatch, mode
):
    from apps.accounts.models import LLMCredential

    c = install_reader(source_bill)
    requests = []
    confirmed_retry = False

    class Provider:
        def enhance_bill(self, *, request, **kwargs):
            requests.append(request)
            if request.request_envelope.get("policy_compilation"):
                pytest.fail("Grouping must not rewrite accepted explanations")
            if request.request_envelope.get("source_review"):
                ref = request.source_snapshot[0]["source_ref"]
                bad_copy = (
                    "The government must نشر a report within 90 days."
                    if "language" in mode
                    else (
                        "."
                        if "period" in mode
                        else (
                            "Missing sentence ending"
                            if "pattern" in mode
                            else "Cite p0001 for the report."
                        )
                    )
                )
                return ProviderResult(
                    {
                        "financial_items": [],
                        "additional_changes": [],
                        "money_checks": {},
                        "policy_changes": [
                            {
                                "title": (
                                    "Report on the program"
                                    if i == 0
                                    else "Report deadline"
                                ),
                                "text": (
                                    bad_copy
                                    if mode.startswith("policy_repair")
                                    and (
                                        "persistent" in mode
                                        or not request.request_envelope.get(
                                            "policy_retry"
                                        )
                                    )
                                    else "The government must publish a report within 90 days."
                                ),
                                "source_quotes": [
                                    {"source_ref": ref, "quote_id": "p0001"}
                                ],
                            }
                            for i in range(1)
                        ],
                        "policy_checks": {ref + ":p0001": "explained"},
                    },
                    ProviderUsage(10, 5, 15),
                    "review-response",
                    "test",
                )
            targets = snapshot_targets(request.source_snapshot)
            if mode.startswith("split") and (
                len(targets) == 10 or mode == "split_deep_yield" and len(targets) > 3
            ):
                from apps.legislation.enhancements.providers.base import ProviderError

                raise ProviderError(
                    "invalid_output",
                    validation_code="provider_output_limit",
                    usage=ProviderUsage(10, 5, 15),
                )
            output = {"schema_version": "1.4", "summary": [], "explanations": []}
            if not targets:
                s = request.source_snapshot[0]
                if mode == "summary_truncated" and not confirmed_retry:
                    from apps.legislation.enhancements.providers.base import (
                        ProviderError,
                    )

                    raise ProviderError(
                        "invalid_output",
                        validation_code="provider_output_limit",
                        usage=ProviderUsage(10, 5, 15),
                    )
                invalid_summary = (
                    not confirmed_retry
                    and mode.startswith("summary_")
                    and (
                        mode == "summary_bad"
                        or not request.request_envelope.get("summary_repair")
                    )
                )
                output["summary"] = [
                    {
                        "text": (
                            "Provides $999 in grants."
                            if invalid_summary
                            else "Requires a report within 90 days."
                        ),
                        "source_quotes": [
                            {"source_ref": s["source_ref"], "quote_id": "p0001"}
                        ],
                    }
                ]
            for s in request.source_snapshot:
                for t in s.get("reader_targets", []):
                    output["explanations"].append(
                        {
                            "target_id": t["target_id"],
                            "status": "explained",
                            "text": "Publish a report within 90 days.",
                            "unresolved_reason": None,
                            "source_quotes": [
                                {"source_ref": s["source_ref"], "quote_id": "p0001"}
                            ],
                        }
                    )
            if targets and mode == "missing":
                output["explanations"].pop()
            if targets and mode == "revoked":
                LLMCredential.objects.filter(user=enhancement_owner).update(
                    enabled=False
                )
            if targets and mode == "changed":
                c.contract_hash = "changed"
                c.save()
            return ProviderResult(
                output, ProviderUsage(10, 5, 15), "reader-response", "test"
            )

    monkeypatch.setattr("apps.legislation.tasks.get_provider", lambda _: Provider())
    from django.test import override_settings

    with (
        enhancement_settings,
        override_settings(
            LLM_READER_CALLS_PER_DELIVERY=1 if mode.endswith("yield") else 8
        ),
    ):
        a = _pending_attempt(enhancement_owner, source_bill)
        a.dispatch_token = "reader-test"
        a.save()
        outcome = run_bill_enhancement_attempt(a.pk, a.dispatch_token)
        if mode.endswith("yield"):
            assert outcome["status"] == "pending"
            for _ in range(12):
                a.refresh_from_db()
                outcome = run_bill_enhancement_attempt(a.pk, a.dispatch_token)
                if outcome["status"] != "pending":
                    break
    a.refresh_from_db()
    a.enhancement.refresh_from_db()
    if mode == "policy_repair_language_persistent":
        assert outcome["status"] == "failed"
        assert a.failure_detail["code"] == "unsupported_language_in_reader"
        assert a.enhancement.result_json is None
        assert len(requests) == 3  # One target batch, rejected review, one repair.
        assert a.total_tokens == 45
        return
    if mode.startswith("policy_repair") or mode in {
        "success",
        "split",
        "yield",
        "split_yield",
        "split_deep_yield",
        "summary_repair",
        "summary_repair_yield",
    }:
        assert outcome["status"] == "succeeded"
        expected_calls = (
            9
            if mode == "split_deep_yield"
            else (
                5
                if mode.startswith("split")
                else 4 if mode.startswith(("policy_repair", "summary_repair")) else 3
            )
        )
        assert len(requests) == expected_calls
        if "language" in mode:
            reviews = [r for r in requests if r.request_envelope.get("source_review")]
            assert len(reviews) == 2
            assert reviews[0].source_snapshot == reviews[1].source_snapshot
            assert "English" in reviews[1].request_envelope["instructions"]
            assert (
                len([r for r in requests if snapshot_targets(r.source_snapshot)]) == 1
            )
        # The final summary must be based on the completed source review, not
        # a prefix selected before the rest of the bill was processed.
        assert not requests[-1].request_envelope.get("source_review")
        assert requests[-1].request_envelope["source_packet"].get("validated_changes")
        assert a.total_tokens == expected_calls * 15
        assert a.steps.filter(status="validated").count() == (
            6 if mode == "split_deep_yield" else 4 if mode.startswith("split") else 3
        )
        if mode.startswith("split"):
            # Neither rejected parents nor completed children may be sent twice
            # when a later worker delivery resumes the adaptive split tree.
            sent = [
                tuple(t["target_id"] for t in snapshot_targets(r.source_snapshot))
                for r in requests
                if snapshot_targets(r.source_snapshot)
            ]
            assert len(sent) == len(set(sent))
        assert a.enhancement.result_json["source_review"]["reviewed_sources"]
        payload = enhancement_payload(a.enhancement, detail=True)
        assert len(payload["result"]["explanations"]) == 10
        assert payload["result"]["explanations"][0]["contract_id"] == c.pk
        assert payload["result"]["explanations"][0]["cited_sources"]
        assert (
            payload["result"]["summary"][0]["text"]
            == "Requires a report within 90 days."
        )
        assert (
            payload["result"]["source_review"]["policy_changes"][0]["text"]
            == "The government must publish a report within 90 days."
        )
        if mode.startswith("summary_repair"):
            assert (
                requests[-1].request_envelope["summary_repair"]
                == "reader_amount_conflict"
            )
            assert (
                a.steps.filter(status="failed").get().diagnostics["code"]
                == "reader_amount_conflict"
            )
            assert (
                len([r for r in requests if snapshot_targets(r.source_snapshot)]) == 1
            )
            assert (
                len([r for r in requests if r.request_envelope.get("source_review")])
                == 1
            )
    else:
        assert outcome["status"] != "succeeded"
        assert a.enhancement.result_json is None
        retry_summary = mode in {"summary_bad", "summary_truncated"}
        assert len(requests) == (4 if retry_summary else 1)
        if retry_summary:
            from rest_framework.test import APIClient

            from .test_large_bill_staged_flow import _confirmation

            assert a.steps.filter(status="validated").count() == 2
            assert a.steps.filter(status="failed").count() == 2
            terminal = requests[-1].request_envelope
            if mode == "summary_bad":
                assert terminal["summary_repair"] == "reader_amount_conflict"
            else:
                assert (
                    terminal["max_output_tokens"]
                    > requests[-2].request_envelope["max_output_tokens"]
                )
            client = APIClient()
            client.force_authenticate(enhancement_owner)
            with (
                enhancement_settings,
                override_settings(LLM_READER_CALLS_PER_DELIVERY=8),
            ):
                if mode == "summary_truncated":
                    from apps.legislation.enhancements.reader_steps import (
                        DurableReaderProvider,
                    )

                    # Before the fix, each confirmed retry replayed both failed
                    # cache rows, created no paid step and recorded no call key.
                    a.citation_resolution_json.pop("failed_reader_call", None)
                    a.save(update_fields=["citation_resolution_json"])
                    legacy = _confirmation(client, source_bill, a.enhancement_id)
                    with monkeypatch.context() as old:
                        old.setattr(
                            DurableReaderProvider,
                            "_confirmed_failure",
                            None,
                            raising=False,
                        )
                        failed = run_bill_enhancement_attempt(
                            legacy.pk, legacy.dispatch_token
                        )
                    legacy.refresh_from_db()
                    assert failed["status"] == "failed"
                    assert not legacy.steps.exists() and len(requests) == 4
                    legacy.citation_resolution_json.pop("failed_reader_call", None)
                    legacy.save(update_fields=["citation_resolution_json"])
                retry = _confirmation(client, source_bill, a.enhancement_id)
                confirmed_retry = True
                result = run_bill_enhancement_attempt(retry.pk, retry.dispatch_token)
            assert result["status"] == "succeeded"
            retry.enhancement.refresh_from_db()
            assert (
                retry.enhancement.result_json["summary"][0]["text"]
                == "Requires a report within 90 days."
            )
            assert len(requests) == 5 and requests[-1].request_envelope == terminal
            assert list(retry.steps.values_list("status", flat=True)) == ["validated"]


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
def test_output_allowance_splits_batches_without_losing_targets(
    source_bill, enhancement_settings
):
    from django.test import override_settings

    install_reader(source_bill, count=30)
    with enhancement_settings, override_settings(LLM_READER_MAX_OUTPUT_TOKENS=8000):
        small = build_enhancement_preflight(source_bill)
    with enhancement_settings, override_settings(LLM_READER_MAX_OUTPUT_TOKENS=24000):
        large = build_enhancement_preflight(source_bill)
    assert len(small.reader_batches) > len(large.reader_batches)
    small_ids = [
        t["target_id"]
        for b in small.reader_batches
        for t in snapshot_targets(b.source_snapshot)
    ]
    large_ids = [
        t["target_id"]
        for b in large.reader_batches
        for t in snapshot_targets(b.source_snapshot)
    ]
    assert small_ids == large_ids
    assert len(set(small_ids)) == 30
    assert [
        t["facts"]["item"]["member_ids"]
        for b in small.reader_batches
        for t in snapshot_targets(b.source_snapshot)
    ] == [[f"line-{i}"] for i in range(30)]
    assert small.source_manifest["reader"]["unavailable_count"] == 0
    assert small.request_fingerprint != large.request_fingerprint
    assert (
        small.source_manifest["budget"]["maximum_output"]
        == sum(
            r.request_envelope["max_output_tokens"]
            for r in (small, *small.reader_batches)
        )
        + 8 * 8000
    )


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
