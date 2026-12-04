"""Build directed lists without deleting the old pairs. Verify independently."""

from django.db import migrations

OLD = "legislation_billsimilarity"
NEW = "legislation_billmatch"


def populate(c, old=OLD, new=NEW):
    # The global top 50 must be in the union of the top 50 from each endpoint.
    sides = []
    for src, dst in (("bill_a_id", "bill_b_id"), ("bill_b_id", "bill_a_id")):
        sides.append(f"""
            SELECT * FROM (
              SELECT {src} source_id, {dst} target_id, similarity_score, method, id,
                row_number() OVER (PARTITION BY {src} ORDER BY similarity_score DESC, id) pos
              FROM {old}
            ) s WHERE pos <= 50
        """)
    c.execute(f"""
        INSERT INTO {new} (source_id, target_id, similarity_score, method, legacy_id, rank)
        SELECT source_id, target_id, similarity_score, method, id, r FROM (
            SELECT s.*, row_number() OVER
              (PARTITION BY source_id ORDER BY similarity_score DESC, id) r
            FROM ({" UNION ALL ".join(sides)}) s
        ) ranked WHERE r <= 50
    """)


def verify(c, old=OLD, new=NEW, bills="legislation_bill"):
    # Check exact membership, payload, tie key, and every ordinal position.
    c.execute(f"""
        SELECT count(*) FROM (
            SELECT m.*, row_number() OVER
              (PARTITION BY source_id ORDER BY similarity_score DESC, legacy_id) expected_rank
            FROM {new} m
        ) m LEFT JOIN {old} o ON o.id=m.legacy_id
        WHERE o.id IS NULL OR m.rank<>m.expected_rank OR m.rank NOT BETWEEN 1 AND 50
           OR m.method<>o.method OR m.similarity_score<>o.similarity_score
           OR NOT ((o.bill_a_id=m.source_id AND o.bill_b_id=m.target_id)
                OR (o.bill_b_id=m.source_id AND o.bill_a_id=m.target_id))
    """)
    if c.fetchone()[0]:
        raise RuntimeError(
            "Ranked matches differ in identity, order, score, or method; keeping old pairs"
        )
    c.execute(f"SELECT count(*) FROM {new}")
    stored = c.fetchone()[0]
    # Independently count EVERY legacy endpoint that qualifies against the last
    # retained row. For a short/empty list every old pair qualifies. All stored
    # rows were proved members above, so equality proves no omitted match anywhere.
    expected = 0
    for endpoint in ("bill_a_id", "bill_b_id"):
        c.execute(f"""
            SELECT count(*) FROM {old} o LEFT JOIN {new} cutoff
              ON cutoff.source_id=o.{endpoint} AND cutoff.rank=50
            WHERE cutoff.legacy_id IS NULL OR o.similarity_score>cutoff.similarity_score
               OR (o.similarity_score=cutoff.similarity_score AND o.id<=cutoff.legacy_id)
        """)
        expected += c.fetchone()[0]
    if expected != stored:
        raise RuntimeError(
            f"Expected {expected} qualifying matches, found {stored}; keeping old pairs"
        )
    c.execute(f"SELECT count(*) FROM {bills}")
    return c.fetchone()[0], stored


def lock(c, vendor):
    if vendor == "postgresql":
        c.execute(f"LOCK TABLE {OLD}, {NEW} IN SHARE ROW EXCLUSIVE MODE")
        c.execute("SET LOCAL work_mem='96MB'")


def forward(apps, editor):
    with editor.connection.cursor() as c:
        lock(c, editor.connection.vendor)
        populate(c)
        if editor.connection.vendor == "postgresql":
            c.execute(f"ANALYZE {NEW}")
        checked, stored = verify(c)
        # A legacy half-finished scan has no bounded accumulator. Restart only those.
        apps.get_model("legislation", "BillSimilarityState").objects.using(
            editor.connection.alias
        ).filter(completed_fingerprint="").update(cursor=0)
        print(f"Verified {checked} bills, {stored} ordered matches; zero differences.")


def unstage(apps, editor):
    with editor.connection.cursor() as c:
        lock(c, editor.connection.vendor)
        verify(c)
        c.execute(f"DELETE FROM {NEW}")


class Migration(migrations.Migration):
    dependencies = [("legislation", "0042_ranked_bill_matches")]
    operations = [migrations.RunPython(forward, unstage)]
