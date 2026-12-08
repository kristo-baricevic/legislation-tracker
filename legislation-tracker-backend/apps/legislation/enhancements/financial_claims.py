"""Versioned wire contract shared by extraction, audit and targeted repair."""

import hashlib
import json
import re
from decimal import Decimal

from jsonschema import Draft202012Validator

from .funding_roles import dollar_amounts
from .source_packet import canonical_json_bytes

VERSION = "claims-1"
TEXT = {"type": "string", "minLength": 1, "maxLength": 800}
NULL_TEXT = {"type": ["string", "null"], "maxLength": 800}


def obj(**fields):
    return {
        "type": "object",
        "properties": fields,
        "required": list(fields),
        "additionalProperties": False,
    }


def array(items):
    return {"type": "array", "items": items}


def enum(*values):
    return {"type": "string", "enum": list(values)}


MONEY = obj(
    kind=enum(
        "appropriation",
        "authorization",
        "grant",
        "tax_credit",
        "set_aside",
        "payment",
        "fee",
        "tax",
        "fine",
        "damages",
        "fund_deposit",
        "threshold",
        "other",
    ),
    value={"type": ["string", "null"], "pattern": r"^[0-9]{1,20}(?:\.[0-9]{1,10})?$"},
    measure=enum("USD", "percent", "unspecified", "unknown"),
    comparator=enum(
        "exact",
        "at_least",
        "at_most",
        "greater_than",
        "less_than",
        "between",
        "higher_of",
        "lower_of",
        "unspecified",
        "unknown",
    ),
    benchmark=NULL_TEXT,
    base=NULL_TEXT,
    unit=NULL_TEXT,
    period=NULL_TEXT,
    recurrence=NULL_TEXT,
    purpose=NULL_TEXT,
)
MONEY["properties"]["kind"]["description"] = (
    "Classify the legal effect. Authorization allows Congress to provide money later; "
    "appropriation actually provides spending authority. Use tax_credit for tax credits "
    "and grant for grant programs. Damages compensate an injured person. "
    "A fund deposit directs where collected money goes. Use other only if no category fits."
)
CLAIM = obj(
    owner=TEXT,
    # A server-owned verbatim passage is not model-written reader prose.
    anchor={"type": "string", "minLength": 1},
    evidence=array(TEXT),
    title=TEXT,
    text=TEXT,
    money={
        "anyOf": [MONEY, {"type": "null"}],
        "description": "Include project-cost triggers, wage floors, grants, tax credits and limits. A monetary example of harm or a personal income eligibility cutoff is not by itself a financial provision: explain it in the policy text with money null. Preserve the printed numeric boundary: greater_than and less_than exclude the boundary; at_least and at_most include it. For a numeric range (such as between $100 million and $200 million), use comparator between with value as the lower bound and benchmark as the numeric upper bound. Never add or subtract a cent.",
    },
    actor=NULL_TEXT,
    recipient=NULL_TEXT,
    modality=enum("required", "permitted", "prohibited", "stated", "unknown"),
    conditions=array(TEXT),
    exceptions=array(TEXT),
)
EXTRACT = obj(
    claims=array(obj(**{k: v for k, v in CLAIM["properties"].items() if k != "anchor"}))
)
SYNOPSIS = obj(
    sentences=array(obj(text={"type": "string", "minLength": 1}, claim_ids=array(TEXT)))
)
AUDIT = obj(
    verdicts=array(
        obj(
            id=TEXT,
            status=enum("supported", "contradicted", "insufficient_evidence"),
            field={
                "type": "string",
                "description": "For a rejection, identify the exact disputed field, explain what the source says instead, and identify the governing passage. A field name alone is not useful.",
            },
            evidence=array(TEXT),
        )
    ),
    omitted=array(TEXT),
)
COVERAGE_AUDIT = obj(
    **AUDIT["properties"],
    coverage=array(
        obj(
            owner=TEXT,
            status=enum("complete", "no_material_change", "missing", "uncertain"),
        )
    ),
)


def fingerprint(value):
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def stage_schema(stage, packet):
    schemas = {
        "structure": obj(
            decisions=array(
                obj(
                    owner=TEXT,
                    role=enum(
                        "label",
                        "short_title",
                        "amendment_intro",
                        "substantive",
                        "uncertain",
                    ),
                    implemented_by=array(TEXT),
                )
            )
        ),
        "extract": EXTRACT,
        "repair": EXTRACT,
        "audit": COVERAGE_AUDIT,
        "summary": SYNOPSIS,
        "summary_audit": AUDIT,
        "section_copy": obj(edits=array(obj(id=TEXT, text=TEXT))),
        "section_audit": AUDIT,
        "reference_copy": obj(
            edits=array(obj(id=TEXT, title=TEXT, text=TEXT, evidence=array(TEXT)))
        ),
        "reference_audit": AUDIT,
        "recheck": obj(
            decisions=array(
                obj(
                    id=TEXT,
                    finding=enum("faithful", "material_error", "insufficient_evidence"),
                    resolution=TEXT,
                    source_ids=array(TEXT),
                )
            )
        ),
        "consolidate": obj(duplicates=array(obj(repeat=TEXT, keep=TEXT))),
    }
    # Python schema templates share TEXT objects; JSON schema nodes on the
    # wire do not. Restricting owner IDs must never restrict titles or prose.
    schema = json.loads(json.dumps(schemas[stage]))

    def restrict(field, keys):
        # Very large catalogs remain locally validated. Repeating thousands
        # of options in the transport grammar can exceed provider limits.
        if 0 < len(keys) <= 200:
            field["enum"] = sorted(keys)

    fields = schema["properties"]
    if stage == "reference_audit":
        verdict = fields["verdicts"]["items"]
        verdict["properties"] = {
            "source_effect": {
                "type": "string",
                "description": "From the cited bill: what practical rule, qualifying test or existing procedure applies to whom and to what new situation?",
            },
            "draft_effect": {
                "type": "string",
                "description": "What does the visible draft actually tell the reader about that same rule? Do not supply missing information.",
            },
            **verdict["properties"],
        }
        verdict["required"].extend(["source_effect", "draft_effect"])
        verdict["properties"]["reader_status"] = enum("clear", "needs_explanation")
        verdict["properties"]["reader_answer"] = {
            "type": "string",
            "description": "Using only the visible explanation, answer the practical question in everyday words. Empty if the reader still has to look it up.",
        }
        verdict["required"].extend(["reader_status", "reader_answer"])
        verdict["properties"]["presentation"] = {
            **enum("effect_first", "term_inventory_in_prose", "unclear_lead"),
            "description": "Judge the visible title and explanation, not factual accuracy. Mark term_inventory_in_prose if they enumerate borrowed vocabulary. An operative list of affected people or conditions is not a vocabulary list.",
        }
        verdict["properties"]["term_list_evidence"] = {
            **array(TEXT),
            "description": "Exact evidence IDs containing the source's list of borrowed terms for this rule, even when the visible explanation correctly omits the list. Empty when no such list is supplied.",
        }
        verdict["required"].extend(["presentation", "term_list_evidence"])
    if stage == "reference_copy":
        edit = fields["edits"]["items"]["properties"]
        restrict(edit["id"], packet["candidates"])
        restrict(edit["evidence"]["items"], packet["evidence"])
        return schema
    if stage == "structure":
        row = fields["decisions"]["items"]["properties"]
        restrict(row["owner"], packet["owned"])
        restrict(row["implemented_by"]["items"], packet["evidence"])
        return schema
    if stage == "section_copy":
        if packet.get("money_review"):
            edit = fields["edits"]["items"]
            edit["properties"]["text"]["description"] = (
                "Use everyday words and at most 300 characters. State the financial effect, "
                "not the section number or legal formula. Do not drop a material condition."
            )
            edit["properties"]["kind"] = dict(MONEY["properties"]["kind"])
            edit["required"].append("kind")
        restrict(fields["edits"]["items"]["properties"]["id"], packet["candidates"])
        return schema
    if stage == "recheck":
        d = fields["decisions"]["items"]["properties"]
        restrict(d["id"], packet["candidates"])
        restrict(d["source_ids"]["items"], packet["evidence"])
        return schema
    if stage == "consolidate":
        for f in fields["duplicates"]["items"]["properties"].values():
            restrict(f, packet["candidates"])
        return schema
    if stage == "audit" and packet.get("original_disputes"):
        entry = obj(dispute_id={"type": "string"}, candidate_id={"type": "string"})
        restrict(entry["properties"]["dispute_id"], packet["original_disputes"])
        restrict(entry["properties"]["candidate_id"], packet["candidates"])
        fields["resolutions"] = array(entry)
        schema["required"].append("resolutions")
    if stage in {"extract", "repair"}:
        c = fields["claims"]["items"]["properties"]
        restrict(c["owner"], packet["owned"])
        restrict(c["evidence"]["items"], packet["evidence"])
    elif stage == "summary":
        restrict(
            fields["sentences"]["items"]["properties"]["claim_ids"]["items"],
            packet["claims"],
        )
    else:
        v = fields["verdicts"]["items"]["properties"]
        restrict(v["id"], packet["candidates"])
        restrict(v["evidence"]["items"], packet["evidence"])
        if stage == "audit":
            restrict(
                fields["coverage"]["items"]["properties"]["owner"], packet["owned"]
            )
            if packet.get("coverage_version") == 2:
                del fields["omitted"]
                schema["required"].remove("omitted")
                row = fields["coverage"]["items"]
                row["properties"].update(
                    explained_by=array(TEXT), remaining_rules=array(TEXT)
                )
                row["required"].extend(["explained_by", "remaining_rules"])
                if packet.get("outstanding_rules"):
                    row["properties"]["resolutions"] = array(
                        obj(rule_id=TEXT, explanation_id=TEXT)
                    )
                    row["required"].append("resolutions")
            else:
                restrict(fields["omitted"]["items"], packet["owned"])
    return schema


def usd_values(text):
    """Compare USD primitives in dollars, never floats or bare unrelated numbers."""
    cents = re.findall(r"(?<![\w.,])(\d+(?:\.\d+)?)\s*(?:cents?\b|¢)", text, re.I)
    return dollar_amounts(text) | {Decimal(c) / Decimal(100) for c in cents}


def money_badge(money):
    """Only show a stand-alone amount when its relationship is known."""
    value = money["value"]
    if value is None or money["comparator"] in {"unknown", "unspecified"}:
        return ""
    amount = f"${Decimal(value):,f}" if money["measure"] == "USD" else f"{value}%"
    if money["base"] and money["measure"] == "percent":
        amount += " of " + money["base"]
    if money["unit"] and money["measure"] == "USD":
        unit = money["unit"].strip()
        amount += (" " if unit.casefold().startswith("per ") else " per ") + unit
    comparator = money["comparator"]
    if comparator == "between":
        upper_raw = (money["benchmark"] or "").strip()
        if money["measure"] == "USD":
            upper_val = (
                Decimal(upper_raw)
                if re.fullmatch(r"[0-9]{1,20}(?:\.[0-9]{1,10})?", upper_raw)
                else next(iter(usd_values(upper_raw)), None)
            )
            upper = f"${upper_val:,f}" if upper_val is not None else upper_raw
            if money["unit"] and upper_val is not None:
                unit = money["unit"].strip()
                upper += (" " if unit.casefold().startswith("per ") else " per ") + unit
        elif money["measure"] == "percent" and re.fullmatch(
            r"[0-9]{1,20}(?:\.[0-9]{1,10})?", upper_raw
        ):
            upper = f"{upper_raw}%"
            if money["base"]:
                upper += " of " + money["base"]
        else:
            upper = upper_raw
        amount = f"{amount}–{upper}"
    elif comparator in {"higher_of", "lower_of"}:
        amount = (
            comparator.split("_")[0].capitalize()
            + " of "
            + amount
            + " or "
            + money["benchmark"]
        )
    elif comparator in {"at_most", "at_least", "greater_than", "less_than"}:
        amount = {
            "at_most": "Up to ",
            "at_least": "At least ",
            "greater_than": "More than ",
            "less_than": "Less than ",
        }[comparator] + amount
    return amount


def validate_intermediate(stage, schema, output):
    # The provider still receives the strict contract. An adapter that cannot
    # enforce it must not make one malformed sibling discard the whole batch.
    if stage in {"extract", "repair"}:
        Draft202012Validator(obj(claims=array({}))).validate(output)
    else:
        Draft202012Validator(schema).validate(output)


def mechanically_supported(claim, evidence, owned):
    if not Draft202012Validator(CLAIM).is_valid(claim):
        return False
    if any("[[" in claim[key] or "]]" in claim[key] for key in ("title", "text")):
        return False
    owner = claim["owner"]
    refs = claim["evidence"]
    if (
        owner not in owned
        or owner not in refs
        or not set(refs) <= evidence.keys()
        or claim["anchor"] not in evidence[owner]
    ):
        return False
    cited = " ".join(evidence[k] for k in refs)
    amounts = usd_values(cited)
    if not usd_values(claim["title"] + " " + claim["text"]) <= amounts:
        return False
    money = claim["money"]
    if money is None:
        return True
    value = money["value"]
    if (
        money["comparator"] in ("higher_of", "lower_of", "between")
        and not money["benchmark"]
    ):
        return False
    if money["measure"] == "USD":
        if value is None:
            return money["comparator"] in {"unspecified", "unknown"}
        if Decimal(value) not in amounts:
            return False
        if money["comparator"] == "between":
            upper_raw = money["benchmark"].strip()
            upper_vals = (
                {Decimal(upper_raw)}
                if re.fullmatch(r"[0-9]{1,20}(?:\.[0-9]{1,10})?", upper_raw)
                else usd_values(upper_raw)
            )
            return len(upper_vals) == 1 and upper_vals <= amounts
        return True
    if money["measure"] == "percent":
        percentages = set(
            map(
                Decimal,
                re.findall(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(?:percent\b|%)", cited, re.I),
            )
        )
        if not (money["base"] and value is not None and Decimal(value) in percentages):
            return False
        if money["comparator"] == "between":
            upper_raw = money["benchmark"].strip().rstrip("%").strip()
            if not re.fullmatch(r"[0-9]{1,20}(?:\.[0-9]{1,10})?", upper_raw):
                return False
            return Decimal(upper_raw) in percentages
        return True
    return value is None
