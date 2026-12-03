"""Bounded similarity work. Features, pairs and checkpoints commit together."""

import hashlib
import json
from collections import defaultdict

from django.db import transaction
from django.utils import timezone

from apps.ingestion.models import IngestionWorkItem

from .match_policy import MATCH_LIMIT, feature_score
from .models import Bill, BillContract, BillMatch, BillSimilarityState


def fingerprint(bill):
    from .tasks import SIMILARITY_METHOD

    # Contracts are content-addressed. Do not read/flatten their JSON just to
    # check freshness. Topic order and unrelated bill metadata are irrelevant.
    inputs = [
        SIMILARITY_METHOD,
        bill.title,
        bill.summary,
        bill.latest_contract_id,
        sorted(item.topic.slug for item in bill.bill_topics.all()),
    ]
    return hashlib.sha256(json.dumps(inputs, ensure_ascii=True).encode()).hexdigest()


def _order(entry):
    target, score, method, legacy = entry
    return (-score, legacy is None, legacy or 0, target, method)


def _put(entries, target, score, method, legacy, floor):
    previous = next((e for e in entries if e[0] == target and e[2] == method), None)
    item = [target, score, method, legacy]
    refill = bool(
        previous
        and len(entries) == MATCH_LIMIT
        and (score < floor or _order(item) > _order(entries[-1]))
    )
    result = [e for e in entries if e is not previous]
    if score >= floor:
        result.append(item)
    return sorted(result, key=_order)[:MATCH_LIMIT], refill


def enqueue_refills(ids):
    from .tasks import enqueue_similarity

    for bill in Bill.objects.filter(pk__in=ids).order_by("pk"):
        enqueue_similarity(bill, source_updated_at=timezone.now())


def run_chunk(bill_id, *, chunk_size=100, work_item=None):
    from .tasks import (
        SIMILARITY_METHOD,
        SIMILARITY_MIN_SCORE,
        _bill_similarity_features,
    )

    chunk_size = max(1, min(int(chunk_size), 100))
    with transaction.atomic():
        current = None
        if work_item is not None:
            current = IngestionWorkItem.objects.select_for_update().get(pk=work_item.pk)
            if (
                current.status != "processing"
                or current.dispatch_token != work_item.dispatch_token
                or not current.lease_expires_at
                or current.lease_expires_at <= timezone.now()
            ):
                return {"bill_id": bill_id, "skipped": True, "reason": "superseded"}

        # Read a tentative cursor, then lock all involved bills in ID order.
        # If another delivery advanced/reset it, retry on the next delivery.
        tentative = BillSimilarityState.objects.filter(bill_id=bill_id).first()
        cursor = tentative.cursor if tentative else 0
        source = (
            Bill.objects.prefetch_related("bill_topics__topic")
            .filter(pk=bill_id)
            .first()
        )
        if source is None:
            return {"bill_id": bill_id, "skipped": True, "reason": "not_found"}
        source_fingerprint = fingerprint(source)
        if tentative and tentative.fingerprint != source_fingerprint:
            cursor = 0
        candidate_ids = list(
            Bill.objects.exclude(pk=bill_id)
            .filter(pk__gt=cursor)
            .order_by("pk")
            .values_list("pk", flat=True)[: chunk_size + 1]
        )
        has_more = len(candidate_ids) > chunk_size
        candidate_ids = candidate_ids[:chunk_size]
        rows = list(
            Bill.objects.select_for_update()
            .filter(pk__in=[bill_id, *candidate_ids])
            .order_by("pk")
            .prefetch_related("bill_topics__topic")
        )
        states = BillSimilarityState.objects.in_bulk([row.pk for row in rows])
        source = next((row for row in rows if row.pk == bill_id), None)
        if source is None:
            return {"bill_id": bill_id, "skipped": True, "reason": "not_found"}
        state = states.get(bill_id)
        # Source changed or another job advanced while locks were acquired.
        locked_fingerprint = fingerprint(source)
        if locked_fingerprint != source_fingerprint or (
            state and state.fingerprint == locked_fingerprint and state.cursor != cursor
        ):
            if current:
                _continue(current)
            return {"bill_id": bill_id, "has_more": True, "computed": 0, "removed": 0}
        if state and state.completed_fingerprint == locked_fingerprint:
            return {"bill_id": bill_id, "skipped": True, "reason": "unchanged"}

        revisions = {row.pk: fingerprint(row) for row in rows}
        dirty = [
            row
            for row in rows
            if row.pk not in states or states[row.pk].fingerprint != revisions[row.pk]
        ]
        contracts = BillContract.objects.only("id", "contract_json").in_bulk(
            {row.latest_contract_id for row in dirty if row.latest_contract_id}
        )
        new, changed = [], []
        for row in rows:
            revision = revisions[row.pk]
            cached = states.get(row.pk)
            if cached and cached.fingerprint == revision:
                continue
            if row.latest_contract_id:
                row.latest_contract = contracts[row.latest_contract_id]
            features = {
                key: sorted(value)
                for key, value in _bill_similarity_features(row).items()
            }
            if cached is None:
                cached = BillSimilarityState(bill_id=row.pk)
                states[row.pk] = cached
                new.append(cached)
            else:
                changed.append(cached)
            cached.fingerprint = revision
            cached.features = features
            cached.cursor = 0
            cached.completed_fingerprint = ""
            cached.pending_matches = []
        BillSimilarityState.objects.bulk_create(new, batch_size=100)
        BillSimilarityState.objects.bulk_update(
            changed,
            [
                "fingerprint",
                "features",
                "cursor",
                "completed_fingerprint",
                "pending_matches",
            ],
            batch_size=100,
        )
        state = states[bill_id]
        left = {key: set(value) for key, value in state.features.items()}
        stored = defaultdict(list)
        row_ids = defaultdict(list)
        for owner, rank, pk, target, score, method, legacy in (
            BillMatch.objects.filter(source_id__in=states)
            .order_by("source_id", "rank")
            .values_list(
                "source_id",
                "rank",
                "pk",
                "target_id",
                "similarity_score",
                "method",
                "legacy_id",
            )
        ):
            stored[owner].append([target, score, method, legacy])
            row_ids[owner].append((pk, rank))
        replacements, pending_states, refills = {}, [], []
        current_keys = {(e[0], e[2]): e[3] for e in stored[bill_id]}
        pending = (
            [e for e in state.pending_matches if e[1] >= SIMILARITY_MIN_SCORE]
            if cursor
            else []
        )
        computed = 0
        for candidate_id in candidate_ids:
            if candidate_id not in states:  # A concurrent deletion is harmless.
                continue
            right = {
                key: set(value) for key, value in states[candidate_id].features.items()
            }
            score = feature_score(left, right)
            other = states[candidate_id]
            existing = stored[candidate_id]
            reverse = next(
                (e for e in existing if e[0] == bill_id and e[2] == SIMILARITY_METHOD),
                None,
            )
            legacy = current_keys.get((candidate_id, SIMILARITY_METHOD))
            if legacy is None and reverse:
                legacy = reverse[3]
            pending, _ = _put(
                pending,
                candidate_id,
                score,
                SIMILARITY_METHOD,
                legacy,
                SIMILARITY_MIN_SCORE,
            )
            updated, refill = _put(
                existing,
                bill_id,
                score,
                SIMILARITY_METHOD,
                legacy,
                SIMILARITY_MIN_SCORE,
            )
            replacements[candidate_id] = updated
            computed += int(score >= SIMILARITY_MIN_SCORE)
            if not other.completed_fingerprint and other.cursor >= bill_id:
                revised, restart = _put(
                    other.pending_matches,
                    bill_id,
                    score,
                    SIMILARITY_METHOD,
                    legacy,
                    SIMILARITY_MIN_SCORE,
                )
                if restart:
                    other.cursor, revised = 0, []
                if restart or revised != other.pending_matches:
                    other.pending_matches = revised
                    pending_states.append(other)
            elif refill and other.completed_fingerprint:
                other.completed_fingerprint, other.cursor, other.pending_matches = (
                    "",
                    0,
                    [],
                )
                pending_states.append(other)
                refills.append(candidate_id)
        if pending_states:
            BillSimilarityState.objects.bulk_update(
                pending_states, ["pending_matches", "cursor", "completed_fingerprint"]
            )
        if refills:
            transaction.on_commit(lambda: enqueue_refills(refills))
        state.cursor = candidate_ids[-1] if candidate_ids else cursor
        state.pending_matches = pending
        if not has_more:
            # Targets in a checkpoint can disappear between chunks.
            if Bill.objects.filter(pk__in={e[0] for e in pending}).count() != len(
                {e[0] for e in pending}
            ):
                has_more, state.cursor, state.pending_matches = True, 0, []
            else:
                replacements[bill_id] = pending
                state.completed_fingerprint = state.fingerprint
                state.pending_matches = []
        deletes, inserts = [], []
        for owner, entries in replacements.items():
            by_rank = {
                rank: (pk, entry)
                for (pk, rank), entry in zip(row_ids[owner], stored[owner], strict=True)
            }
            for rank, (pk, entry) in by_rank.items():
                if rank > len(entries) or entries[rank - 1] != entry:
                    deletes.append(pk)
            for rank, entry in enumerate(entries, 1):
                if rank in by_rank and by_rank[rank][1] == entry:
                    continue
                target, score, method, legacy = entry
                inserts.append(
                    BillMatch(
                        source_id=owner,
                        target_id=target,
                        rank=rank,
                        method=method,
                        similarity_score=score,
                        legacy_id=legacy,
                    )
                )
        if deletes:
            BillMatch.objects.filter(pk__in=deletes).delete()
        BillMatch.objects.bulk_create(inserts, batch_size=500)
        state.save(update_fields=["cursor", "completed_fingerprint", "pending_matches"])
        if has_more and current:
            _continue(current)
        return {
            "bill_id": bill_id,
            "computed": computed,
            "removed": len(deletes),
            "has_more": has_more,
        }


def _continue(work):
    # The durable dispatcher resets attempts and requeues changed payloads.
    work.payload_json = {
        **work.payload_json,
        "step": work.payload_json.get("step", 0) + 1,
    }
    work.save(update_fields=["payload_json"])


def invalidate_deleted_target(sender, instance, using, **kwargs):
    owners = list(
        BillMatch.objects.using(using)
        .filter(target=instance)
        .values_list("source_id", flat=True)
        .distinct()
    )
    if owners:
        BillSimilarityState.objects.using(using).filter(pk__in=owners).update(
            completed_fingerprint="", cursor=0, pending_matches=[]
        )
        transaction.on_commit(lambda: enqueue_refills(owners), using=using)
