import hashlib
import json

from django.db import connection, transaction
from django.db.models import F, TextField, Value
from django.db.models.functions import Coalesce, NullIf

from .models import (
    BillDocument,
    BillProvisionMatches,
    CRSBillLink,
    ProvisionIndexRevision,
)
from .provision_scoring import VERSION, build_scores


def active(session):
    return BillDocument.objects.filter(
        is_active_version=True, bill__session=session, bill__jurisdiction="federal"
    )


def snapshot(session):
    rows = list(
        active(session)
        .order_by("bill_id", "pk")
        .values_list("bill_id", "pk", "reader_text_hash", "bill__bill_number")
    )
    meta = {b: (d, h) for b, d, h, _ in rows}
    if len(rows) != len(meta):
        raise ValueError("Multiple active documents for one bill")
    ids = {name: b for b, _, _, name in rows}
    links = {
        (min(ids[a], ids[b]), max(ids[a], ids[b]))
        for a, b in CRSBillLink.objects.filter(session=session).values_list(
            "reporter", "counterpart"
        )
        if a in ids and b in ids
    }
    stamp = hashlib.sha256(
        json.dumps([VERSION, rows, sorted(links)]).encode()
    ).hexdigest()
    return meta, links, stamp


@transaction.atomic
def refresh(session):
    if connection.vendor == "postgresql":
        with connection.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_xact_lock(%s,%s)", [15279871, session])
            if not cur.fetchone()[0]:
                return {"busy": True}
    meta, links, stamp = snapshot(session)
    revision, _ = ProvisionIndexRevision.objects.select_for_update().get_or_create(
        session=session
    )
    if revision.fingerprint == stamp:
        return {"unchanged": True}
    qs = (
        active(session)
        .order_by("bill_id", "pk")
        .values_list(
            "bill_id",
            Coalesce(
                NullIf("extracted_text", Value("")),
                "raw_text",
                Value(""),
                output_field=TextField(),
            ),
        )
    )
    scores = build_scores(qs.iterator(chunk_size=24), links)
    if snapshot(session)[2] != stamp:
        raise RuntimeError("Bill text or CRS links changed while indexing; retry")
    rows = [
        BillProvisionMatches(
            document_id=d,
            source_hash=h,
            matches=[
                [target, *meta[target], score, ofs, tofs]
                for target, score, ofs, tofs in scores.get(b, [])
            ],
        )
        for b, (d, h) in meta.items()
    ]
    BillProvisionMatches.objects.bulk_create(
        rows,
        batch_size=200,
        update_conflicts=True,
        unique_fields=["document"],
        update_fields=["matches", "source_hash"],
    )
    revision.fingerprint = stamp
    revision.save(update_fields=["fingerprint"])
    return {
        "documents": len(rows),
        "directed_candidates": sum(len(r.matches) for r in rows),
    }


def rule_candidates(bill):
    rows = (
        BillProvisionMatches.objects.filter(
            document__bill=bill,
            document__is_active_version=True,
            source_hash=F("document__reader_text_hash"),
        )
        .values_list("matches", flat=True)
        .first()
        or []
    )
    current = {
        d: (b, h)
        for d, b, h in active(bill.session)
        .filter(pk__in=[r[1] for r in rows])
        .values_list("pk", "bill_id", "reader_text_hash")
    }
    return [(b, s) for b, d, h, s, *_ in rows if current.get(d) == (b, h)]
