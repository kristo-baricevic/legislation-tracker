"""Cost ceilings and owned batches for a source-pinned, unfinished-only run."""

from dataclasses import replace
from math import ceil


def owns_any(batch, passage_ids):
    owner = batch.request_envelope["source_packet"]["sources"][0]
    quotes = owner.get("review_quote_ids")
    parents = (
        {f"{owner['source_ref']}:{q}" for q in quotes} if quotes is not None else None
    )
    return any(
        k.partition(":")[0] == owner["source_ref"]
        and (parents is None or k.rsplit(".", 1)[0] in parents)
        for k in passage_ids
    )


def unfinished_claim_work(inventory):
    from .financial_claims import fingerprint

    gaps = set(inventory.get("gaps", []))
    fields = ("copy_pending", "reference_pending")
    needs_summary = not inventory.get("summary") or inventory.get("summary_pending")
    if not any(inventory.get(field) for field in fields) and not (
        needs_summary and inventory.get("duplicate_of")
    ):
        return (
            gaps,
            bool(needs_summary and inventory.get("accepted")),
            {field: [] for field in fields},
        )
    accepted = {fingerprint(c): c for c in inventory.get("accepted", [])}
    for duplicate in inventory.get("duplicate_of", {}):
        accepted.pop(duplicate, None)
    summary = bool(accepted and needs_summary)
    pending = {
        field: [accepted[k] for k in inventory.get(field, []) if k in accepted]
        for field in fields
    }
    return gaps, summary, pending


def unfinished_budget(plan, inventory):
    budget = plan.source_manifest["budget"]
    parents, summary_pending, pending = unfinished_claim_work(inventory)
    n = sum(owns_any(b, parents) for b in plan.reader_batches)
    needs_summary = bool(n or summary_pending)
    summary = (2 + budget.get("summary_call_reserve", 0)) if needs_summary else 0
    from .claim_execution import inventory as evidence_inventory
    from .financial_claims import VERSION

    evidence = evidence_inventory(
        [s for s in plan.source_snapshot if s.get("claim_contract") == VERSION]
    )
    groups = {}
    for field, size_limit in (("copy_pending", 32000), ("reference_pending", 64000)):
        for c in pending[field]:
            group = groups.setdefault((field, bool(c.get("money"))), [0, 0, set(), 0])
            refs = set(c["evidence"])
            text = len(c["text"].encode())
            extra = sum(
                len(evidence.get(r, "").encode()) + len(r) + 8 for r in refs - group[2]
            )
            if group[1] and (
                group[1] + text + extra > size_limit
                or (field == "reference_pending" and group[3] > 9000)
            ):
                group[0] += 1
                group[1:] = [0, set(), 0]
                extra = sum(
                    len(evidence.get(r, "").encode()) + len(r) + 8 for r in refs
                )
            group[1] += text + extra
            group[2].update(refs)
            group[3] += text
    # Reserve a draft/review and one correction per batch of pending wording,
    # not two calls per already-approved sentence. Never enlarge the confirmed cap.
    edits = sum(group[0] + 1 for group in groups.values())
    copy = min(
        4 * edits + (budget.get("section_copy_reserve", 0) if n else 0),
        budget["maximum_calls"],
    )
    maximum = min(budget["maximum_calls"], max(1, 4 * n + summary + copy))
    return {
        **budget,
        "maximum_calls": maximum,
        "planned_calls": min(maximum, 2 * (n + int(needs_summary) + edits)),
        "maximum_input": min(
            budget["maximum_input"],
            maximum * ceil(budget["maximum_input"] / budget["maximum_calls"]),
        ),
        "maximum_output": min(
            budget["maximum_output"], maximum * budget["maximum_request_output"]
        ),
        "first_read_batches": n,
        "summary_call_reserve": max(0, summary - 2),
        "section_copy_reserve": min(copy, max(0, maximum - 4 * n - summary)),
        "split_call_reserve": max(0, maximum - 2 * n - summary - copy),
    }


def apply_budget(plan, budget):
    def scoped(p):
        return replace(
            p,
            source_manifest={**p.source_manifest, "budget": budget},
            estimated_input_tokens=budget["maximum_input"],
        )

    return replace(
        scoped(plan), reader_batches=tuple(scoped(b) for b in plan.reader_batches)
    )
