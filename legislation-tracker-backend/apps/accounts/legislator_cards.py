"""Batch-load saved profile facts, without starting research or fetching donors."""

from django.db.models import Exists, OuterRef
from django.db.models.functions import JSONObject
from django.utils import timezone

from apps.legislation.models import Bill
from apps.research.models import (
    RepresentativeBiography,
    RepresentativePortrait,
    ResearchRun,
)
from apps.research.portraits import approved_portrait_policy


def with_card_facts(queryset):
    # Each scalar subquery returns at most one row per representative, even
    # when multiple biographies, portraits and bills exist for the same person.
    source = JSONObject(
        url="source__url", attribution="source__attribution", license="source__license"
    )
    latest_bio = RepresentativeBiography.objects.filter(
        representative_id=OuterRef("pk")
    ).order_by("-pk")
    latest_photo = RepresentativePortrait.objects.filter(
        representative_id=OuterRef("pk")
    ).order_by("-pk")
    latest_bill = Bill.objects.filter(
        sponsor_id=OuterRef("pk"), introduced_at__isnull=False
    ).order_by("-introduced_at", "-pk")
    policy = approved_portrait_policy(
        OuterRef("representative_id"),
        OuterRef("image_url"),
        OuterRef("source__license"),
        OuterRef("source__attribution"),
    )
    year = timezone.now().year
    latest_run = ResearchRun.objects.filter(
        representative_id=OuterRef("pk"),
        period=year + year % 2,
    ).order_by("-created_at", "-pk")
    return (
        queryset.only("pk")
        .annotate(
            card_bio=latest_bio.values(data=JSONObject(text="text", source=source))[:1],
            card_photo=latest_photo.values(
                data=JSONObject(
                    id="pk",
                    object_key="object_key",
                    url="image_url",
                    approved=Exists(policy),
                    source=source,
                )
            )[:1],
            card_bill=latest_bill.values(
                data=JSONObject(
                    id="pk",
                    title="title",
                    bill_number="bill_number",
                    introduced_at="introduced_at",
                    session="session",
                )
            )[:1],
        )
        .annotate(
            card_run=latest_run.values(
                data=JSONObject(
                    status="status",
                    period="period",
                    work_status="work_item__status",
                    phase="work_item__payload_json__finance_phase",
                )
            )[:1]
        )
    )


def card_facts(rep):
    photo = getattr(rep, "card_photo", None)
    run = getattr(rep, "card_run", None)
    return {
        "biography": getattr(rep, "card_bio", None),
        "portrait": (
            {
                "url": (
                    f"/api/representatives/{rep.pk}/portraits/{photo['id']}/"
                    if photo["object_key"] and photo["approved"]
                    else photo["url"]
                ),
                "source": photo["source"],
            }
            if photo
            else None
        ),
        "latest_bill": getattr(rep, "card_bill", None),
        "research": {
            "status": ResearchRun.display_status(run["status"], run["work_status"])
            if run
            else "not_started",
            "period": (
                run["period"] if run else timezone.now().year + timezone.now().year % 2
            ),
            "overview_ready": bool(run and run["phase"] == "receipts"),
        },
    }


def cards_for_representatives(ids, activities=None):
    """One batch of profile queries and one activity catalog for the whole row."""
    from apps.congress.models import Representative
    from apps.congress.topic_activity import (
        card_topics,
        representative_activity_catalog,
    )

    from .recommendation_support import RecommendationError

    ids = list(ids)
    if not ids:
        return {}
    if activities is None:
        try:
            catalog = representative_activity_catalog(
                representative_ids=ids, card_topics_only=True, wait_for_build=True
            )
            topics_by_rep = {
                int(key): value for key, value in catalog["representatives"].items()
            }
        except RecommendationError:
            topics_by_rep = {}
    else:
        topics_by_rep = {
            pk: card_topics(activities[pk])
            for pk in ids
            if activities.get(pk) is not None
        }
    cards = {}
    for rep in with_card_facts(Representative.objects.filter(pk__in=ids)):
        cards[rep.pk] = {
            **card_facts(rep),
            "top_topics": topics_by_rep.get(rep.pk, []),
            "topics_available": rep.pk in topics_by_rep,
        }
    return cards
