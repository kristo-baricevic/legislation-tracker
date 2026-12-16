"""A rejected explanation is a local coverage gap, not a failed bill."""

import re
from collections import Counter, defaultdict
from decimal import Decimal

from .financial_claims import fingerprint, mechanically_supported, money_badge


def display(c):
    return {
        **{k: v for k, v in c.items() if k != "anchor"},
        "amount_display": money_badge(c["money"]) if c["money"] else "",
    }


def _can_represent(first, keep):
    if (
        bool(first["money"]) != bool(keep["money"])
        or first["owner"] not in keep["evidence"]
    ):
        return False
    if not set(first["evidence"]) <= set(keep["evidence"]):
        return False
    a, m = first["money"], keep["money"]
    if first["modality"] != keep["modality"]:
        return False
    if a and (
        a["kind"] != m["kind"]
        or (a["unit"] and a["unit"] != m["unit"])
        or (a["period"] and a["period"] != m["period"])
        or (a["recurrence"] and a["recurrence"] != m["recurrence"])
        or (a["measure"] == "percent" and a["base"] != m["base"])
        or (
            a["value"] is not None
            and (
                m["value"] is None
                or a["measure"] != m["measure"]
                or Decimal(a["value"]) != Decimal(m["value"])
            )
        )
        or (
            a["comparator"] not in {"unknown", "unspecified", m["comparator"]}
            and (a["comparator"], m["comparator"])
            not in {("at_least", "higher_of"), ("at_most", "lower_of")}
        )
        or (a["comparator"] == "between" and a["benchmark"] != m["benchmark"])
    ):
        return False
    return True


def consolidate(claims, evidence, send, *, duplicate_of=None):
    """Join only independently verified equivalents. Shared citations alone never erase a row."""
    claims = list({fingerprint(c): c for c in claims}.values())
    owners = defaultdict(list)
    for i, c in enumerate(claims):
        owners[c["owner"]].append(i)
    neighbors = defaultdict(set)
    for i, c in enumerate(claims):
        for ref in c["evidence"]:
            for j in owners[ref]:
                if j == i or bool(c["money"]) != bool(claims[j]["money"]):
                    continue
                if _can_represent(claims[j], c) or _can_represent(c, claims[j]):
                    neighbors[i].add(j)
                    neighbors[j].add(i)
    dropped = set()
    visited = set()
    for start in sorted(neighbors):
        if start in visited:
            continue
        group = set()
        queue = [start]
        while queue:
            i = queue.pop()
            if i not in group:
                group.add(i)
                queue.extend(neighbors[i] - group)
        visited.update(group)
        ids = {f"c{k}": i for k, i in enumerate(sorted(group), 1)}
        reverse = {i: k for k, i in ids.items()}
        allowed = {
            k: sorted(
                reverse[j] for j in neighbors[i] if _can_represent(claims[i], claims[j])
            )
            for k, i in ids.items()
        }
        if not any(allowed.values()):
            continue
        refs = {r for i in group for r in claims[i]["evidence"]}
        response = send(
            "consolidate",
            {
                "candidates": {k: display(claims[i]) for k, i in ids.items()},
                "eligible_keep_ids": allowed,
                "evidence": {r: evidence[r] for r in sorted(refs)},
            },
        )
        pairs = (response or {}).get("duplicates", [])
        children = Counter(p["repeat"] for p in pairs)
        for p in pairs:
            src, dst = p["repeat"], p["keep"]
            if (
                src not in ids
                or dst not in ids
                or children[src] != 1
                or dst in children
            ):
                continue
            i, j = ids[src], ids[dst]
            if dst not in allowed[src]:
                continue
            dropped.add(i)
            if duplicate_of is not None:
                duplicate_of[fingerprint(claims[i])] = fingerprint(claims[j])
    return [c for i, c in enumerate(claims) if i not in dropped]


_QUOTED_MARKER_ONLY_RE = re.compile(
    r"^[\s.,;:\-\u2014\"'“”]*(?:\[\[QUOTED_BLOCK_(?:START|END)\]\][\s.,;:\-\u2014\"'“”]*)+$"
)


def standalone_marker(text):
    # Bare numbering tokens and internal quoted-block markers are unambiguously
    # structural without context.
    return bool(
        re.fullmatch(r"\s*(?:\([A-Za-z0-9]+\)\s*)+", text)
        or _QUOTED_MARKER_ONLY_RE.fullmatch(text)
    )


def assess_batch(evidence, owned, send, *, unresolved_money=None, retained=()):
    # A standalone numbering token is structure, not an obligation. Keep it
    # in the source catalog so stored citations and offsets remain stable.
    owned = {k for k in owned if not standalone_marker(evidence[k])}
    if not owned:
        return [], set()
    packet = {"owned": sorted(owned), "evidence": evidence}
    retained = [c for c in retained if owned.intersection(c["evidence"])]
    if retained:
        packet["already_verified"] = [
            {k: v for k, v in c.items() if k != "anchor"} for c in retained
        ]
        packet["correction_instruction"] = (
            "Explain only material rules still missing. Do not repeat the verified rules."
        )
    money_sources = {}
    challenged = set()
    draft = send("extract", packet)
    correcting_extraction = draft is None
    if correcting_extraction:
        draft = send(
            "repair",
            {
                **packet,
                "omitted": sorted(owned),
                "disputed": [],
                "disputed_fields": {},
                "verified_anchors": [],
            },
        )
        if draft is None:
            return [], owned

    def audit(claims, scope, retained=(), originals=None):
        candidates, disputed = {}, []
        reasons = {}
        for claim in claims:
            if (
                isinstance(claim, dict)
                and isinstance(claim.get("money"), dict)
                and isinstance(claim.get("owner"), str)
                and claim["owner"] in scope
            ):
                refs = claim.get("evidence", [])
                money_sources.setdefault(claim["owner"], set()).update(
                    r
                    for r in (refs if isinstance(refs, list) else [])
                    if isinstance(r, str) and r in evidence
                )
            if (
                isinstance(claim, dict)
                and isinstance(claim.get("owner"), str)
                and claim["owner"] in evidence
            ):
                claim = {**claim, "anchor": evidence[claim["owner"]]}
            if not mechanically_supported(claim, evidence, scope):
                disputed.append(claim)
                reasons[fingerprint(claim)] = (
                    "Invalid claim shape, citation, amount, or numeric relationship. Check against the original evidence."
                )
                continue
            key = fingerprint(claim)
            candidates[key] = claim
        # The request cache already hashes all content. Make the identifiers
        # the model must copy cheap and unambiguous within this one request.
        candidates = {f"c{i}": c for i, c in enumerate(candidates.values(), 1)}
        linked_refs = scope | {
            ref for c in candidates.values() for ref in c["evidence"]
        }
        retained = [c for c in retained if linked_refs.intersection(c["evidence"])]
        verdict = send(
            "audit",
            {
                **packet,
                "owned": sorted(scope),
                "candidates": {
                    k: {
                        **{
                            field: value
                            for field, value in v.items()
                            if field != "anchor"
                        },
                        "amount_display": money_badge(v["money"]) if v["money"] else "",
                    }
                    for k, v in candidates.items()
                },
                "already_verified": [
                    {k: v for k, v in c.items() if k != "anchor"} for c in retained
                ],
                **({"original_disputes": originals} if originals else {}),
            },
        )
        if verdict is None:
            return [], list(claims), set(scope), reasons, set()
        by_id = {}
        for v in verdict["verdicts"]:
            by_id.setdefault(v["id"], []).append(v)
        # A rejected draft is not necessarily a bad draft: the audit can be
        # internally inconsistent. Recheck the unchanged candidate before rewriting.
        challenge = {
            k: display(c)
            for k, c in candidates.items()
            if len(by_id.get(k, [])) == 1
            and by_id[k][0]["status"] == "contradicted"
            and fingerprint(c) not in challenged
        }
        if challenge:
            challenged.update(fingerprint(candidates[k]) for k in challenge)
            for k, c in challenge.items():
                checked_refs = set(c["evidence"]) | set(by_id[k][0]["evidence"])
                c["evidence"] = [r for r in evidence if r in checked_refs]
            refs = {
                r
                for k, c in challenge.items()
                for r in [*c["evidence"], *by_id[k][0]["evidence"]]
                if r in evidence
            }
            packet2 = {
                "candidates": challenge,
                "evidence": {r: evidence[r] for r in sorted(refs)},
                "objections": {k: by_id[k][0]["field"] for k in challenge},
                "owned": sorted(scope),
            }
            response = send("recheck", packet2)
            decisions = (response or {}).get("decisions", [])
            counts = Counter(d["id"] for d in decisions)
            for d in decisions:
                k = d["id"]
                if k not in challenge or counts[k] != 1 or d["finding"] != "faithful":
                    continue
                cited = set(d["source_ids"])
                if (
                    candidates[k]["owner"] in cited
                    and cited <= set(challenge[k]["evidence"])
                    and d["resolution"].strip()
                ):
                    by_id[k] = [
                        {
                            "status": "supported",
                            "evidence": list(
                                dict.fromkeys(
                                    [
                                        *candidates[k]["evidence"],
                                        *(
                                            r
                                            for r in by_id[k][0]["evidence"]
                                            if r in evidence
                                        ),
                                    ]
                                )
                            ),
                        }
                    ]
        accepted = []
        accepted_ids = set()
        for key, claim in candidates.items():
            votes = by_id.get(key, [])
            if (
                len(votes) == 1
                and votes[0]["status"] == "supported"
                and claim["owner"] in votes[0]["evidence"]
                and set(votes[0]["evidence"]) <= evidence.keys()
            ):
                accepted_ids.add(key)
                accepted.append(
                    {
                        **claim,
                        "evidence": list(
                            dict.fromkeys([*claim["evidence"], *votes[0]["evidence"]])
                        ),
                    }
                )
            else:
                disputed.append(claim)
                reasons[fingerprint(claim)] = (
                    votes[0]["field"]
                    if len(votes) == 1
                    else "Missing or conflicting verdict."
                )
        accounted = {ref for c in [*accepted, *retained] for ref in c["evidence"]}
        receipts = {}
        for row in verdict["coverage"]:
            receipts.setdefault(row["owner"], []).append(row["status"])
        missing = set(verdict["omitted"]) | {
            owner
            for owner in scope
            if not (
                receipts.get(owner) == ["no_material_change"]
                or (receipts.get(owner) == ["complete"] and owner in accounted)
            )
        }
        resolutions = set()
        for r in verdict.get("resolutions", []):
            d, c = r["dispute_id"], r["candidate_id"]
            if (
                d in (originals or {})
                and c in accepted_ids
                and originals[d]["owner"] == candidates[c]["owner"]
            ):
                resolutions.add(d)
        return (
            accepted,
            disputed,
            missing if missing <= scope else set(scope),
            reasons,
            resolutions,
        )

    good, disputed, missing, reasons, _ = audit(draft["claims"], owned, retained)

    def owners(claims, scope):
        if any(
            not isinstance(v, dict) or not isinstance(v.get("owner"), str)
            for v in claims
        ):
            return set(scope)
        refs = {v["owner"] for v in claims}
        return refs if refs <= scope else set(scope)

    scope = missing | owners(disputed, owned)
    if scope and not correcting_extraction:
        repaired = send(
            "repair",
            {
                **packet,
                "owned": sorted(scope),
                "disputed": disputed,
                "disputed_fields": [
                    {
                        "dispute": i,
                        "owner": c.get("owner") if isinstance(c, dict) else None,
                        "draft_text": c.get("text") if isinstance(c, dict) else None,
                        "problem": reasons.get(
                            fingerprint(c),
                            "Review this obligation against its cited source.",
                        ),
                    }
                    for i, c in enumerate(disputed, 1)
                ],
                "omitted": sorted(missing),
                "verified_anchors": [c["anchor"] for c in good if c["owner"] in scope],
            },
        )
        if repaired:
            counts = Counter(
                c["owner"]
                for c in disputed
                if isinstance(c, dict) and isinstance(c.get("owner"), str)
            )
            originals = {
                f"d{i}": c
                for i, c in enumerate(disputed, 1)
                if isinstance(c, dict)
                and isinstance(c.get("owner"), str)
                and counts[c["owner"]] > 1
            }
            replacements, rejected, omissions, _, resolved = audit(
                repaired["claims"], scope, [*retained, *good], originals
            )
            # A fresh explicit audit can recognize a nonoperative heading.
            # No receipt, or an unrepaired disputed claim, remains a gap.
            covered = {(c["owner"], c["anchor"]) for c in replacements}
            unbound = any(
                not isinstance(c, dict)
                or not isinstance(c.get("anchor"), str)
                or not isinstance(c.get("owner"), str)
                or c["owner"] not in owned
                for c in disputed
            )
            remaining = (
                set(scope)
                if unbound
                else {
                    c["owner"]
                    for c in disputed
                    if (c["owner"], c["anchor"]) not in covered
                }
            )
            scope = (
                owners(rejected, scope)
                | omissions
                | (remaining & owned)
                | {
                    c["owner"]
                    for k, c in originals.items()
                    if k not in resolved and c["owner"] in owned
                }
            )
            good.extend(replacements)
    if unresolved_money is not None:
        for owner in scope & money_sources.keys():
            unresolved_money[owner] = sorted(money_sources[owner] - {owner})
    return list({fingerprint(c): c for c in good}.values()), scope
