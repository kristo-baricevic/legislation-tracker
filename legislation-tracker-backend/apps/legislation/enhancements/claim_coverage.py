"""Passage coverage judges the visible rules, not the ancestry of a draft."""

from collections import defaultdict

from .financial_claims import fingerprint, mechanically_supported
from .claim_reader import display, standalone_marker


def state(status, *, claims=(), rules=(), disputes=(), tries=0):
    return dict(
        status=status,
        explained_by=sorted(set(claims)),
        remaining_rules=list(dict.fromkeys(rules)),
        audit_disputes=sorted(set(disputes)),
        audit_status=(
            "unlinked_replacement"
            if disputes and status in CLOSED
            else "open_dispute" if disputes else "no_dispute"
        ),
        first_pass=status,
        repair_attempts=tries,
    )


CLOSED = {"complete", "no_material_change"}
OPEN = {"missing", "uncertain", "unread", "unreviewed"}


def reviewed_sources(scans, ledger):
    incomplete = {
        k.partition(":")[0]
        for k, v in (ledger or {}).items()
        if v["status"] in {"unread", "unreviewed"}
    }
    return [s["source_ref"] for s in scans if s["source_ref"] not in incomplete]


def reconcile_legacy(inventory, responses):
    """Classify evidence of work, not truth: never silently close a historical gap."""
    seen, parents, latest, contradictory = set(), set(), {}, set()
    for response in responses:
        if not isinstance(response, dict):
            continue
        if "claims" in response:
            parents.update(response.get("_scanned_units", ()))
        for c in response.get("claims", []):
            if isinstance(c, dict) and isinstance(c.get("owner"), str):
                seen.add(c["owner"])
        for v in response.get("coverage", []):
            if isinstance(v, dict) and isinstance(v.get("owner"), str):
                latest[v["owner"]] = v.get("status")
                contradictory.discard(v["owner"])
                if v.get("status") in CLOSED and v["owner"] in response.get(
                    "omitted", []
                ):
                    contradictory.add(v["owner"])
    ledger = {
        **{k: state("legacy_reviewed") for k in inventory["checked"]},
        **{
            k: state(
                ("missing" if latest[k] == "missing" else "uncertain")
                if k in latest
                else (
                    "unreviewed"
                    if k in seen or k.rsplit(".", 1)[0] in parents
                    else "unread"
                )
            )
            for k in inventory["gaps"]
        },
    }
    for k in inventory["gaps"]:
        ledger[k]["reason"] = (
            "conflicting_review"
            if k in contradictory
            else (
                "no_saved_first_read"
                if ledger[k]["status"] == "unread"
                else (
                    "no_saved_review"
                    if ledger[k]["status"] == "unreviewed"
                    else (
                        "review_marked_missing"
                        if latest.get(k) == "missing"
                        else "needs_targeted_review"
                    )
                )
            )
        )
    return ledger


def legacy_for_attempt(inventory, enhancement, max_sequence):
    from apps.legislation.models import BillEnhancementStep

    records = (
        BillEnhancementStep.objects.filter(
            attempt__enhancement=enhancement,
            attempt__sequence__lte=max_sequence,
            status="validated",
        )
        .order_by("pk")
        .values_list("result_json", "unit_ids")
    )
    return reconcile_legacy(
        inventory,
        ({**(r or {}), "_scanned_units": units} for r, units in records.iterator()),
    )


def review_batch(
    evidence,
    owned,
    send,
    accepted,
    ledger,
    *,
    repairing=False,
    review_only=False,
    money_gaps=None,
    reader_copy=None,
    reference_edits=None,
    duplicate_of=(),
):
    owned = sorted(set(owned))
    for k in owned:
        if standalone_marker(evidence[k]):
            ledger[k] = state("no_material_change")
    owned = [k for k in owned if ledger.get(k, {}).get("status") not in CLOSED]
    if not owned:
        return []
    target = set(owned)
    existing = {
        fingerprint(c): c for c in accepted if target.intersection(c["evidence"])
    }
    prior = {
        f"v{i}": c
        for i, (cid, c) in enumerate(existing.items(), 1)
        if cid not in duplicate_of
    }
    shown = {}
    for key, c in prior.items():
        cid = fingerprint(c)
        edit = (reference_edits or {}).get(cid, {})
        shown[key] = dict(
            owner=c["owner"],
            title=edit.get("title", c["title"]),
            text=edit.get("text", (reader_copy or {}).get(cid, c["text"])),
            evidence=edit.get("evidence", c["evidence"]),
        )
    packet = {"owned": owned, "evidence": evidence}
    if prior:
        packet["already_verified"] = list(shown.values())
    questions = {
        k: ledger[k]["remaining_rules"]
        for k in owned
        if ledger.get(k, {}).get("remaining_rules")
    }
    issues = {
        k: {fingerprint([k, q])[:20]: q for q in qs} for k, qs in questions.items()
    }
    if issues:
        packet["outstanding_rules"] = issues
    draft = (
        {"claims": []}
        if review_only
        else send("repair" if repairing else "extract", packet)
    )
    tries = {
        k: ledger.get(k, {}).get("repair_attempts", 0) + int(repairing) for k in owned
    }
    if draft is None:
        for k in owned:
            ledger.setdefault(
                k,
                state(
                    "unread"
                    if getattr(send, "outcome", None) in {"budget", "size"}
                    else "unreviewed"
                ),
            )
            ledger[k]["repair_attempts"] = tries[k]
            ledger[k]["reason"] = getattr(send, "outcome", None) or "no_draft"
        return []
    candidates = {}
    possible_money = set()
    for c in draft["claims"]:
        if (
            isinstance(c, dict)
            and isinstance(c.get("owner"), str)
            and c["owner"] in target
        ):
            c = {**c, "anchor": evidence[c["owner"]]}
            if isinstance(c.get("money"), dict):
                possible_money.add(c["owner"])
            if (
                mechanically_supported(c, evidence, target)
                and fingerprint(c) not in existing
            ):
                candidates[fingerprint(c)] = c
    items = {f"c{i}": c for i, c in enumerate(candidates.values(), 1)}
    audit = send(
        "audit",
        {
            **packet,
            "coverage_version": 2,
            "candidates": {k: display(c) for k, c in items.items()},
            "active_explanations": shown,
        },
    )
    if audit is None:
        for k in owned:
            ledger.setdefault(k, state("unreviewed"))
            ledger[k]["repair_attempts"] = tries[k]
            ledger[k]["reason"] = getattr(send, "outcome", None) or "no_review"
        return []
    votes, decisions = defaultdict(list), defaultdict(list)
    for row in audit["verdicts"]:
        votes[row["id"]].append(row)
    for row in audit["coverage"]:
        decisions[row["owner"]].append(row)
    kept = {}
    for key, c in items.items():
        rows = votes[key]
        if (
            len(rows) == 1
            and rows[0]["status"] == "supported"
            and c["owner"] in rows[0]["evidence"]
            and set(rows[0]["evidence"]) <= evidence.keys()
        ):
            kept[key] = {
                **c,
                "evidence": list(dict.fromkeys(c["evidence"] + rows[0]["evidence"])),
            }
    active = {**prior, **kept}
    for k in owned:
        rows = decisions[k]
        row = rows[0] if len(rows) == 1 else {}
        status = row.get("status", "unreviewed" if not rows else "uncertain")
        ids = set(row.get("explained_by", []))
        supported = {
            cid for cid in ids if cid in active and k in active[cid]["evidence"]
        }
        rules = row.get("remaining_rules", [])
        resolved = {
            v["rule_id"]
            for v in row.get("resolutions", [])
            if v.get("explanation_id") in supported
        }
        carried = [q for rid, q in issues.get(k, {}).items() if rid not in resolved]
        rules = list(dict.fromkeys([*rules, *carried]))
        rejected = [
            fingerprint(c)
            for cid, c in items.items()
            if cid not in kept and c["owner"] == k
        ]
        if (
            ids != supported
            or status == "complete"
            and not supported
            or status == "no_material_change"
            and (
                ids
                or k in possible_money
                or k in (money_gaps or {})
                or any(c["owner"] == k for c in active.values())
            )
            or status in CLOSED
            and rules
        ):
            status = "uncertain"
        if status not in CLOSED and not rules:
            rules = questions.get(k, [])
        previous = ledger.get(k, {})
        ledger[k] = state(
            status,
            claims=[fingerprint(active[cid]) for cid in supported],
            rules=rules,
            disputes=[*ledger.get(k, {}).get("audit_disputes", []), *rejected],
            tries=tries[k],
        )
        if repairing:
            ledger[k]["first_pass"] = previous.get(
                "first_pass", previous.get("status", "unread")
            )
        links = dict(previous.get("resolved_rules", {}))
        links.update(
            {
                r["rule_id"]: fingerprint(active[r["explanation_id"]])
                for r in row.get("resolutions", [])
                if r["rule_id"] in issues.get(k, {})
                and r.get("explanation_id") in supported
            }
        )
        if links:
            ledger[k]["resolved_rules"] = links
        if status in OPEN and not rules:
            ledger[k]["reason"] = (
                "no_review_decision" if not row else "inconclusive_review"
            )
        if money_gaps is not None and status in OPEN and k in possible_money:
            money_gaps.setdefault(k, [])
    return list(kept.values())
