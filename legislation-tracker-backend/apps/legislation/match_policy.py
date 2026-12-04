"""Selection policy shared by the endpoint and the offline catalog benchmark."""

ORDINARY_FLOOR = 0.75
CRS_FLOOR = 0.70
MATCH_LIMIT = 50


def feature_score(left, right):
    def overlap(key):
        a, b = set(left[key]), set(right[key])
        return len(a & b) / len(a | b) if a or b else 0.0

    return round(0.6 * overlap("topics") + 0.4 * overlap("tokens"), 6)


def shortlist(ordinary, official, limit=MATCH_LIMIT, *, provisions=()):
    """Official evidence wins a slot, not an invented numeric score.

    Ordinary rows arrive in the persisted stable rank order. Official rows
    are (target id, actual overlap, kind); each target is returned once.
    """
    rules = dict(provisions)
    ranked = {}
    checked = set()
    for target, score, kind, boosted in sorted(
        ((t, max(s, rules.get(t, 0)), k, rules.get(t, 0) > s) for t, s, k in official),
        key=lambda r: (r[2] != "identical", -r[1], r[0]),
    ):
        checked.add(target)
        if score >= CRS_FLOOR:
            ranked.setdefault(
                target,
                (target, score, "crs-" + kind + ("-provision" if boosted else "")),
            )
    # Stable sort preserves the existing order for tied ordinary scores.
    for target, score, method in sorted(
        [*ordinary, *((t, s, "shared-provision") for t, s in rules.items())],
        key=lambda r: -r[1],
    ):
        if target not in checked and score >= ORDINARY_FLOOR:
            ranked.setdefault(target, (target, score, method))
    return list(ranked.values())[: max(0, min(limit, MATCH_LIMIT))]
