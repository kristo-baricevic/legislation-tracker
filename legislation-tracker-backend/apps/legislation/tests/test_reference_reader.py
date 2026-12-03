"""9129's definitions borrow a law's terms but narrow which workers/employers count."""

from apps.legislation.enhancements import claim_execution as ce
from apps.legislation.enhancements.financial_claims import fingerprint


def test_term_inventory_stays_in_tooltip_even_when_the_list_is_factually_correct():
    terms, rule = "src_1:p1", "src_1:p2"
    source = {
        terms: "Seed, lot, and grower have their existing meanings.",
        rule: "For a grower, only farms that sell seed count.",
    }
    raw = "“Seed,” “lot,” and “grower” keep their meanings. Only farms that sell seed count."
    plain = "Only farms that sell seed count as growers. The other definitions stay the same."
    claim = dict(
        title="Growers",
        text="Use the meanings under section 1, except for growers.",
        evidence=[terms, rule],
    )

    def send(stage, p):
        if stage == "reference_copy":
            text = (
                plain if "Farms selling seed." in str(p.get("corrections", {})) else raw
            )
            return {
                "edits": [
                    dict(id="c1", title="Which farms count", text=text, evidence=[rule])
                ]
            }
        is_list = p["candidates"]["c1"]["text"] == raw
        return {
            "omitted": [],
            "verdicts": [
                dict(
                    id="c1",
                    status="supported",
                    reader_status="clear",
                    reader_answer="Farms selling seed.",
                    presentation="term_inventory_in_prose"
                    if is_list
                    else "effect_first",
                    term_list_evidence=[terms],
                    evidence=[rule],
                    field="",
                )
            ],
        }

    saved = ce.verified_reference_copy({"k": claim}, source, send)["k"]
    assert saved["text"] == plain
    assert [source[r] for r in saved["evidence"]] == [source[terms], source[rule]]


def test_editorial_repair_reuses_a_linked_verified_test_only_after_joint_review():
    source = {
        "src_1:p1": "SEC. 1. Coverage",
        "src_1:p2": "(a) Stores with 20 employees qualify.",
        "src_1:p3": "(b) The stores in subsection (a) must post notices.",
    }
    claim = dict(
        title="Notices",
        text="Stores in subsection (a) must post a notice.",
        owner="src_1:p3",
        evidence=["src_1:p3"],
    )
    prior = dict(
        title="Notices",
        text="Stores that qualify must post a notice.",
        evidence=["src_1:p2", "src_1:p3"],
    )
    linked = dict(text="Stores with 20 employees qualify.", evidence=["src_1:p2"])

    def send(stage, p):
        assert stage == "reference_audit"
        row = next(iter(p["candidates"].values()))
        assert row["text"] == prior["text"] + " " + linked["text"]
        assert row["original_evidence"] == claim["evidence"]
        assert "src_1:p2" in row["lookup"].values()
        return {
            "omitted": [],
            "verdicts": [
                dict(
                    id="c1",
                    status="supported",
                    presentation="effect_first",
                    term_list_evidence=[],
                    reader_status="clear",
                    reader_answer="Stores with 20 employees.",
                    evidence=["src_1:p3", "src_1:p2"],
                    field="",
                )
            ],
        }

    edit = ce.verified_reference_copy(
        {"k": claim},
        source,
        send,
        current_edits={"k": prior},
        verified_definitions=[linked],
    )["k"]
    assert (
        edit["text"]
        == "Stores that qualify must post a notice. Stores with 20 employees qualify."
    )


def test_usc_lookup_names_the_referenced_law_not_a_same_numbered_local_clause():
    from apps.legislation.enhancements.usc_headings import heading_context

    ctx = heading_context(
        "Section 5; subchapter V of chapter 63 of title 5, United States Code."
    )
    assert any("FAMILY AND MEDICAL LEAVE" in v.upper() for v in ctx.values())
    assert not heading_context("section 5 and chapter 63 of this Act")
    for provision in ("chapter 63", "section 6301"):
        assert not heading_context(f"{provision} of title 5 of this Act")
        assert not heading_context(f"{provision} of title 5 of the State Code")
        assert heading_context(f"{provision} of title 5 of the United States Code")


def test_rewriting_an_existing_clause_does_not_send_unrelated_neighboring_definitions():
    terms, rule, unrelated = "src_1:p1", "src_1:p2", "src_1:p3"
    source = {
        terms: "Seed and grower keep their meanings.",
        rule: "Growers must sell seed.",
        unrelated: "A board includes six members.",
    }
    c = dict(
        title="Growers",
        text="Growers under section 2 must sell seed.",
        evidence=[terms, rule],
    )
    prior = dict(
        title="Definition", text="Seed and grower keep their meanings.", evidence=[rule]
    )

    def send(stage, packet):
        assert set(packet["evidence"]) == {terms, rule}
        return None

    ce.verified_reference_copy(
        {"k": c}, source, send, rewrite_sources={"k": prior["evidence"]}
    )


def test_correct_a_saved_explanation_by_removing_an_unsupported_sentence():
    ref = "src_1:p1"
    rule = dict(
        title="Complaints",
        text="Workers can use the process in section 4.",
        evidence=[ref],
    )
    old = dict(
        title="Complaints",
        text="Workers can bring pay claims to the board. Applicants cannot apply.",
        evidence=[ref],
    )

    def send(stage, packet):
        assert stage == "reference_audit"
        row = next(iter(packet["candidates"].values()))
        assert len(packet["candidates"]) == 1
        assert row["text"] == "Workers can bring pay claims to the board."
        return {
            "omitted": [],
            "verdicts": [
                dict(
                    id="c1",
                    status="supported",
                    presentation="effect_first",
                    term_list_evidence=[],
                    reader_status="clear",
                    reader_answer=row["text"],
                    evidence=[ref],
                )
            ],
        }

    edits = ce.verified_reference_copy(
        {"x": rule},
        {ref: "Workers can bring claims for lost pay to the board."},
        send,
        current_edits={"x": old},
        previous={
            "x": {
                "reason": "The source does not exclude applicants.",
                "rejected_text": old["text"],
            }
        },
    )
    assert edits["x"]["text"] == "Workers can bring pay claims to the board."


def test_supported_but_circular_is_repaired_with_the_rejected_draft():
    ref = "src_1:p1"
    source = {
        ref: "Businesses with at least one employee on each working day for 20 weeks this year or last year qualify."
    }
    vague = "You qualify if you are in the covered-business category."
    clear = "A business qualifies if it employed someone every working day for at least 20 weeks this year or last year."

    def send(stage, p):
        if stage == "reference_copy":
            if "corrections" in p:
                assert p["corrections"]["c1"]["rejected_text"] == vague
                assert "which businesses" in p["corrections"]["c1"]["reason"]
            return {
                "edits": [
                    dict(
                        id="c1",
                        title="Which businesses qualify",
                        text=clear if "corrections" in p else vague,
                        evidence=[ref],
                    )
                ]
            }
        wording = p["candidates"]["c1"]["text"]
        return {
            "omitted": [],
            "verdicts": [
                dict(
                    id="c1",
                    status="supported",
                    presentation="effect_first",
                    term_list_evidence=[],
                    reader_status="clear" if wording == clear else "needs_explanation",
                    reader_answer=wording if wording == clear else "",
                    field=""
                    if wording == clear
                    else "Explain which businesses qualify.",
                    evidence=[ref],
                )
            ],
        }

    result = ce.verified_reference_copy(
        {
            "a": dict(
                title="Businesses",
                text="Businesses under section 2 qualify.",
                evidence=[ref],
            )
        },
        source,
        send,
    )
    assert result["a"]["text"] == clear


def test_relative_source_reference_includes_the_rule_not_just_nearby_lines():
    source = {
        f"src_1:p{n}": s
        for n, s in enumerate(
            [
                "SEC. 1. Earlier subject",
                "(a) School buses are exempt.",
                "SEC. 2. Coverage",
                "(a) Stores that have 20 employees qualify.",
                "(b) Reports are public.",
                "(c) Notices must be posted.",
                "(d) The businesses in subsection (a) must file a report.",
            ]
        )
    }

    def send(stage, p):
        if stage == "reference_copy":
            assert "src_1:p3" in p["candidates"]["c1"]["lookup"].values()
            assert "src_1:p1" not in p["candidates"]["c1"]["lookup"].values()
            return {
                "edits": [
                    dict(
                        id="c1",
                        title="Store reports",
                        text="Stores with 20 employees must file a report.",
                        evidence=["src_1:p3", "src_1:p6"],
                    )
                ]
            }
        return {
            "omitted": [],
            "verdicts": [
                dict(
                    id="c1",
                    status="supported",
                    presentation="effect_first",
                    term_list_evidence=[],
                    reader_status="clear",
                    reader_answer="Stores with 20 employees",
                    field="",
                    evidence=["src_1:p3", "src_1:p6"],
                )
            ],
        }

    assert "a" in ce.verified_reference_copy(
        {
            "a": dict(
                title="Reports",
                text="Businesses in subsection (a) must file a report.",
                owner="src_1:p6",
                evidence=["src_1:p6"],
            )
        },
        source,
        send,
    )


def test_9129_resolves_the_exception_and_retries_only_the_unreadable_clause():
    source = {
        "src_0001:p1": "(i) an employee who is not covered under any other provision of this paragraph;",
        "src_0001:p2": "(I) a covered employer who is not described in any other subclause of this clause;",
        "src_0001:p3": "The terms have the meanings given in the Fair Labor Standards Act.",
        "src_0001:p4": "For purposes of paragraph (2)(A)(i), a reference to an employer means an employer described in paragraph (3)(A)(i)(I).",
        "src_0001:p5": "Employers must give workers a written notice.",
    }
    claims = {
        "h": {
            "title": "Employee definitions",
            "text": "For employees in section 2(2)(A)(i), use section 2(3)(A)(i)(I).",
            "evidence": ["src_0001:p3", "src_0001:p4"],
        },
        "j": {
            "title": "Written notice",
            "text": "Employers must give notice under section 4.",
            "evidence": ["src_0001:p5"],
        },
    }
    clean = "Federal wage law defines who is an employee. For workers outside the specially listed groups, the bill uses its own rules for which employers count."
    seen = []

    def send(stage, p):
        rows = p["candidates"]
        if stage == "reference_copy":
            seen.append([r["title"] for r in rows.values()])
            assert "src_0001:p1" in p["evidence"] and "src_0001:p2" in p["evidence"]
            return {
                "edits": [
                    dict(
                        id=i,
                        title=r["title"],
                        text=(clean if len(seen) > 1 else "See section 2.")
                        if r["title"] == "Employee definitions"
                        else "Employers must give workers written notice.",
                        evidence=[
                            "src_0001:p1",
                            "src_0001:p2",
                            "src_0001:p3",
                            "src_0001:p4",
                        ]
                        if r["title"] == "Employee definitions"
                        else ["src_0001:p5"],
                    )
                    for i, r in rows.items()
                ]
            }
        return {
            "verdicts": [
                dict(
                    id=i,
                    status="supported",
                    presentation="effect_first",
                    term_list_evidence=[],
                    reader_status="clear",
                    reader_answer=r["text"],
                    field="",
                    evidence=r["evidence"],
                )
                for i, r in rows.items()
            ],
            "omitted": [],
        }

    edits = ce.verified_reference_copy(claims, source, send)
    assert seen == [
        ["Employee definitions", "Written notice"],
        ["Employee definitions"],
    ]
    assert edits["h"]["text"] == clean and edits["h"]["evidence"] == [
        "src_0001:p1",
        "src_0001:p2",
        "src_0001:p3",
        "src_0001:p4",
    ]
    assert edits["j"]["evidence"] == ["src_0001:p5"]


def test_verifier_can_supply_the_worker_definition_the_draft_failed_to_cite():
    key = "src_1:p1"
    target = "src_1:p2"
    c = {
        "title": "Employee",
        "text": "For the worker in section 2(2)(A)(i), federal wage law applies.",
        "evidence": [key],
    }
    wording = "Federal wage law defines employees who do not belong to another listed worker group."

    def send(stage, p):
        if stage == "reference_copy":
            return {
                "edits": [dict(id="c1", title="Workers", text=wording, evidence=[key])]
            }
        assert target in p["evidence"]
        return {
            "verdicts": [
                dict(
                    id="c1",
                    status="supported",
                    presentation="effect_first",
                    term_list_evidence=[],
                    reader_status="clear",
                    reader_answer=wording,
                    field="",
                    evidence=[key, target],
                )
            ],
            "omitted": [],
        }

    source = {
        key: "For purposes of paragraph (2)(A)(i), use the federal definition.",
        target: "(i) an employee who is not covered under any other provision of this paragraph;",
    }
    assert ce.verified_reference_copy({"x": c}, source, send)["x"]["evidence"] == [
        key,
        target,
    ]


def test_display_and_saved_validation_use_the_same_source_ranges_and_retain_pending():
    text = "SEC. 2. Definitions\n(a) Employees include seasonal workers.\n(b) An employer must pay the employees described in subsection (a)."
    src = [dict(source_ref="src_0001", quoted_text=text, claim_contract="claims-1")]
    evidence = ce.inventory(src)
    h, definition, rule = evidence
    c = dict(
        owner=rule,
        anchor=evidence[rule],
        title="Pay",
        text="Employers must pay workers described in subsection (a).",
        evidence=[rule],
        money=None,
        actor=None,
        recipient=None,
        modality="required",
        conditions=[],
        exceptions=[],
    )
    k = fingerprint(c)
    for edits in (
        {},
        {
            k: dict(
                title="Pay for seasonal workers",
                text="Employers must pay seasonal workers too.",
                evidence=[definition, rule],
            )
        },
    ):
        out = ce.project(src, [c], [], list(evidence), reference_edits=edits)
        assert ce.validate_saved(out, src) == out
        assert out["claim_inventory"]["accepted"] == [c]
        (row,) = out["source_review"]["policy_changes"]
        assert "subsection (a)" not in row["text"]
        if edits:
            assert row["text"] == "Employers must pay seasonal workers too."
            assert [
                text[q["local_start"] : q["local_start"] + len(q["quote"])]
                for q in row["source_quotes"]
            ] == [evidence[definition], evidence[rule]]
        assert out["claim_inventory"]["reference_pending"] == ([] if edits else [k])


def test_unavailable_audit_does_not_trigger_another_generation():
    ref = "src_1:p1"
    seen = []

    def send(stage, packet):
        seen.append(stage)
        if stage == "reference_copy":
            return {
                "edits": [
                    dict(
                        id="c1",
                        title="Notice",
                        text="Workers receive notice.",
                        evidence=[ref],
                    )
                ]
            }
        return None

    edits = ce.verified_reference_copy(
        {
            "k": dict(
                title="Notice", text="Notify workers under section 4.", evidence=[ref]
            )
        },
        {ref: "Workers must receive notice."},
        send,
    )
    assert not edits
    assert seen == ["reference_copy", "reference_audit"]


def test_a_readers_correct_teach_back_need_not_copy_model_wording():
    ref = "src_1:p1"
    rule = "After giving written notice, workers may file a claim."

    def send(stage, packet):
        if stage == "reference_copy":
            return {
                "edits": [
                    dict(id="c1", title="Filing a claim", text=rule, evidence=[ref])
                ]
            }
        return {
            "omitted": [],
            "verdicts": [
                dict(
                    id="c1",
                    status="supported",
                    presentation="effect_first",
                    term_list_evidence=[],
                    reader_status="clear",
                    reader_answer="Workers give notice in writing before filing.",
                    field="",
                    evidence=[ref],
                )
            ],
        }

    edits = ce.verified_reference_copy(
        {
            "k": dict(
                title="Claims",
                text="File a claim after complying with section 4.",
                evidence=[ref],
            )
        },
        {ref: rule},
        send,
    )
    assert edits["k"]["text"] == rule


def test_later_attempt_uses_the_actual_unresolved_clause_and_critique():
    ref = "src_1:p1"
    clause = dict(
        title="Complaints", text="Use section 3 for complaints.", evidence=[ref]
    )
    vague = "Use the appropriate process."

    def send(stage, p):
        if stage == "reference_copy":
            return {
                "edits": [dict(id="c1", title="Complaints", text=vague, evidence=[ref])]
            }
        return {
            "omitted": [],
            "verdicts": [
                dict(
                    id="c1",
                    status="supported",
                    presentation="effect_first",
                    term_list_evidence=[],
                    reader_status="needs_explanation",
                    reader_answer="",
                    field="Name who receives the complaint.",
                    evidence=[ref],
                )
            ],
        }

    state = {}
    assert not ce.verified_reference_copy(
        {"k": clause}, {ref: "The Secretary receives complaints."}, send, failures=state
    )

    def retry(stage, p):
        if stage == "reference_copy":
            assert p["corrections"]["c1"] == dict(
                reason="Name who receives the complaint.", rejected_text=vague
            )
            return {
                "edits": [
                    dict(
                        id="c1",
                        title="Complaints",
                        text="Send complaints to the Secretary.",
                        evidence=[ref],
                    )
                ]
            }
        return {
            "omitted": [],
            "verdicts": [
                dict(
                    id="c1",
                    status="supported",
                    presentation="effect_first",
                    term_list_evidence=[],
                    reader_status="clear",
                    reader_answer="The Secretary receives them.",
                    field="",
                    evidence=[ref],
                )
            ],
        }

    assert (
        ce.verified_reference_copy(
            {"k": clause},
            {ref: "The Secretary receives complaints."},
            retry,
            previous=state,
        )["k"]["text"]
        == "Send complaints to the Secretary."
    )
