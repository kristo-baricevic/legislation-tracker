"""Cited factual map carried by the existing reader review and work units.

The prose inventory is a presentation of these records, never their replacement.
Each owned citation passage has one stable record, including structural passages
with no claims. Dependency reconciliation can page these records without losing
the original conditions, definitions, or evidence.
"""

import copy

from jsonschema import Draft202012Validator, ValidationError

from .diagnostics import output_error
from .reader_citations import citation_passages
from .source_packet import canonical_json_bytes


def obj(properties):
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _arr(items, maximum=32):
    return {"type": "array", "items": items, "maxItems": maximum}


TEXT = {"type": "string", "maxLength": 400}
NULL_TEXT = {"type": ["string", "null"], "maxLength": 400}
_IDS = {**_arr({"type": "string"}, 32), "minItems": 1, "uniqueItems": True}
_LEAF = obj(
    {
        "operator": {"const": "leaf", "type": "string"},
        "text": {"type": "string", "maxLength": 6000},
        "evidence_ids": _IDS,
    }
)
CONDITION = {
    "anyOf": [
        _LEAF,
        obj(
            {
                "operator": {"enum": ["all", "any"], "type": "string"},
                "children": {**_arr({"$ref": "#/$defs/condition"}, 32), "minItems": 1},
            }
        ),
    ]
}
_MONEY = obj(
    {
        k: NULL_TEXT
        for k in (
            "amount",
            "currency",
            "measure",
            "comparator",
            "purpose",
            "period",
            "base",
        )
    }
)
_MONEY["properties"]["amount"] = {
    "type": ["string", "null"],
    "maxLength": 100,
    "pattern": r"^[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?$",
}
CLAIM = obj(
    {
        "actor": NULL_TEXT,
        "action": TEXT,
        "modality": {
            "type": "string",
            "enum": ["required", "permitted", "prohibited", "unspecified"],
        },
        "money": _arr(_MONEY),
        "conditions": {"anyOf": [{"type": "null"}, {"$ref": "#/$defs/condition"}]},
        "exceptions": _arr({"$ref": "#/$defs/condition"}),
        "evidence_ids": _IDS,
    }
)


def _evidence_ids(explanation):
    def walk(node, depth=0, nesting=0):
        if depth > 8 or nesting > 32:
            raise ValidationError("condition_depth")
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "evidence_ids":
                    if not isinstance(value, list) or any(
                        not isinstance(pid, str) for pid in value
                    ):
                        raise ValidationError("invalid_evidence_ids")
                    yield from value
                else:
                    yield from walk(value, depth + (key == "children"), nesting + 1)
        elif isinstance(node, list):
            for value in node:
                yield from walk(value, depth, nesting + 1)

    return list(dict.fromkeys(walk(explanation)))

MAX_FACT_RECORD_BYTES = 16384
MAX_FACT_CLAIMS = 32

FACTUAL_MAP_INSTRUCTIONS = """
When factual_records is requested, map EVERY assigned record_id exactly once.
A record_id is source_ref:quote_id for an owned passage. Preserve every operative
claim, condition, exception, definition and cross-reference in structured records;
the short policy/financial prose is not a replacement for this factual inventory.
Use actor, action, modality, affected_people, money, timing, conditions, exceptions
and evidence_ids. Preserve all/any condition structure and percentage bases.
Definitions retain their term, meaning and stated scope. References retain the
source wording, its target and whether it governs a condition, definition,
amendment or another relationship. Cite every detail using supplied evidence IDs.
Every claim, definition and reference must cite its record's owned passage; it
may also cite supplied context. Other passages are mapped separately. Do not
infer that a remote condition is absent, resolved or satisfied. Retain the
reference for the later reconciliation pass. Empty arrays are only for source
passages with no substantive rule, definition or reference. Keep each record
within 16384 UTF-8 JSON bytes without dropping facts or clipping source meaning.
"""


def _passages(source):
    allowed = source.get("allowed_quote_ids")
    return [
        p
        for p in citation_passages(source)
        if p["quote_id"] and (allowed is None or p["quote_id"] in allowed)
    ]


def factual_record_ids(sources):
    """Stable output obligations, excluding context-only passages."""
    return [
        f"{source['source_ref']}:{passage['quote_id']}"
        for source in sources
        if source.get("factual_map")
        for passage in _passages(source)
        if source.get("review_quote_ids") is None
        or passage["quote_id"] in source["review_quote_ids"]
    ]


def factual_evidence(sources):
    """Hydrate only original passages actually supplied; never generated quotes."""
    return {
        f"{source['source_ref']}:{passage['quote_id']}": {
            "source_ref": source["source_ref"],
            "quote_id": passage["quote_id"],
            "quote": passage["text"],
        }
        for source in sources
        for passage in _passages(source)
    }


def record_evidence_ids(record):
    """Include evidence nested in every condition and exception, with depth caps."""
    return _evidence_ids(record)


def factual_records_schema(sources, *, aggregate=False):
    assigned = factual_record_ids(sources)
    evidence = factual_evidence(sources)
    evidence_id = {"type": "string"}
    record_id = {"type": "string"}
    if not aggregate:
        if evidence:
            evidence_id["enum"] = list(evidence)
        if assigned:
            record_id["enum"] = assigned
    ids = {
        "type": "array",
        "items": evidence_id,
        "minItems": 1,
        "maxItems": 32,
        "uniqueItems": True,
    }
    condition = copy.deepcopy(CONDITION)
    condition["anyOf"][0]["properties"]["evidence_ids"] = ids
    claim = copy.deepcopy(CLAIM)
    claim["properties"]["evidence_ids"] = ids
    for field in ("affected_people", "timing"):
        claim["properties"][field] = {
            "type": "array",
            "items": copy.deepcopy(TEXT),
            "maxItems": 32,
        }
        claim["required"].append(field)
    definition = obj(
        {
            "term": copy.deepcopy(TEXT),
            "meaning": {"type": "string", "minLength": 1, "maxLength": 6000},
            "scope": copy.deepcopy(NULL_TEXT),
            "evidence_ids": ids,
        }
    )
    reference = obj(
        {
            "text": {"type": "string", "minLength": 1, "maxLength": 1200},
            "target": copy.deepcopy(TEXT),
            "relation": {
                "type": "string",
                "enum": ["condition", "definition", "amendment", "other"],
            },
            "evidence_ids": ids,
        }
    )
    return {
        "type": "array",
        "minItems": len(assigned),
        "maxItems": len(assigned),
        "items": obj(
            {
                "record_id": record_id,
                "claims": {
                    "type": "array",
                    "maxItems": MAX_FACT_CLAIMS,
                    "items": claim,
                },
                "definitions": {"type": "array", "maxItems": 32, "items": definition},
                "references": {"type": "array", "maxItems": 32, "items": reference},
            }
        ),
        "$defs": {"condition": condition},
    }


def _validate_detail_numbers(detail, evidence, path):
    from .citations import citation_spans
    from .funding_roles import funding_decisions, required_claim_conflicts
    from .percentage_bases import cited_percentage_bases, percentage_base_conflicts
    from .reader_integrity import validate_numbers

    def strings(value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict):
            for key, child in value.items():
                if key not in {"evidence_ids", "conditions", "exceptions"}:
                    yield from strings(child)
        elif isinstance(value, list):
            for child in value:
                yield from strings(child)

    text = " ".join(strings(detail))
    quotes = [evidence[pid] for pid in detail["evidence_ids"]]
    cited = cited_percentage_bases(q["quote"] for q in quotes)
    cited_funding = funding_decisions(quote["quote"] for quote in quotes)
    for money in detail.get("money", []):
        amount = money.get("amount")
        if amount is not None:
            if str(money.get("currency") or "").lower() in {
                "usd",
                "$",
                "dollar",
                "dollars",
                "us dollars",
                "u.s. dollars",
            }:
                text += f" ${amount}"
                if required_claim_conflicts(detail, money, cited_funding):
                    raise output_error("reader_amount_conflict", path)
            if str(money.get("measure") or "").lower() in {
                "%",
                "percent",
                "percentage",
            }:
                if percentage_base_conflicts(amount, money.get("base"), cited):
                    raise output_error("reader_amount_conflict", path)
                text += f" {amount}%"
    validate_numbers(
        {
            "text": text,
            "source_quotes": quotes,
        },
        path=path,
        factual_claim=detail if "action" in detail else None,
    )
    # A condition can cite another section. Its amounts belong to that leaf,
    # while the principal rule is supported by the claim's own citations.
    pending = [*detail.get("exceptions", [])]
    if detail.get("conditions"):
        pending.append(detail["conditions"])
    while pending:
        node = pending.pop()
        if node["operator"] == "leaf":
            quotes = [evidence[pid] for pid in node["evidence_ids"]]
            if any(citation_spans(quote["quote"], node["text"]) for quote in quotes):
                # The leaf can quote the predicate after "if". Its place in the
                # tree makes it a prerequisite, not an assertion of spending.
                continue
            validate_numbers(
                {"text": node["text"], "source_quotes": quotes},
                path=path,
            )
        else:
            pending.extend(node["children"])


def resolve_factual_records(records, sources, *, aggregate=False):
    """Validate complete ownership and original evidence, retaining typed facts."""
    # Bound recursive condition input before asking JSON Schema to walk it.
    record_evidence_ids(records)
    schema = factual_records_schema(sources, aggregate=aggregate)
    Draft202012Validator(schema).validate(records)
    return resolve_validated_factual_records(records, sources)


def resolve_validated_factual_records(records, sources):
    """Resolve ownership and evidence after the containing schema passes."""
    expected = factual_record_ids(sources)
    actual = [record["record_id"] for record in records]
    if len(actual) != len(set(actual)) or set(actual) != set(expected):
        raise output_error(
            "reader_coverage_incomplete", ["source_review", "factual_records"]
        )
    evidence = factual_evidence(sources)
    for index, record in enumerate(records):
        path = ["source_review", "factual_records", index]
        if len(canonical_json_bytes(record)) > MAX_FACT_RECORD_BYTES:
            raise ValidationError(
                "factual_record_capacity", validator="maxLength", path=path
            )
        if not set(record_evidence_ids(record)) <= set(evidence):
            raise output_error("citation_reference_unknown", path)
        for category in ("claims", "definitions", "references"):
            for detail in record[category]:
                if record["record_id"] not in detail["evidence_ids"]:
                    raise output_error("reader_target_invalid", [*path, category])
                _validate_detail_numbers(detail, evidence, [*path, category])
    by_id = {record["record_id"]: record for record in records}
    return [copy.deepcopy(by_id[record_id]) for record_id in expected]
