"""CRS evidence is independent of the bounded ordinary shortlist."""

from django.db import transaction
from django.db.models import Q

from .match_policy import MATCH_LIMIT, ORDINARY_FLOOR, feature_score, shortlist
from .models import (
    Bill,
    BillContract,
    BillMatch,
    BillSimilarityState,
    CRSBillLink,
    CRSBillReporter,
)


def parse_evidence(session, reporter, records):
    result = {}
    for item in records:
        if int(item["congress"]) != session or item["type"].upper() not in {"HR", "S"}:
            continue
        target = f"{item['type'].upper()} {int(item['number'])}"
        if target == reporter:
            continue
        details = item["relationshipDetails"]
        if not isinstance(details, list):
            raise ValueError("Invalid relationship details")
        for d in details:
            kind = {"identical bill": "identical", "related bill": "related"}.get(
                d["type"].strip().casefold()
            )
            if kind and d["identifiedBy"].strip().upper() == "CRS":
                if result.get(target) != "identical":
                    result[target] = kind
    return result


@transaction.atomic
def replace_evidence(session, reporter, evidence):
    """Replace only this reporter's claims; another reporter can still corroborate."""
    snapshot, _ = CRSBillReporter.objects.select_for_update().get_or_create(
        session=session, reporter=reporter, defaults={"recorded": True}
    )
    if not snapshot.recorded:
        snapshot.recorded = True
        snapshot.save(update_fields=["recorded"])
    old = {
        r.counterpart: r
        for r in CRSBillLink.objects.filter(session=session, reporter=reporter)
    }
    changed = [r.pk for k, r in old.items() if evidence.get(k) != r.kind]
    if changed:
        CRSBillLink.objects.filter(pk__in=changed).delete()
    new = [
        CRSBillLink(session=session, reporter=reporter, counterpart=k, kind=v)
        for k, v in evidence.items()
        if k not in old or old[k].kind != v
    ]
    CRSBillLink.objects.bulk_create(new)
    return bool(new or changed)


def ranked_candidates(bill, limit):
    from .similarity import fingerprint
    from .tasks import _bill_similarity_features

    ordinary = (
        BillMatch.objects.filter(source=bill, similarity_score__gte=ORDINARY_FLOOR)
        .order_by("rank")
        .values_list("target_id", "similarity_score", "method")[:MATCH_LIMIT]
    )
    evidence = {}
    if bill.jurisdiction == "federal":
        for a, b, kind in (
            CRSBillLink.objects.filter(session=bill.session)
            .filter(Q(reporter=bill.bill_number) | Q(counterpart=bill.bill_number))
            .values_list("reporter", "counterpart", "kind")
        ):
            other = b if a == bill.bill_number else a
            if evidence.get(other) != "identical":
                evidence[other] = kind
    official = []
    if evidence:
        bills = list(
            Bill.objects.filter(
                session=bill.session,
                jurisdiction="federal",
                bill_number__in=[bill.bill_number, *evidence],
            ).prefetch_related("bill_topics__topic")
        )
        states = {
            s.bill_id: s
            for s in BillSimilarityState.objects.filter(
                bill_id__in=[b.pk for b in bills]
            ).only("bill_id", "features", "fingerprint")
        }
        features, dirty = {}, []
        for b in bills:
            state = states.get(b.pk)
            if state and state.fingerprint == fingerprint(b):
                features[b.pk] = state.features
            else:
                dirty.append(b)
        contracts = BillContract.objects.only("contract_json").in_bulk(
            {b.latest_contract_id for b in dirty if b.latest_contract_id}
        )
        for b in dirty:
            if b.latest_contract_id:
                b.latest_contract = contracts[b.latest_contract_id]
            features[b.pk] = _bill_similarity_features(b)
        for b in bills:
            if b.pk != bill.pk:
                official.append(
                    (
                        b.pk,
                        feature_score(features[bill.pk], features[b.pk]),
                        evidence[b.bill_number],
                    )
                )
    from .provision_index import rule_candidates

    return shortlist(ordinary, official, limit, provisions=rule_candidates(bill))
