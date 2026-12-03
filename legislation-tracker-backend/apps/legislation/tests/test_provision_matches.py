import pytest
from rest_framework.test import APIClient

from apps.legislation.models import Bill, BillDocument


@pytest.mark.django_db
def test_hr7567_finds_rule_in_standalone_bill_without_crs_or_topic_signal():
    from django.core.management import call_command

    def add(number, title, body):
        b = Bill.objects.create(
            session=119, jurisdiction="federal", bill_number=number, title=title
        )
        d = BillDocument.objects.create(
            bill=b,
            version_label="Introduced",
            is_active_version=True,
            extracted_text=body,
        )
        return b, d

    # Active bill text: H.R. 7567 §7105 and H.R. 1952 §2 address the same
    # fellowship authorization but propose different dates and amounts.
    statute = "of the National Agricultural Research, Extension, and Teaching Policy Act of 1977"
    omnibus, _ = add(
        "HR 7567",
        "Farm, Food, and National Security Act",
        f"SEC. 7105. Grants and fellowships for food and agriculture sciences education\nSection 1417(m)(2) {statute} (7 U.S.C. 3152(m)(2)) is amended by striking 2023 and inserting 2031.\n"
        "SEC. 7106. Research centers\nThe Secretary shall establish regional research centers.",
    )
    standalone, d = add(
        "HR 1952",
        "Future FARMER Act",
        f"SEC. 2. Extension of grants and fellowships for food and agricultural sciences education\nSection 1417(m) {statute} (7 U.S.C. 3152(m)) is amended—\n"
        "(3) by adding at the end the following: $40,000,000 for each of fiscal years 2025 through 2029.",
    )
    add(
        "HR 22",
        "Different policy",
        f"SEC. 2. Veterinary data collection\nSection 1419A(e) {statute} (7 U.S.C. 3155(e)) is amended by striking 2023 and inserting 2031.",
    )

    def matches(b):
        return APIClient().get(f"/api/bills/{b.pk}/related/?limit=50").json()["results"]

    call_command("refresh_provision_matches", congress=119)
    assert [r["bill"]["id"] for r in matches(omnibus)] == [standalone.pk]
    assert matches(standalone)[0]["method"] == "shared-provision"
    BillDocument.objects.filter(pk=d.pk).update(
        extracted_text="A replacement text about wildlife."
    )
    assert matches(omnibus) == []  # never show evidence for superseded text
    call_command("refresh_provision_matches", congress=119)
    assert matches(standalone) == []


def test_specific_uncited_rule_can_match_but_heading_and_toc_cannot():
    from apps.legislation.provision_scoring import build_scores

    provision = "Hospitals must provide interpreters during discharge and translate medication instructions for deaf patients."
    a = "SEC. 11. Hospital access\n" + provision
    b = (
        "SEC. 2. Patient rights\n"
        + provision
        + "\nSEC. 3. Parking\nParking rates will rise."
    )
    c = "SEC. 1. Table of contents\n" + provision
    d = "SEC. 2. Hospital access"
    results = build_scores([(1, a), (2, b), (3, c), (4, d)])
    assert [row[0] for row in results[1]] == [2]
    assert [row[0] for row in results[2]] == [1]


def test_single_line_duty_matches_without_promoting_heading_only_sections():
    from apps.legislation.provision_scoring import build_scores

    duty = "Hospitals must provide interpreters during discharge and translate medication instructions for deaf patients."
    heading = "Translation of discharge paperwork and medication instructions for deaf patients"
    scores = build_scores([
        (1, "SEC. 2. " + duty),
        (2, "SEC. 3. Patient access\n" + duty),
        (3, "SEC. 4. " + heading),
        (4, "SEC. 5. " + heading),
    ])
    assert [row[0] for row in scores.get(1, [])] == [2]
    assert not scores.get(3) and not scores.get(4)


@pytest.mark.parametrize("separator", [" ", "\n"])
def test_numbered_contents_entries_are_not_provision_evidence(separator):
    from apps.legislation.provision_scoring import build_scores

    contents = (
        "SEC. 1. Table of contents.\n"
        f"Sec. 2. Emergency interpreter services for patients who are deaf{separator}"
        "during hospital discharge and medication counseling.\n"
    )
    bills = [
        (1, contents + "SEC. 2. Ports\nThe harbor master shall dredge navigable shipping channels."),
        (2, contents + "SEC. 2. Crops\nThe agriculture board shall inspect apple orchards."),
    ]
    assert not any(build_scores(bills).values())


def test_punctuated_section_captions_alone_do_not_establish_a_match():
    from apps.legislation.provision_scoring import build_scores

    caption = "Translation of discharge paperwork and medication instructions for deaf patients."
    assert not any(build_scores([(1, "SEC. 2. " + caption), (2, "SEC. 3. " + caption)]).values())


@pytest.mark.parametrize("entry", ["Sec. 2. Patient protections.\n", ""])
def test_single_line_protection_matches_at_the_actual_section_offsets(entry):
    from apps.legislation.provision_scoring import build_scores

    rule = "Nothing in this Act limits existing protections for deaf patients receiving emergency care in rural hospitals."
    contents = "SEC. 1. Table of contents.\n" + entry
    left = contents + "SEC. 2. " + rule
    right = "SEC. 3. Patient protections\n" + rule
    scores = build_scores([(1, left), (2, right)])
    [(target, _, source_offset, target_offset)] = scores[1]
    assert (target, left[source_offset:].lstrip(), target_offset) == (2, "SEC. 2. " + rule, 0)
