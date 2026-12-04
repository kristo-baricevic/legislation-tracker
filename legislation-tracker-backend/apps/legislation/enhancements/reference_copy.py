"""Explain cross-references from the pinned bill, keeping locators in evidence only."""

import re
from bisect import bisect_right
from collections import defaultdict

from .reader_dependencies import REFERENCE, DependencyIndex
from .usc_headings import heading_context

LEGAL_ADDRESS = re.compile(
    r"§|\b\d+\s+U\.?\s*S\.?\s*C\.?\s*\d|\b(?:chapter|title|part)\s+\d+\b|\(\w+\)(?:\(\w+\))+",
    re.I,
)
SECTION = re.compile(r"^\s*(?:SEC\.|SECTION)\s+([\w-]+)\.", re.I | re.M)


def inline_address(text):
    return bool(REFERENCE.search(text) or LEGAL_ADDRESS.search(text))


def needs_reference(claim, copy):
    return inline_address(claim["title"]) or inline_address(copy or claim["text"])


def _reader_evidence(verdict, allowed):
    """Keep glossary context in the tooltip, independently of factual support."""
    term_refs = verdict.get("term_list_evidence")
    if (
        verdict.get("presentation") != "effect_first"
        or not isinstance(term_refs, list)
        or not set(term_refs) <= set(allowed)
    ):
        return None
    return list(dict.fromkeys([*term_refs, *verdict["evidence"]]))


def verified_reference_copy(
    claims,
    evidence,
    send,
    dependencies=None,
    *,
    previous=None,
    failures=None,
    verified_definitions=(),
    current_edits=None,
    rewrite_sources=None,
):
    """Batch first drafts; correction packets contain only unsuccessful candidates."""
    if not claims:
        return {}
    by_source, sections = defaultdict(list), defaultdict(list)
    offsets = []
    parts = []
    offset = 0
    current = None
    for ref, text in evidence.items():
        offsets.append(offset)
        parts.append(text)
        offset += len(text) + 1
        head = SECTION.search(text)
        if head:
            current = head[1].casefold()
        by_source[ref.partition(":")[0]].append(ref)
        if current:
            sections[current].append(ref)

    addresses = defaultdict(list)
    refs_by_position = list(evidence)
    graph = DependencyIndex("\n".join(parts), ())
    owner_links = defaultdict(dict)
    target_context = defaultdict(dict)
    for n, node in enumerate(graph.nodes):
        parent_path = list(reversed(graph.ancestors(n))) + [n]
        path = "".join(graph.nodes[j].label for j in parent_path)
        origin = refs_by_position[bisect_right(offsets, node.start) - 1]
        addresses[path].append(origin)
        for target in sorted(graph.links[n]):
            dst = graph.nodes[target]
            key = refs_by_position[bisect_right(offsets, dst.start) - 1]
            # The dependency planner already disambiguates relative and external
            # references. Use its exact source location rather than guessing
            # from the model's paraphrase or nearest subsection number.
            owner_links[origin][f"linked:{key}"] = key
            # A target can itself be defined elsewhere (including a clause
            # whose introduction points BACK to the target). Include its text.
            for related in (target, *sorted(graph.incoming[target])):
                item = graph.nodes[related]
                first = bisect_right(offsets, item.start) - 1
                end = bisect_right(offsets, item.end - 1)
                if item.end - item.start <= 6000:
                    target_context[key].update(
                        dict.fromkeys(refs_by_position[first:end])
                    )

    def pointers(row):
        found = dict(owner_links.get(row.get("owner"), {}))
        for m in REFERENCE.finditer(row["text"]):
            if m["plural"]:
                continue  # A trailing external-law qualifier can govern the whole list.
            addr = m["label"] + m["suffix"]
            tail = row["text"][m.end() :]
            if (
                m["kind"].lower() == "section"
                and not re.match(r"\s+of\s+(?!this\s+(?:bill|act))", tail, re.I)
                and len(addresses[addr]) == 1
            ):
                found[addr] = addresses[addr][0]
        return found

    def scope(row):
        base = row["evidence"]
        chunks = dict.fromkeys(r.partition(":")[0] for r in base)
        # Preserve the passages the planner selected for this clause, including
        # cross-chunk dependencies. Never look in another bill/version.
        context = dict.fromkeys(base)
        for s in chunks:
            for ref in (dependencies or {}).get(s, ()):
                context.setdefault(ref, None)
        for ref in base:
            context_text = evidence[ref] + " " + row["text"]
            for m in REFERENCE.finditer(context_text):
                if m["kind"].lower() == "section" and not re.match(
                    r"\s+of\s+(?!this\s+(?:bill|act))", context_text[m.end() :], re.I
                ):
                    context.update(
                        dict.fromkeys(sections.get(m["label"].casefold(), ()))
                    )
        for s in chunks:
            context.update(dict.fromkeys(by_source[s]))
        context.update(dict.fromkeys(pointers(row).values()))
        return context

    scopes = {k: scope(c) for k, c in claims.items()}
    positions = {ref: n for n, ref in enumerate(refs_by_position)}
    small_sections = {
        r: group
        for group in sections.values()
        if sum(len(evidence[s].encode()) for s in group) <= 12000
        for r in group
    }

    def linked_context(row):
        # For a resolved address, read the target and its neighboring clauses
        # (often examples or exclusions). Keep the full scope for a correction
        # or an unresolved address, rather than guessing what a pointer means.
        if not row["lookup"]:
            return None
        refs = dict.fromkeys(row["evidence"])
        for target in row["lookup"].values():
            refs.update(dict.fromkeys(small_sections.get(target, ())))
            refs.update(target_context[target])
            n = positions[target]
            for r in refs_by_position[max(0, n - 1) : n + 3]:
                if r.partition(":")[0] == target.partition(":")[0]:
                    refs[r] = None
        return refs

    verified = {}

    def reuse_linked(key, base):
        """Compare complete alternatives, never append a related fact unreviewed."""
        original = claims[key]
        lookup = pointers(original)
        targets = set(lookup.values())
        choices = {}
        extra_refs = {}
        for definition in verified_definitions:
            refs = set(definition["evidence"])
            if not targets.intersection(refs) or not refs <= evidence.keys():
                continue
            for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z])", definition["text"]):
                text = base["text"] + " " + sentence
                if len(text) > 650 or sentence in base["text"] or inline_address(text):
                    continue
                i = f"c{len(choices) + 1}"
                choices[i] = dict(
                    title=base["title"],
                    text=text,
                    original_rule=original["text"],
                    original_evidence=original["evidence"],
                    lookup=lookup,
                    evidence=list(
                        dict.fromkeys(
                            [
                                *base["evidence"],
                                *definition["evidence"],
                                *original["evidence"],
                                *lookup.values(),
                            ]
                        )
                    ),
                )
                extra_refs[i] = refs - set(base["evidence"])
                if len(choices) == 6:
                    break
            if len(choices) == 6:
                break
        if not choices:
            return
        packet = {
            "linked_alternatives": True,
            "editor_question": (previous or {})
            .get(key, {})
            .get("reason", "Explain the concrete test behind the reference."),
            "candidates": choices,
            "evidence": {
                r: evidence[r] for c in choices.values() for r in c["evidence"]
            },
        }
        result = send("reference_audit", packet) or {}
        accepted = []
        for i, c in choices.items():
            votes = [v for v in result.get("verdicts", []) if v["id"] == i]
            if len(votes) != 1 or i in result.get("omitted", []):
                continue
            v = votes[0]
            refs = set(v["evidence"])
            display_refs = _reader_evidence(v, c["evidence"])
            # Preserve a previously verified source chain. The auditor must
            # still independently cite this clause and the new information.
            # An unsuccessful draft is not previously verified evidence.
            inherited = (
                set(base["evidence"]) & targets
                if base is (current_edits or {}).get(key)
                else set()
            )
            if (
                v["status"] == "supported"
                and v.get("reader_status") == "clear"
                and display_refs is not None
                and (v.get("reader_answer") or "").strip()
                and refs <= set(c["evidence"])
                and refs.intersection(original["evidence"])
                and {r for address, r in lookup.items() if "(" in address}
                <= refs | inherited
                and (not extra_refs[i] or refs.intersection(extra_refs[i]))
            ):
                accepted.append(
                    dict(
                        title=c["title"],
                        text=c["text"],
                        evidence=list(
                            dict.fromkeys([*display_refs, *sorted(inherited)])
                        ),
                    )
                )
        if accepted:
            verified[key] = min(accepted, key=lambda c: len(c["text"]))

    def review_shorter(key, base):
        """A rejected sentence need not invalidate the rest; audit the remaining text in full."""
        parts = re.split(r"(?<=[.!?])\s+(?=[A-Z])", base["text"])
        if len(parts) < 2 or len(parts) > 4 or not (previous or {}).get(key):
            return
        rule = claims[key]
        lookup = pointers(rule)
        refs = list(
            dict.fromkeys([*base["evidence"], *rule["evidence"], *lookup.values()])
        )
        # Audit just the most informative remainder. Sending a second variant
        # consisting solely of the disputed sentence confuses attribution.
        n = min(range(len(parts)), key=lambda i: len(parts[i]))
        candidates = {
            "c1": dict(
                title=base["title"],
                text=" ".join(parts[:n] + parts[n + 1 :]),
                original_rule=rule["text"],
                original_evidence=rule["evidence"],
                lookup=lookup,
                evidence=refs,
            )
        }
        packet = dict(
            shorter_alternatives=True,
            candidates=candidates,
            evidence={r: evidence[r] for r in refs},
            review_questions={i: previous[key]["reason"] for i in candidates},
        )
        headings = {r: names for r in refs if (names := heading_context(evidence[r]))}
        if headings:
            packet["official_usc_headings"] = headings
        audit = send("reference_audit", packet) or {}
        for i, row in candidates.items():
            votes = [v for v in audit.get("verdicts", []) if v["id"] == i]
            if len(votes) != 1 or i in audit.get("omitted", []):
                continue
            v = votes[0]
            cited = set(v["evidence"])
            display_refs = _reader_evidence(v, refs)
            if (
                v["status"] == "supported"
                and v.get("reader_status") == "clear"
                and display_refs is not None
                and (v.get("reader_answer") or "").strip()
                and cited <= set(refs)
                and cited.intersection(rule["evidence"])
                and {r for a, r in lookup.items() if "(" in a} <= cited
            ):
                verified[key] = dict(
                    title=row["title"],
                    text=row["text"],
                    evidence=display_refs,
                )
                break

    def review(keys, feedback=None):
        ids = {f"c{n}": k for n, k in enumerate(keys, 1)}
        rows = {
            i: {
                **{f: claims[k][f] for f in ("title", "text", "evidence")},
                "lookup": pointers(claims[k]),
            }
            for i, k in ids.items()
        }
        provided = {
            i: (None if feedback else linked_context(row)) or scopes[ids[i]]
            for i, row in rows.items()
        }
        for i, k in ids.items():
            if k in (rewrite_sources or {}) and feedback is None:
                provided[i] = dict.fromkeys(
                    [
                        *claims[k]["evidence"],
                        *rewrite_sources[k],
                        *rows[i]["lookup"].values(),
                    ]
                )
        context = {r: evidence[r] for refs in provided.values() for r in refs}
        for i, r in rows.items():
            r["allowed_evidence"] = list(provided[i])
            linked = set(r["lookup"].values())
            r["verified_context"] = [
                item["text"]
                for item in verified_definitions
                if linked.intersection(item["evidence"])
                and set(item["evidence"]) <= provided[i].keys()
                and item["text"] != r["text"]
            ][:3]
        packet = {"candidates": rows, "evidence": context}
        if any(k in (rewrite_sources or {}) for k in keys):
            packet["rewrite_scope"] = (
                "Explain only the rule in each original statement. Linked definitions are supporting context, not additional rules to summarize."
            )

        def include_headings(p):
            titles = {
                ref: names
                for ref, t in p["evidence"].items()
                if (names := heading_context(t))
            }
            if titles:
                p["official_usc_headings"] = titles

        include_headings(packet)
        corrections = feedback or previous or {}
        if any(k in corrections for k in keys):
            packet["corrections"] = {
                i: corrections[k] for i, k in ids.items() if k in corrections
            }
        draft = send("reference_copy", packet)
        if draft is None:
            if len(keys) > 1 and feedback is None:
                mid = len(keys) // 2
                review(keys[:mid])
                review(keys[mid:])
            return
        candidates = {}
        reasons = {
            k: "Explain the actual rule and who it covers, without section numbers. Cite the source of the rule and any definitions you use."
            for k in keys
        }
        edits = draft["edits"]
        for i in ids:
            matches = [x for x in edits if x["id"] == i]
            if len(matches) != 1:
                continue
            e = matches[0]
            refs = e["evidence"]
            if (
                not refs
                or not set(refs) <= provided[i].keys()
                or not set(refs).intersection(rows[i]["evidence"])
                or not e["title"].strip()
                or not e["text"].strip()
                or len(e["text"]) > 650
                or inline_address(e["title"])
                or inline_address(e["text"])
                or re.search(
                    r"\b(?:listed|described|defined|mentioned|noted|set out|specified) (?:above|below)\b",
                    e["text"],
                    re.I,
                )
            ):
                continue
            candidates[i] = {
                "title": e["title"],
                "text": e["text"],
                "evidence": list(dict.fromkeys(refs)),
                "original_rule": rows[i]["text"],
                "original_evidence": rows[i]["evidence"],
                "lookup": rows[i]["lookup"],
            }
        if candidates:
            packet = {
                "candidates": candidates,
                "evidence": {r: evidence[r] for i in candidates for r in provided[i]},
            }
            if corrections:
                packet["review_questions"] = {
                    i: corrections[ids[i]]["reason"]
                    for i in candidates
                    if ids[i] in corrections
                }
            include_headings(packet)
            audit = send("reference_audit", packet)
            if audit is None:
                return  # No verdict: do not pay to rewrite an unaudited draft.
            for i, c in candidates.items():
                votes = [v for v in audit.get("verdicts", []) if v["id"] == i]
                if len(votes) != 1:
                    continue
                v = votes[0]
                refs = v["evidence"]
                display_refs = _reader_evidence(v, provided[i])
                if (
                    v["status"] == "supported"
                    and v.get("reader_status") == "clear"
                    and display_refs is not None
                    and (v.get("reader_answer") or "").strip()
                    and i not in audit.get("omitted", [])
                    and refs
                    and set(refs) <= provided[i].keys()
                    and set(refs).intersection(c["original_evidence"])
                    and {r for address, r in c["lookup"].items() if "(" in address}
                    <= set(refs)
                ):
                    verified[ids[i]] = {
                        "title": c["title"],
                        "text": c["text"],
                        "evidence": display_refs,
                    }
                elif v.get("presentation") in {
                    "term_inventory_in_prose",
                    "unclear_lead",
                }:
                    reasons[ids[i]] = (
                        "Start with what this rule means for the reader. Keep the borrowed vocabulary list only in the cited source, and preserve the practical exception. "
                        + (v.get("field") or "")
                    )
                else:
                    missing = [
                        r
                        for address, r in c["lookup"].items()
                        if "(" in address and r not in refs
                    ]
                    reasons[ids[i]] = (
                        (
                            (v["field"] or "")
                            + " Read and cite the linked definitions: "
                            + ", ".join(missing)
                        )
                        if missing
                        else (
                            v["field"]
                            or (
                                "Explain this effect in your own words: "
                                + v["source_effect"]
                                if v.get("source_effect")
                                else reasons[ids[i]]
                            )
                        )
                    )
                if (
                    ids[i] not in verified
                    and v["status"] == "supported"
                    and v.get("reader_answer")
                ):
                    reasons[ids[i]] += (
                        " The reviewer described the practical effect this way: "
                        + v["reader_answer"]
                        + " Use this as a draft, not as evidence; check it against the cited rule."
                    )
        failed = [k for k in keys if k not in verified]
        if failed:
            if feedback is not None:
                for i, c in candidates.items():
                    if ids[i] in failed:
                        reuse_linked(ids[i], c)
                failed = [k for k in failed if k not in verified]
            notes = {
                k: {
                    "reason": reasons[k][:1500],
                    "rejected_text": next(
                        (e["text"] for e in edits if ids.get(e["id"]) == k), ""
                    )[:650],
                }
                for k in failed
            }
            if failures is not None:
                failures.update(notes)
            if feedback is None:
                review(failed, notes)

    group = []
    refs = set()
    size = 0
    for key, c in claims.items():
        if key in (current_edits or {}):
            reuse_linked(key, current_edits[key])
            if key not in verified:
                review_shorter(key, current_edits[key])
            if key in verified:
                continue
        extra = scopes[key].keys() - refs
        cost = len(c["text"].encode()) + sum(
            len(evidence[r].encode()) + len(r) + 8 for r in extra
        )
        if group and (
            size + cost > 64000 or sum(len(claims[k]["text"]) for k in group) > 9000
        ):
            review(group)
            group = []
            refs = set()
            size = 0
            cost = sum(
                len(evidence[r].encode()) + len(r) + 8 for r in scopes[key]
            ) + len(c["text"].encode())
        group.append(key)
        refs.update(scopes[key])
        size += cost
    if group:
        review(group)
    if failures is not None:
        for k in verified:
            failures.pop(k, None)
    return verified
