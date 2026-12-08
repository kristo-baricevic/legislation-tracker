import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.legislation.enhancements.service import create_enhancement_attempt
from apps.legislation.models import BillEnhancementAttempt

from .test_enhancement_service import (
    _confirmation,
    _valid_credential,
)


@pytest.mark.django_db
@pytest.mark.parametrize("switch_model", [False, True])
def test_large_html_result_is_visible_and_reused_without_an_nlp_contract(
    enhancement_owner, enhancement_settings, source_bill, switch_model
):
    from django.test import override_settings

    from apps.legislation.enhancements.reader_discovery import resolve_discovery
    from apps.legislation.enhancements.source_packet import build_enhancement_preflight

    from .test_reader_financial_integrity import review

    document = source_bill.documents.get()
    document.content_type = "text/html"
    document.object_storage_key = "public-law.html"
    document.extracted_text = "".join(
        f"SEC. {i}. Reports\n"
        + "".join(
            f"The agency shall publish report {i}-{j} for the public.\n"
            for j in range(100)
        )
        for i in range(12)
    )
    document.save()
    other = get_user_model().objects.create_user(username="html-reader")
    client = APIClient()
    client.force_authenticate(other)

    with (
        enhancement_settings,
        override_settings(
            LLM_ENHANCEMENT_MAX_ESTIMATED_INPUT_TOKENS=50000, LLM_READER_MAX_CALLS=0
        ),
    ):
        credential = _valid_credential(enhancement_owner)
        confirmation = _confirmation(source_bill, credential)
        saved = create_enhancement_attempt(
            user=enhancement_owner, bill=source_bill, confirmed=confirmation
        ).enhancement
        plan = build_enhancement_preflight(source_bill)
        assert plan.output_schema_version == "1.4"
        assert plan.source_manifest["contract_id"] is None
        sources, output = review()
        saved.source_snapshot_json = sources
        saved.result_json = {
            "schema_version": "1.4",
            "summary": [],
            "explanations": [],
            "source_review": {
                "reviewed_sources": [s["source_ref"] for s in sources],
                **resolve_discovery(output, sources),
            },
        }
        saved.status = "succeeded"
        saved.save()
        response = client.get(f"/api/bills/{source_bill.pk}/enhancements/latest/")
        assert response.status_code == 200
        assert response.data["source_compatible"] is True
        assert response.data["active_reader"]["id"] == saved.pk
        assert response.data["active_reader"]["result"]["source_review"][
            "financial_items"
        ]
        visitor = APIClient()
        public = visitor.get(f"/api/bills/{source_bill.pk}/reader/")
        assert public.status_code == 200
        assert public.data["result"] == response.data["active_reader"]["result"]
        assert public.data["latest_attempt"] is None and public.data["attempts"] == []
        assert all(value is None for value in public.data["usage"].values())
        assert visitor.get(
            f"/api/bills/{source_bill.pk}/enhancements/latest/"
        ).status_code in (401, 403)
        reused = create_enhancement_attempt(
            user=other, bill=source_bill, confirmed=confirmation
        )
        assert not reused.created
        assert reused.enhancement.pk == saved.pk
        assert BillEnhancementAttempt.objects.count() == 1

        client.force_authenticate(enhancement_owner)
        url = f"/api/bills/{source_bill.pk}/enhancements/"
        estimate = client.get(url + "estimate/?rerun=1").data
        assert estimate["can_enhance"] and estimate["rerun_after"] == saved.pk
        body = {
            key: estimate[key]
            for key in (
                "source_fingerprint",
                "request_fingerprint",
                "credential_revision",
                "rerun_after",
            )
        }
        assert (
            client.post(
                url,
                {**body, "request_fingerprint": confirmation["request_fingerprint"]},
                format="json",
            ).status_code
            == 409
        )
        rerun = client.post(url, body, format="json")
        assert rerun.status_code == 202 and rerun.data["id"] != saved.pk
        assert rerun.data["active_reader"]["id"] == saved.pk
        assert client.get(url + "latest/").data["id"] == rerun.data["id"]
        assert client.post(url, body, format="json").data["id"] == rerun.data["id"]
        assert BillEnhancementAttempt.objects.count() == 2
        job = BillEnhancementAttempt.objects.get(enhancement_id=rerun.data["id"])
        job.status = job.enhancement.status = "paused"
        job.save()
        job.enhancement.save()
        latest = client.get(url + "latest/").data
        assert (latest["id"], latest["active_reader"]["id"]) == (
            job.enhancement_id,
            saved.pk,
        )
        if switch_model:
            with override_settings(
                LLM_READER_MODEL_CAPACITIES={"openai/alternate": {}}
            ):
                credential.selected_model = credential.validated_model = "alternate"
                credential.save()
                fresh = client.get(url + "estimate/").data
                assert fresh["can_enhance"] and fresh["matching_enhancement"] is None
                assert fresh["rerun_after"] == job.enhancement_id
                created = client.post(
                    url, {key: fresh[key] for key in body}, format="json"
                )
                assert (
                    created.status_code == 202
                    and created.data["requested_model"] == "alternate"
                )
            return
        resume = client.get(url + "estimate/").data
        assert resume["matching_enhancement"]["id"] == job.enhancement_id
        resumed = client.post(
            url + f"{job.enhancement_id}/retry/",
            {key: resume[key] for key in body},
            format="json",
        )
        assert resumed.status_code == 202 and resumed.data["id"] == job.enhancement_id
        assert resumed.data["active_reader"]["id"] == saved.pk

        from apps.legislation.models import BillEnhancementCallCache

        reservation = BillEnhancementCallCache.objects.create(fingerprint="a" * 64)
        continuation = job.enhancement.attempts.latest("sequence")
        continuation.status = job.enhancement.status = "outcome_unknown"
        continuation.citation_resolution_json = {"blocked_reservation": reservation.pk}
        continuation.save()
        job.enhancement.save()
        client.force_authenticate(other)
        _valid_credential(other)
        assert (
            client.get(url + "estimate/?rerun=1").data["unavailable_reason"]
            == "reconciliation_required"
        )
        blocked = client.post(
            url, {**body, "rerun_after": job.enhancement_id}, format="json"
        )
        assert (
            blocked.status_code == 409
            and blocked.data["error"] == "reconciliation_required"
        )


def test_reader_discovery_rejects_unsourced_arabic_word():
    from jsonschema import ValidationError

    from apps.legislation.enhancements.reader_discovery import resolve_discovery

    from .test_reader_financial_integrity import review

    sources, output = review()
    output["financial_items"][0]["text"] = "Applies on or بعد?"
    with pytest.raises(ValidationError, match="Arabic word"):
        resolve_discovery(output, sources)


@pytest.mark.django_db
def test_old_success_with_wrong_money_cannot_bypass_new_validation(
    enhancement_owner, enhancement_settings, source_bill
):
    from apps.legislation.enhancements.reader_discovery import resolve_discovery
    from apps.legislation.enhancements.shared import shared_enhancement

    from .test_reader_enhancement_pipeline import install_reader
    from .test_reader_financial_integrity import review

    install_reader(source_bill, count=0)
    sources, output = review()
    with enhancement_settings:
        credential = _valid_credential(enhancement_owner)
        saved = create_enhancement_attempt(
            user=enhancement_owner,
            bill=source_bill,
            confirmed=_confirmation(source_bill, credential),
        ).enhancement
        resolved = resolve_discovery(output, sources)
        saved.source_snapshot_json = sources
        saved.status = "succeeded"
        saved.result_json = {
            "schema_version": "1.4",
            "summary": [],
            "explanations": [],
            "source_review": {"reviewed_sources": ["src_0001"], **resolved},
        }
        saved.result_json["source_review"]["financial_items"][0][
            "amount_display"
        ] = "$1 billion"
        saved.save()
        assert shared_enhancement(source_bill, include_active=False) is None
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as queries:
            assert shared_enhancement(source_bill, include_active=False) is None
        # A cached validation verdict must not reload or serialize either large JSON field.
        assert not any(
            '"legislation_billenhancement"."source_snapshot_json"'
            in q["sql"].split(" FROM ")[0]
            or '"legislation_billenhancement"."result_json"'
            in q["sql"].split(" FROM ")[0]
            for q in queries
        )
        client = APIClient()
        client.force_authenticate(enhancement_owner)
        for suffix in ("latest/", f"{saved.pk}/"):
            response = client.get(f"/api/bills/{source_bill.pk}/enhancements/{suffix}")
            assert response.status_code == 200
            assert response.data["result"] is None
            assert response.data["active_reader"] is None


@pytest.mark.django_db
def test_saved_policy_drafts_are_repaired_before_validation(
    enhancement_owner, enhancement_settings, source_bill
):
    from copy import deepcopy

    from apps.legislation.enhancements.reader_discovery import (
        discovery_sources,
        resolve_discovery,
    )
    from apps.legislation.enhancements.serializers import enhancement_payload
    from apps.legislation.enhancements.shared import shared_enhancement

    from .test_reader_enhancement_pipeline import install_reader

    install_reader(source_bill, count=0)
    sources = discovery_sources(
        "SEC. 1. Schools\nThe Secretary may provide services to eligible schools.", 1
    )
    sources[0]["policy_review"] = True
    review = resolve_discovery(
        {
            "financial_items": [],
            "additional_changes": [],
            "money_checks": {},
            "policy_checks": {"src_0001:p0001": "explained"},
            "policy_changes": [
                {
                    "title": "School services",
                    "text": "The Secretary may provide services to eligible schools.",
                    "source_quotes": [{"source_ref": "src_0001", "quote_id": "p0001"}],
                }
            ],
        },
        sources,
    )
    review["reviewed_sources"] = ["src_0001"]
    review["policy_drafts"] = deepcopy(review["policy_changes"])
    review["policy_changes"][0][
        "text"
    ] = "The Secretary must provide services to every school."
    with enhancement_settings:
        credential = _valid_credential(enhancement_owner)
        saved = create_enhancement_attempt(
            user=enhancement_owner,
            bill=source_bill,
            confirmed=_confirmation(source_bill, credential),
        ).enhancement
        saved.source_snapshot_json = sources
        saved.status = "succeeded"
        saved.result_json = {
            "schema_version": "1.4",
            "summary": [],
            "explanations": [],
            "source_review": review,
        }
        saved.save()
        reusable = shared_enhancement(source_bill, include_active=False)
        assert reusable is not None
        result = enhancement_payload(reusable, detail=True, viewer=enhancement_owner)[
            "result"
        ]
        assert (
            result["source_review"]["policy_changes"][0]["text"]
            == review["policy_drafts"][0]["text"]
        )
        saved.refresh_from_db()
        assert (
            saved.result_json["source_review"]["policy_changes"][0]["text"]
            == review["policy_changes"][0]["text"]
        )


@pytest.mark.django_db
def test_two_users_share_one_pending_paid_job(
    enhancement_owner, enhancement_settings, source_bill
):
    other = get_user_model().objects.create_user(username="shared-reader")
    with enhancement_settings:
        credential = _valid_credential(enhancement_owner)
        confirmation = _confirmation(source_bill, credential)
        first = create_enhancement_attempt(
            user=enhancement_owner, bill=source_bill, confirmed=confirmation
        )
        second = create_enhancement_attempt(
            user=other, bill=source_bill, confirmed=confirmation
        )
    assert second.created is False
    assert second.enhancement.pk == first.enhancement.pk
    assert BillEnhancementAttempt.objects.count() == 1


@pytest.mark.django_db
def test_changed_bill_text_is_not_reused(
    enhancement_owner, enhancement_settings, source_bill
):
    other = get_user_model().objects.create_user(username="new-version-reader")
    with enhancement_settings:
        owner_key = _valid_credential(enhancement_owner)
        first = create_enhancement_attempt(
            user=enhancement_owner,
            bill=source_bill,
            confirmed=_confirmation(source_bill, owner_key),
        )
        document = source_bill.documents.get()
        document.extracted_text += " The report must be public."
        document.save()
        other_key = _valid_credential(other)
        second = create_enhancement_attempt(
            user=other,
            bill=source_bill,
            confirmed=_confirmation(source_bill, other_key),
        )
    assert second.created
    assert second.enhancement.pk != first.enhancement.pk


@pytest.mark.django_db
def test_failed_output_is_not_reused_and_cannot_spend_another_users_key(
    enhancement_owner, enhancement_settings, source_bill
):
    other = get_user_model().objects.create_user(username="retry-reader")
    client = APIClient()
    client.force_authenticate(other)
    with enhancement_settings:
        credential = _valid_credential(enhancement_owner)
        confirmation = _confirmation(source_bill, credential)
        first = create_enhancement_attempt(
            user=enhancement_owner, bill=source_bill, confirmed=confirmation
        )
        first.enhancement.status = "failed"
        first.enhancement.save()
        response = client.post(
            f"/api/bills/{source_bill.pk}/enhancements/{first.enhancement.pk}/retry/",
            confirmation,
            format="json",
        )
        assert response.status_code == 404
        assert (
            client.get(f"/api/bills/{source_bill.pk}/enhancements/latest/").status_code
            == 404
        )
        other_key = _valid_credential(other)
        second = create_enhancement_attempt(
            user=other,
            bill=source_bill,
            confirmed=_confirmation(source_bill, other_key),
        )
    assert second.created
    assert second.attempt.credential_id == other_key.pk


@pytest.mark.django_db
def test_shared_result_needs_no_key_and_hides_payer_history(
    enhancement_owner, enhancement_settings, source_bill
):
    other = get_user_model().objects.create_user(username="shared-reader")
    client = APIClient()
    client.force_authenticate(other)
    with enhancement_settings:
        credential = _valid_credential(enhancement_owner)
        confirmation = _confirmation(source_bill, credential)
        first = create_enhancement_attempt(
            user=enhancement_owner, bill=source_bill, confirmed=confirmation
        )
        from apps.legislation.enhancements.reader_batches import execute_reader_batches
        from apps.legislation.enhancements.source_packet import build_enhancement_preflight
        from .test_product_claim_reader import OfflineModel

        saved = first.enhancement
        saved.status = "succeeded"
        saved.result_completeness = "complete"
        saved.published_attempt = first.attempt
        saved.result_json = execute_reader_batches(
            build_enhancement_preflight(source_bill),
            OfflineModel(),
            "test",
            lambda *_: None,
        ).output
        saved.save()
        second = create_enhancement_attempt(
            user=other, bill=source_bill, confirmed=confirmation
        )
        response = client.get(f"/api/bills/{source_bill.pk}/enhancements/latest/")
        estimate = client.get(f"/api/bills/{source_bill.pk}/enhancements/estimate/")
    assert not second.created
    assert response.status_code == 200
    assert response.data["result"]["summary"][0]["text"] == saved.result_json["summary"][0]["text"]
    assert response.data["attempts"] == []
    assert response.data["latest_attempt"] is None
    assert "credential_revision" not in str(response.data)
    assert estimate.data["matching_enhancement"]["id"] == saved.pk
    assert not estimate.data["can_enhance"]
    assert BillEnhancementAttempt.objects.count() == 1
    enhancement_owner.delete()
    saved.refresh_from_db()
    assert saved.user_id is None
    assert (
        client.get(f"/api/bills/{source_bill.pk}/enhancements/latest/").data["result"][
            "summary"
        ][0]["text"]
        == saved.result_json["summary"][0]["text"]
    )


@pytest.mark.django_db
@pytest.mark.parametrize("basis,valid", [("total", True), ("remaining", False)])
def test_old_cache_cannot_preserve_a_swapped_percentage_decision(
    source_bill, basis, valid
):
    from hashlib import sha256

    from apps.legislation.enhancements.shared import _reader_result_valid
    from apps.legislation.models import BillEnhancement, BillProcessingCache

    quote = "Reserve 2% of the total appropriation for grants and 20% of the remaining appropriation for implementation."
    saved = BillEnhancement.objects.create(
        bill=source_bill,
        status="succeeded",
        source_fingerprint="source",
        output_schema_version="1.4",
        source_snapshot_json=[
            {
                "source_ref": "src_0001",
                "quoted_text": quote,
                "text_sha256": sha256(quote.encode()).hexdigest(),
            }
        ],
        result_json={
            "schema_version": "1.4",
            "summary": [
                {
                    "text": f"Reserve 2% of the {basis} appropriation for grants.",
                    "source_quotes": [{"source_ref": "src_0001", "quote": quote}],
                }
            ],
            "explanations": [],
        },
    )
    # 1ca8ad0's actual public validation key and its opposite decisions on these rows.
    old_key = sha256(
        f"bill-validation:projection-10:source:1.4:2:{saved.validation_digest}".encode()
    ).hexdigest()
    BillProcessingCache.objects.create(
        pk=old_key, kind="reader-validation", result_json={"valid": not valid}
    )
    assert _reader_result_valid(saved) is valid


@pytest.mark.django_db
@pytest.mark.parametrize(
    "source,prose,valid,projection",
    [
        (
            "The Secretary shall allocate $2 million of the amounts authorized to be appropriated under section 3 for hospital grants.",
            "The Secretary shall allocate $2 million for hospital grants.",
            True,
            11,
        ),
        (
            "Reserve not less than 20 percent of the total amount appropriated to carry out this Act for a fiscal year and not reserved under section 4.",
            "Reserve 20% of the total appropriation.",
            False,
            11,
        ),
        (
            "There is authorized to be appropriated $100 for grants. There is appropriated $100 for salaries.",
            "The bill appropriates $100 for grants.",
            False,
            14,
        ),
        (
            "The Secretary shall spend $100 for grants only if Congress appropriates $100.",
            "The Secretary shall spend $100 for grants.",
            False,
            14,
        ),
        (
            "The bill appropriates $100 for salaries, and the Secretary shall spend $200 for grants only if Congress appropriates $200.",
            "The bill appropriates $100 for salaries.",
            True,
            15,
        ),
        (
            "There is authorized to be appropriated $100 for grants. There is appropriated $100 for salaries.",
            "The bill authorizes $100 for travel.",
            False,
            15,
        ),
        (
            "There is appropriated $100 for grants.",
            "The Secretary must spend $100 for grants.",
            False,
            16,
        ),
        (
            "There is authorized to be appropriated $100 for grants.",
            "The bill provides $100 for grants.",
            False,
            16,
        ),
        (
            "There is appropriated at most $100 for grants.",
            "The bill appropriates exactly $100 for grants.",
            False,
            16,
        ),
    ],
)
def test_old_cache_rechecks_financial_qualifiers(
    source_bill, source, prose, valid, projection
):
    from hashlib import sha256

    from apps.legislation.enhancements.shared import _reader_result_valid
    from apps.legislation.models import BillEnhancement, BillProcessingCache

    saved = BillEnhancement.objects.create(
        bill=source_bill,
        status="succeeded",
        source_fingerprint="financial-source",
        output_schema_version="1.4",
        source_snapshot_json=[
            {
                "source_ref": "src_0001",
                "quoted_text": source,
                "text_sha256": sha256(source.encode()).hexdigest(),
            }
        ],
        result_json={
            "schema_version": "1.4",
            "explanations": [],
            "summary": [
                {
                    "text": prose,
                    "source_quotes": [{"source_ref": "src_0001", "quote": source}],
                }
            ],
        },
    )
    previous = sha256(
        f"bill-validation:projection-{projection}:{saved.source_fingerprint}:1.4:2:{saved.validation_digest}".encode()
    ).hexdigest()
    BillProcessingCache.objects.create(
        pk=previous, kind="reader-validation", result_json={"valid": not valid}
    )
    assert _reader_result_valid(saved) is valid


@pytest.mark.django_db
def test_newer_partial_claim_reader_beats_older_legacy_none_completeness(
    source_bill, enhancement_owner, enhancement_settings, settings
):
    from datetime import timedelta

    from apps.accounts.dashboard_bill_cards import add_card_summaries
    from apps.legislation.enhancements import claim_execution as ce
    from apps.legislation.enhancements.shared import shared_enhancement
    from apps.legislation.models import BillEnhancement
    from apps.legislation.tasks import _worker_preflight
    from apps.legislation.tests.test_enhancement_tasks import _pending_attempt
    from apps.legislation.tests.test_product_claim_reader import OfflineModel, run
    from apps.legislation.tests.test_reader_enhancement_pipeline import install_reader

    settings.LLM_CLAIM_READER_ENABLED = True
    install_reader(source_bill, count=0)
    doc = source_bill.documents.get()
    doc.extracted_text = (
        "(a) Schools must file reports.\n(b) Cities must publish budgets."
    )
    doc.save()
    with enhancement_settings:
        attempt = _pending_attempt(enhancement_owner, source_bill)
        plan, _, failure = _worker_preflight(attempt)
        assert failure is None

    legacy = BillEnhancement.objects.create(
        bill=source_bill,
        user=enhancement_owner,
        status="succeeded",
        result_completeness="none",
        prompt_version="reader-6-brief-wire",
        output_schema_version="1.4",
        source_fingerprint="legacy-fingerprint",
        source_manifest_json={
            "document_id": doc.pk,
            "document_content_hash": doc.reader_text_hash,
            "contract_id": plan.source_manifest["contract_id"],
            "contract_hash": plan.source_manifest["contract_hash"],
        },
        source_snapshot_json=[],
        result_json={"schema_version": "1.4", "summary": [], "explanations": []},
    )
    BillEnhancement.objects.filter(pk=legacy.pk).update(
        created_at=attempt.enhancement.created_at - timedelta(days=20)
    )

    partial_result = run(plan, OfflineModel("src_0001:p0001.2"))
    newer = attempt.enhancement
    newer.source_snapshot_json = plan.source_snapshot
    newer.result_json = partial_result
    newer.status = "succeeded"
    newer.result_completeness = "partial"
    newer.published_attempt = attempt
    newer.save()

    assert shared_enhancement(source_bill).pk == newer.pk
    card = add_card_summaries([{"bill": {"id": source_bill.pk}}])[0]["bill"]
    assert card["enhancement_id"] == newer.pk
    assert card["card_summary"] == partial_result["summary"][0]["text"]
    assert ce.VERSION == "claims-1"
