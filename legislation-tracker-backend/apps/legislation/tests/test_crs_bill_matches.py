import pytest
from rest_framework.test import APIClient

from apps.legislation.models import Bill, BillMatch, BillTopic, Topic


@pytest.mark.django_db
def test_archive_bootstrap_is_idempotent_and_keeps_provenance_without_local_bills(
    tmp_path,
):
    from zipfile import ZipFile

    from django.core.management import call_command
    from django.core.management.base import CommandError

    from apps.legislation.models import CRSBillLink

    def archive(congress, number=3):
        path = tmp_path / "hr.zip"
        with ZipFile(path, "w") as z:
            z.writestr(
                f"BILLSTATUS-119hr{number}.xml",
                f"""<billStatus><bill>
              <congress>{congress}</congress><type>HR</type><number>{number}</number>
              <relatedBills><item><congress>119</congress><type>S</type><number>4</number>
              <relationshipDetails><item><type>Identical bill</type><identifiedBy>CRS</identifiedBy>
              </item></relationshipDetails></item></relatedBills></bill></billStatus>""",
            )
        return str(path)

    for _ in range(2):
        call_command("import_crs_bill_links", archive(119), congress=119)
    with pytest.raises(CommandError, match="identity mismatch"):
        call_command("import_crs_bill_links", archive(118), congress=119)
    assert list(
        CRSBillLink.objects.values_list("session", "reporter", "counterpart", "kind")
    ) == [(119, "HR 3", "S 4", "identical")]
    call_command("import_crs_bill_links", archive(119, 7), congress=119)
    assert CRSBillLink.objects.filter(session=119, reporter="HR 7").exists()
    from apps.legislation.crs_matches import replace_evidence
    replace_evidence(119, "HR 3", {})
    with pytest.raises(CommandError, match="Existing evidence differs"):
        call_command("import_crs_bill_links", archive(119), congress=119)
    assert not CRSBillLink.objects.filter(session=119, reporter="HR 3").exists()


def test_crs_precedence_never_bypasses_the_floor_or_limit():
    from apps.legislation.match_policy import shortlist

    ordinary = [(1, 0.75, "ordinary"), (2, 0.749999, "ordinary"), (3, 0.99, "stale")]
    official = [(3, 0.699999, "identical"), (4, 0.70, "related")]
    assert shortlist(ordinary, official) == [
        (4, 0.70, "crs-related"),
        (1, 0.75, "ordinary"),
    ]
    crowded = [(i, 0.80, "related") for i in range(1, 61)] + [(100, 0.72, "identical")]
    assert [r[0] for r in shortlist([], crowded)] == [100, *range(1, 50)]


@pytest.mark.django_db
def test_official_candidates_are_bidirectional_scored_deduplicated_and_capped():
    from apps.legislation.crs_matches import replace_evidence

    def bill(num, title):
        b = Bill.objects.create(
            session=119, jurisdiction="federal", bill_number=num, title=title
        )
        BillTopic.objects.create(bill=b, topic=topic)
        return b

    topic = Topic.objects.create(slug="fixture", name="fixture")
    source = bill("HR 77", "veterans")
    related = bill("S 77", "veterans pension fraud warning")  # .60 + .40/4
    weak = bill("S 78", "veterans pension fraud warning grant")  # .68
    others = [bill(f"HR {100 + i}", "unimportant") for i in range(50)]
    BillMatch.objects.bulk_create(
        [
            BillMatch(
                source=source,
                target=b,
                rank=i + 1,
                similarity_score=0.75,
                method="ordinary",
            )
            for i, b in enumerate(others)
        ]
    )
    replace_evidence(119, related.bill_number, {"HR 77": "related"})
    replace_evidence(119, source.bill_number, {"S 77": "related", "S 78": "identical"})

    def result(b):
        return APIClient().get(f"/api/bills/{b.pk}/related/?limit=50").json()["results"]

    rows = result(source)
    assert weak.pk not in [r["bill"]["id"] for r in rows]
    assert rows[0]["bill"]["id"] == related.pk and rows[0]["similarity_score"] == 0.70
    assert rows[0]["method"] == "crs-related"
    assert [r["bill"]["id"] for r in rows[1:]] == [b.pk for b in others[:49]]
    assert result(related)[0]["bill"]["id"] == source.pk
    replace_evidence(119, source.bill_number, {})
    assert result(source)[0]["bill"]["id"] == related.pk
    replace_evidence(119, related.bill_number, {})
    assert [r["bill"]["id"] for r in result(source)] == [b.pk for b in others]
