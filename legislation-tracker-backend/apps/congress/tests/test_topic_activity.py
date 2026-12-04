from datetime import UTC
from fractions import Fraction

import pytest
from django.core.cache import cache

from apps.accounts.tests.test_recommendations_api import bill, representative, topic
from apps.legislation.models import BillTopic

pytestmark = pytest.mark.django_db(transaction=True)


def test_background_refresh_keeps_current_catalog_readable_until_replacement():
    from datetime import timedelta
    from unittest.mock import patch
    from zoneinfo import ZoneInfo

    from django.utils import timezone

    from apps.accounts.recommendation_support import (
        RecommendationError,
        activity_revision,
    )
    from apps.congress.tasks import warm_representative_activity
    from apps.congress.topic_activity import (
        DEFAULT_POLICY,
        representative_activity_catalog,
    )

    cache.clear()
    now = timezone.now().replace(hour=12, minute=0, second=0)
    later = now + timedelta(seconds=190)
    old = {
        "captured_at": now.isoformat(),
        "expires_at": now.timestamp() + 300,
        "representatives": {"1": {"value": "original"}},
    }
    new = {
        "captured_at": later.isoformat(),
        "expires_at": later.timestamp() + 300,
        "representatives": {"1": {"value": "refreshed"}},
    }
    key = f"representative-topic-activity:v4:{DEFAULT_POLICY.version}:{now.astimezone(ZoneInfo('America/New_York')).date()}:{activity_revision()}"
    with (
        patch("apps.congress.topic_activity.timezone.now", return_value=now),
        patch("apps.congress.topic_activity._build_catalog", return_value=old) as build,
    ):
        assert representative_activity_catalog() == old
        warm_representative_activity()
        assert build.call_count == 1

    cache.delete(key + ":gate")
    with patch("apps.congress.topic_activity.timezone.now", return_value=later):
        with patch(
            "apps.congress.topic_activity._build_catalog",
            side_effect=RecommendationError(),
        ):
            warm_representative_activity()
        assert representative_activity_catalog() == old
        cache.delete(key + ":gate")

        def rebuild(*args):
            # Interactive callers still get the valid snapshot during refresh.
            assert representative_activity_catalog() == old
            return new

        with patch(
            "apps.congress.topic_activity._build_catalog", side_effect=rebuild
        ) as build:
            warm_representative_activity()
            assert build.call_count == 1
        assert representative_activity_catalog() == new


def test_plain_name_member_evidence_includes_authoritative_party():
    from apps.congress.topic_activity import representative_topic_activity

    cache.clear()
    rep = representative()
    rep.name = "Jane Doe"
    rep.party = "D"
    rep.save()
    evidence = representative_topic_activity(rep.id)
    assert evidence["representative"]["party"] == "D"


def test_targeted_read_publishes_full_catalog_and_only_fetches_requested_members():
    from unittest.mock import patch

    from apps.congress.topic_activity import (
        representative_activity_catalog,
        representative_topic_activity,
    )

    cache.clear()
    first, second = representative(), representative("B000002")
    subset = representative_activity_catalog(representative_ids=[first.pk])
    assert set(subset["representatives"]) == {str(first.pk)}
    with patch.object(cache, "get_many", wraps=cache.get_many) as fetch:
        assert (
            representative_topic_activity(second.pk)["representative"]["id"]
            == second.pk
        )
        keys = fetch.call_args.args[0]
        assert len(keys) == 1 and keys[0].endswith(f":member:{second.pk}")
        cache.delete(keys[0])
        assert (
            representative_activity_catalog(representative_ids=[first.pk, -1]) == subset
        )


def test_followed_cards_read_only_topic_previews_and_survive_preview_eviction():
    from unittest.mock import patch

    from apps.accounts.legislator_cards import cards_for_representatives

    cache.clear()
    rep = representative()
    health = topic()
    bill(1, sponsor=rep, topics=(health,))
    ids = [rep.pk]
    first = cards_for_representatives(ids)
    assert first[rep.pk]["top_topics"] == [
        {"id": health.pk, "name": health.name, "count": 1}
    ]
    with patch.object(cache, "get_many", wraps=cache.get_many) as fetch:
        assert cards_for_representatives(ids) == first
    keys = fetch.call_args.args[0]
    assert len(keys) == 1 and keys[0].endswith(":card-topics")
    cache.delete(keys[0])
    assert cards_for_representatives(ids) == first


def test_dashboard_reader_joins_an_in_progress_catalog_build():
    from unittest.mock import patch

    from apps.congress.topic_activity import representative_activity_catalog

    cache.clear()
    rep = representative()
    full = representative_activity_catalog()
    real_get = cache.get
    calls = []

    def miss_then_publish(key, *args, **kwargs):
        calls.append(key)
        return None if len(calls) == 1 else real_get(key, *args, **kwargs)

    with (
        patch.object(cache, "get", side_effect=miss_then_publish),
        patch("apps.congress.topic_activity.time.sleep") as wait,
    ):
        result = representative_activity_catalog(
            representative_ids=[rep.pk], wait_for_build=True
        )
    wait.assert_called_once()
    assert calls[0] == calls[1]
    assert result == full


def test_repeat_group_does_not_inflate_intersection_mass():
    from apps.congress.topic_activity import representative_topic_activity

    cache.clear()
    rep = representative()
    health, education, housing = topic(), topic("education"), topic("housing")
    bill(1, sponsor=rep, topics=(health, education), title="Same title")
    bill(2, sponsor=rep, topics=(health, housing), title="Same title")
    evidence = representative_topic_activity(rep.id)
    channel = evidence["channels"]["sponsor"]
    health_evidence = next(
        item for item in channel["topics"] if item["topic"]["id"] == health.id
    )
    assert channel["grouped_observation_count"] == 1
    assert health_evidence["grouped"]["mass"] == {"numerator": "1", "denominator": "2"}
    assert health_evidence["grouped"]["share"] == 0.5
    assert health_evidence["recurring"] is False


def test_nonpositive_tags_are_unknown_mass_not_denominator_removal():
    from apps.congress.topic_activity import representative_topic_activity

    cache.clear()
    rep, health = representative(), topic()
    bill(1, sponsor=rep, topics=(health,))
    untagged = bill(2, sponsor=rep)
    BillTopic.objects.create(bill=untagged, topic=health, confidence_score=0)
    channel = representative_topic_activity(rep.id)["channels"]["sponsor"]
    assert channel["raw_observation_count"] == 2
    assert channel["raw_tagged_count"] == 1
    assert channel["topics"][0]["raw"]["share"] == 0.5


def test_policy_rejects_nonfinite_threshold():
    from apps.congress.topic_activity import ActivityPolicy

    with pytest.raises(ValueError):
        ActivityPolicy(topic_share="NaN")
    with pytest.raises(ValueError):
        ActivityPolicy(window_months=True)


def test_rounding_is_exact_half_even_at_millionths():
    from apps.congress.topic_activity import quantize_fraction

    assert quantize_fraction(Fraction(5, 2_000_000)) == Fraction(2, 1_000_000)
    assert quantize_fraction(Fraction(7, 2_000_000)) == Fraction(4, 1_000_000)


def test_resolution_counts_belong_to_the_representative():
    from apps.congress.topic_activity import representative_topic_activity

    cache.clear()
    first, second = representative(), representative("B000002")
    resolution = bill(1, sponsor=first)
    resolution.bill_number = "HRES 1"
    resolution.save(update_fields=["bill_number"])
    assert representative_topic_activity(first.id)["resolutions"]["simple_count"] == 1
    assert representative_topic_activity(second.id)["resolutions"]["simple_count"] == 0


def test_passage_evidence_excludes_procedure_and_older_yes_when_latest_record_missing():
    from datetime import datetime

    from apps.congress.models import Vote, VoteRecord
    from apps.congress.topic_activity import representative_topic_activity

    cache.clear()
    rep = representative()
    target = bill(1, sponsor=rep, topics=(topic(),))

    def roll(number, month, question):
        return Vote.objects.create(
            congress=119,
            chamber="house",
            session_number=1,
            roll_number=number,
            vote_date=datetime(2025, month, 10, tzinfo=UTC),
            question=question,
            bill=target,
            source_url=f"https://clerk.house.gov/Votes/2025{number}",
        )

    older = roll(1, 1, "On Passage")
    VoteRecord.objects.create(vote=older, representative=rep, position="yes")
    roll(2, 2, "On Passage")
    procedure = roll(3, 3, "On Ordering the Previous Question")
    VoteRecord.objects.create(vote=procedure, representative=rep, position="yes")
    evidence = representative_topic_activity(rep.id)["passage_evidence"]
    assert evidence["yes"] == 0
    assert evidence["yes_rate"] is None
    assert evidence["status"] == "coverage_unknown"


def test_unknown_vote_session_is_uncertain_evidence():
    from datetime import datetime

    from apps.congress.models import Vote, VoteRecord
    from apps.congress.topic_activity import representative_topic_activity

    cache.clear()
    rep = representative()
    target = bill(1, sponsor=rep, topics=(topic(),))
    vote = Vote.objects.create(
        congress=119,
        chamber="house",
        session_number=None,
        roll_number=1,
        vote_date=datetime(2025, 2, 10, tzinfo=UTC),
        question="On Passage",
        bill=target,
        source_url="https://clerk.house.gov/Votes/20251",
    )
    VoteRecord.objects.create(vote=vote, representative=rep, position="yes")
    evidence = representative_topic_activity(rep.id)["passage_evidence"]
    assert evidence["yes"] == 0
    assert evidence["missing_or_uncertain"] == 1
    assert evidence["topics"][0]["missing_or_uncertain"] == 1
    assert evidence["topics"][0]["yes_rate"] is None


def test_newer_uncertain_roll_blocks_older_yes_and_cross_chamber_is_not_missing():
    from datetime import datetime

    from apps.congress.models import Vote, VoteRecord
    from apps.congress.topic_activity import representative_topic_activity

    cache.clear()
    rep = representative()
    target = bill(1, sponsor=rep, topics=(topic(),))

    def roll(number, month, chamber="house", session=1):
        value = Vote.objects.create(
            congress=119,
            chamber=chamber,
            session_number=session,
            roll_number=number,
            vote_date=datetime(2025, month, 10, tzinfo=UTC),
            question="On Passage",
            bill=target,
            source_url=f"https://clerk.house.gov/Votes/2025{number}",
        )
        VoteRecord.objects.create(
            vote=value, representative=rep, position="yes" if number == 1 else "no"
        )
        return value

    roll(1, 1)
    latest = roll(2, 2, session=None)
    evidence = representative_topic_activity(rep.id)["passage_evidence"]
    assert evidence["yes"] == 0
    assert evidence["yes_rate"] is None
    assert evidence["missing_or_uncertain"] == 1
    latest.session_number = 1
    latest.chamber = "senate"
    latest.save(update_fields=["session_number", "chamber"])
    cache.clear()
    evidence = representative_topic_activity(rep.id)["passage_evidence"]
    assert evidence["no"] == 1
    assert evidence["yes"] == 0
    assert evidence["missing_or_uncertain"] == 0
    assert evidence["cross_chamber_history_count"] == 1
    assert evidence["examples"][0]["cross_chamber_history"] is True


def test_missing_date_count_uses_congress_interval_and_unknown_session_is_separate():
    from datetime import date

    from apps.congress.models import BillCosponsor
    from apps.congress.topic_activity import representative_topic_activity

    cache.clear()
    sponsor, cosponsor = representative(), representative("B000002")
    old = bill(1, sponsor=sponsor)
    old.session = 114
    old.introduced_at = None
    old.save(update_fields=["session", "introduced_at"])
    BillCosponsor.objects.create(
        bill=old, representative=cosponsor, sponsorship_date=date(2025, 2, 1)
    )
    assert (
        representative_topic_activity(sponsor.id)["channels"]["sponsor"][
            "missing_date_count"
        ]
        == 0
    )
    unknown = bill(2, sponsor=sponsor)
    unknown.session = 0
    unknown.save(update_fields=["session"])
    cache.clear()
    channel = representative_topic_activity(sponsor.id)["channels"]["sponsor"]
    assert channel["unknown_session_count"] == 1
    assert channel["raw_observation_count"] == 0


def test_window_calendar_month_clamp_and_washington_date():
    from datetime import date, datetime

    from apps.congress.topic_activity import ActivityPolicy, window_for

    policy = ActivityPolicy(window_months=12)
    start, end = window_for(datetime(2024, 2, 29, 18, tzinfo=UTC), policy)
    assert start == date(2023, 2, 28)
    assert end == date(2024, 3, 1)
    start, end = window_for(datetime(2026, 10, 10, 1, tzinfo=UTC), policy)
    assert start == date(2025, 10, 9)
    assert end == date(2026, 10, 10)


@pytest.mark.parametrize(
    "day,older_count,future_count", [(1, 1, 0), (2, 1, 0), (3, 0, 1)]
)
def test_undated_congress_interval_changes_on_january_third(
    day, older_count, future_count
):
    from datetime import datetime
    from unittest.mock import patch

    from apps.congress.topic_activity import representative_topic_activity

    cache.clear()
    older, future = representative(), representative("B000002")
    for number, session, sponsor in ((1, 118, older), (2, 120, future)):
        item = bill(number, sponsor=sponsor)
        item.session = session
        item.introduced_at = None
        item.save(update_fields=["session", "introduced_at"])
    with patch(
        "apps.congress.topic_activity.timezone.now",
        return_value=datetime(2027, 1, day, 12, tzinfo=UTC),
    ):
        assert (
            representative_topic_activity(older.id)["channels"]["sponsor"][
                "missing_date_count"
            ]
            == older_count
        )
        assert (
            representative_topic_activity(future.id)["channels"]["sponsor"][
                "missing_date_count"
            ]
            == future_count
        )


def test_cosponsor_dates_withdrawal_and_union_do_not_double_count():
    from datetime import date, datetime

    from apps.congress.models import BillCosponsor
    from apps.congress.topic_activity import representative_activity_catalog

    cache.clear()
    rep, health = representative(), topic()
    own = bill(1, sponsor=rep, topics=(health,))
    BillCosponsor.objects.create(
        bill=own, representative=rep, sponsorship_date=date(2025, 2, 1)
    )
    missing = bill(2, topics=(health,))
    BillCosponsor.objects.create(bill=missing, representative=rep)
    withdrawn = bill(3, topics=(health,))
    BillCosponsor.objects.create(
        bill=withdrawn,
        representative=rep,
        sponsorship_date=date(2025, 2, 1),
        withdrawn_at=datetime(2025, 3, 1, tzinfo=UTC),
    )
    item = representative_activity_catalog()["representatives"][str(rep.id)]
    assert item["union_count"] == 1
    cos = item["activity"]["channels"]["active_cosponsor"]
    assert cos["raw_observation_count"] == 1
    assert cos["missing_date_count"] == 1
    assert cos["withdrawn_count"] == 1


def test_catalog_busy_expiry_and_failure_do_not_publish_partial_data():
    from unittest.mock import patch

    from apps.accounts.recommendation_support import RecommendationError
    from apps.congress.topic_activity import representative_activity_catalog

    cache.clear()
    with patch(
        "apps.congress.topic_activity.cache_call",
        side_effect=lambda method, *args, **kwargs: None if method == "get" else False,
    ):
        with pytest.raises(RecommendationError):
            representative_activity_catalog()

    cache.clear()
    with patch("apps.congress.topic_activity._build_catalog", side_effect=TimeoutError):
        with pytest.raises(RecommendationError):
            representative_activity_catalog()
    cache.clear()
    with patch(
        "apps.congress.topic_activity.bounded_json",
        side_effect=RecommendationError("recommendations_metadata_too_large"),
    ):
        with pytest.raises(RecommendationError):
            representative_activity_catalog()


def test_catalog_larger_than_single_cache_record_retains_all_members():
    from unittest.mock import patch

    from django.utils import timezone

    from apps.congress.topic_activity import representative_activity_catalog

    cache.clear()
    now = timezone.now()
    catalog = {
        "captured_at": now.isoformat(),
        "expires_at": now.timestamp() + 300,
        "representatives": {
            str(i): {"evidence": "x" * 100_000, "id": i} for i in range(180)
        },
    }
    with patch(
        "apps.congress.topic_activity._build_catalog", return_value=catalog
    ) as build:
        assert representative_activity_catalog() == catalog
        assert representative_activity_catalog() == catalog
        assert build.call_count == 1


def test_catalog_recovers_after_cold_build_gate_is_released():
    from zoneinfo import ZoneInfo

    from django.utils import timezone

    from apps.accounts.recommendation_support import RecommendationError
    from apps.congress.topic_activity import (
        DEFAULT_POLICY,
        representative_activity_catalog,
    )

    cache.clear()
    rep = representative()
    capture = timezone.now()
    day = capture.astimezone(ZoneInfo("America/New_York")).date()
    from apps.accounts.recommendation_support import activity_revision

    key = f"representative-topic-activity:v4:{DEFAULT_POLICY.version}:{day}:{activity_revision()}"
    assert cache.add(key + ":gate", "synthetic-other-builder", timeout=30)
    with pytest.raises(RecommendationError):
        representative_activity_catalog(captured_at=capture)
    assert cache.get(key) is None
    cache.delete(key + ":gate")
    recovered = representative_activity_catalog(captured_at=capture)
    assert (
        recovered["representatives"][str(rep.id)]["activity"]["representative"]["id"]
        == rep.id
    )
    assert representative_activity_catalog(captured_at=capture) == recovered
    # Eviction must rebuild rather than silently omit a representative.
    manifest = cache.get(key)
    cache.delete(next(iter(manifest["members"].values())))
    cache.delete(key + ":gate")
    assert representative_activity_catalog(captured_at=capture) == recovered
