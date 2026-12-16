import pytest

from apps.legislation.comparison import (
    compare_document_section,
    compare_document_sections,
)
from apps.legislation.models import Bill, BillDocument


@pytest.mark.django_db
def test_document_comparison_matches_federal_sections_by_label_not_position():
    bill = Bill.objects.create(
        jurisdiction="federal",
        session=119,
        bill_number="HR 909",
        title="Document diff bill",
        status="Introduced",
    )
    before = BillDocument.objects.create(
        bill=bill,
        version_label="Introduced",
        extracted_text="SEC. 1. REPORTS\nThe agency shall report.\nSEC. 2. GRANTS\nThe agency may grant funds.",
    )
    after = BillDocument.objects.create(
        bill=bill,
        version_label="Engrossed",
        extracted_text="SEC. 2. GRANTS\nThe agency may grant funds.\nSEC. 1. REPORTS\nThe agency shall submit a report.",
    )

    diff = compare_document_sections(before=before, after=after)

    assert [(item.section_key, item.operation) for item in diff.sections] == [
        ("SEC. 1#1", "modified"),
    ]


@pytest.mark.django_db
def test_document_comparison_diffs_top_level_sections_without_duplicate_subclause_cards():
    bill = Bill.objects.create(
        jurisdiction="federal",
        session=119,
        bill_number="HR 910",
        title="Nested section diff bill",
        status="Introduced",
    )
    before = BillDocument.objects.create(
        bill=bill,
        version_label="Introduced in Senate",
        extracted_text=(
            "SEC. 1. Short title\n"
            "This Act may be cited as the Example Act.\n"
            "SEC. 2. Amending definition\n"
            "(a) In General.—Amended by adding:\n"
            "[[QUOTED_BLOCK_START]]\n"
            "(B) Old rule text.\n"
            ".\n"
            "[[QUOTED_BLOCK_END]]\n"
            "(b) Effective Date.—Applies upon enactment."
        ),
    )
    after = BillDocument.objects.create(
        bill=bill,
        version_label="Engrossed in Senate",
        extracted_text=(
            "SEC. 1. Short title\n"
            "This Act may be cited as the Example Act.\n"
            "SEC. 2. Amending definition\n"
            "(a) In General.—Amended by adding:\n"
            "[[QUOTED_BLOCK_START]]\n"
            "(B)\n"
            "(i) Revised rule text.\n"
            "(ii) Clause (i) shall not—\n"
            "(I) preclude regulations; or\n"
            "(II) modify obligations.\n"
            ".\n"
            "[[QUOTED_BLOCK_END]]\n"
            "(b) Effective Date.—Applies upon enactment."
        ),
    )

    diff = compare_document_sections(before=before, after=after)

    assert [(item.section_key, item.operation) for item in diff.sections] == [
        ("SEC. 2#1", "modified"),
    ]
    passage = compare_document_section(
        before=before, after=after, section_key="SEC. 2#1"
    )
    assert len(passage.operations) == 1
    assert passage.operations[0]["operation"] == "replace"
    assert passage.operations[0]["before"] == ["(B) Old rule text."]
    assert passage.operations[0]["after"] == [
        "(B)",
        "(i) Revised rule text.",
        "(ii) Clause (i) shall not—",
        "(I) preclude regulations; or",
        "(II) modify obligations.",
    ]
    assert all(
        "QUOTED_BLOCK" not in line
        for op in passage.operations
        for line in (*op["before"], *op["after"])
    )


@pytest.mark.django_db
def test_document_comparison_preserves_bill_order_and_title_scope():
    bill = Bill.objects.create(
        jurisdiction="federal",
        session=119,
        bill_number="HR 913",
        title="Ordered section diff bill",
        status="Introduced",
    )
    before = BillDocument.objects.create(
        bill=bill,
        version_label="Introduced",
        extracted_text=(
            "TITLE I—FIRST\n"
            "SEC. 2. Two\nOld two.\n"
            "TITLE II—SECOND\n"
            "SEC. 10. Ten\nOld ten."
        ),
    )
    after = BillDocument.objects.create(
        bill=bill,
        version_label="Engrossed",
        extracted_text=(
            "TITLE I—FIRST\n"
            "SEC. 2. Two\nNew two.\n"
            "TITLE II—SECOND\n"
            "SEC. 10. Ten\nNew ten."
        ),
    )

    diff = compare_document_sections(before=before, after=after)

    assert [(item.section_key, item.operation) for item in diff.sections] == [
        ("Title I/SEC. 2#1", "modified"),
        ("Title II/SEC. 10#1", "modified"),
    ]


@pytest.mark.django_db
def test_document_comparison_detects_preamble_and_title_heading_edits_without_duplicating_sections():
    bill = Bill.objects.create(
        jurisdiction="federal",
        session=119,
        bill_number="HR 914",
        title="Preamble and title edit bill",
        status="Introduced",
    )
    before = BillDocument.objects.create(
        bill=bill,
        version_label="Introduced",
        extracted_text=(
            "An Act to support rural schools.\n"
            "TITLE I—OLD TITLE\n"
            "SEC. 101. Grants\nUnchanged body."
        ),
    )
    after = BillDocument.objects.create(
        bill=bill,
        version_label="Engrossed",
        extracted_text=(
            "An Act to support rural public schools.\n"
            "TITLE I—NEW TITLE\n"
            "SEC. 101. Grants\nUnchanged body."
        ),
    )

    diff = compare_document_sections(before=before, after=after)

    assert [(item.section_key, item.operation) for item in diff.sections] == [
        ("Preamble#1", "modified"),
        ("Title I#1", "modified"),
    ]


@pytest.mark.django_db
def test_document_comparison_reports_source_truncation_instead_of_hiding_tail_changes():
    bill = Bill.objects.create(
        jurisdiction="federal",
        session=119,
        bill_number="HR 911",
        title="Long document diff bill",
        status="Introduced",
    )
    prefix = "A" * 50_000
    before = BillDocument.objects.create(
        bill=bill,
        version_label="Introduced",
        extracted_text=prefix + "\n\nold tail",
    )
    after = BillDocument.objects.create(
        bill=bill,
        version_label="Reported",
        extracted_text=prefix + "\n\nnew tail",
    )

    diff = compare_document_sections(before=before, after=after)

    assert diff.truncated is True
    assert "source_text_limit" in diff.truncation_reasons


@pytest.mark.django_db
def test_document_line_comparison_reports_only_an_exceeded_operation_limit():
    bill = Bill.objects.create(
        jurisdiction="federal",
        session=119,
        bill_number="HR 912",
        title="Line diff limit bill",
        status="Introduced",
    )
    before_lines = [f"shared {index}" for index in range(1_001)]
    after_lines = list(before_lines)
    for index in range(0, 1_001, 2):
        after_lines[index] = f"changed {index}"
    before = BillDocument.objects.create(
        bill=bill,
        version_label="Introduced",
        extracted_text="\n".join(before_lines),
    )
    after = BillDocument.objects.create(
        bill=bill,
        version_label="Reported",
        extracted_text="\n".join(after_lines),
    )

    diff = compare_document_section(
        before=before,
        after=after,
        section_key="paragraph-1",
    )

    assert len(diff.operations) == 500
    assert diff.truncated is True
    assert "operation_limit" in diff.truncation_reasons


@pytest.mark.django_db
def test_document_comparison_aligns_renumbered_sections_as_modified():
    bill = Bill.objects.create(
        jurisdiction="federal",
        session=119,
        bill_number="HR 915",
        title="Renumbered bill",
        status="Introduced",
    )
    before = BillDocument.objects.create(
        bill=bill,
        version_label="Reported in House",
        extracted_text=(
            "TITLE I—AGRICULTURE\n"
            "SEC. 10001. Thrifty food plan\n"
            "Section 3(u) of the Food and Nutrition Act of 2008 is amended to require "
            "an updated re-evaluation every five years based on market basket costs."
        ),
    )
    after = BillDocument.objects.create(
        bill=bill,
        version_label="Enrolled Bill",
        extracted_text=(
            "TITLE I—AGRICULTURE\n"
            "SEC. 10101. Re-evaluation of thrifty food plan\n"
            "Section 3(u) of the Food and Nutrition Act of 2008 is amended to require "
            "an updated re-evaluation every ten years based on market basket costs."
        ),
    )

    diff = compare_document_sections(before=before, after=after)

    assert [(item.section_key, item.operation) for item in diff.sections] == [
        ("Title I/SEC. 10101#1", "modified"),
    ]
    passage = compare_document_section(
        before=before, after=after, section_key="Title I/SEC. 10101#1"
    )
    assert any(op["operation"] == "replace" for op in passage.operations)


@pytest.mark.django_db
def test_document_comparison_strips_gpo_public_law_boilerplate():
    bill = Bill.objects.create(
        jurisdiction="federal",
        session=119,
        bill_number="HR 916",
        title="Public law bill",
        status="Enacted",
    )
    before = BillDocument.objects.create(
        bill=bill,
        version_label="Enrolled Bill",
        extracted_text="SEC. 1. Short title\nThis Act may be cited as the Clean Act.",
    )
    after = BillDocument.objects.create(
        bill=bill,
        version_label="Public Law",
        extracted_text=(
            "[119th Congress Public Law 21]\n"
            "[From the U.S. Government Publishing Office]\n"
            "[[Page 71]]\n"
            "[[Page 139 STAT. 72]]\n"
            "SEC. 1. Short title <<NOTE: July 4, 2025 - [H.R. 1]>>\n"
            "This Act may be cited as the Clean Act."
        ),
    )

    diff = compare_document_sections(before=before, after=after)

    assert diff.sections == ()
