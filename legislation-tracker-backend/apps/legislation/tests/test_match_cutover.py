from importlib import import_module

import pytest
from django.db import connection


@pytest.mark.django_db(transaction=True)
def test_populated_shortlist_cannot_be_rolled_back_to_a_fake_empty_pair_table():
    from django.db.migrations.exceptions import IrreversibleError
    from django.db.migrations.executor import MigrationExecutor

    from apps.legislation.models import Bill, BillMatch

    a, b = [
        Bill.objects.create(session=119, jurisdiction="federal", bill_number=f"HR {i}")
        for i in range(2)
    ]
    BillMatch.objects.create(
        source=a, target=b, rank=1, method="m", similarity_score=0.3
    )
    executor = MigrationExecutor(connection)
    current = executor.loader.graph.leaf_nodes()
    try:
        with pytest.raises(IrreversibleError, match="populated"):
            executor.migrate([("legislation", "0043_backfill_bill_matches")])
    finally:
        # Later migrations commit their reversals before the cutover guard runs.
        MigrationExecutor(connection).migrate(current)
    assert BillMatch.objects.filter(source=a, target=b).exists()


@pytest.mark.django_db(transaction=True)
def test_verifier_rejects_swapped_equal_scores():
    # Exercise the historical schema in temporary tables, never reverse a cutover.
    gate = import_module("apps.legislation.migrations.0043_backfill_bill_matches")
    with connection.cursor() as c:
        for name, cols in [
            (
                "old_pairs",
                "id integer, bill_a_id integer, bill_b_id integer, similarity_score real, method text",
            ),
            ("bills", "id integer"),
            (
                "shortlist",
                "source_id integer, target_id integer, similarity_score real, method text, legacy_id integer, rank integer",
            ),
        ]:
            c.execute(f"CREATE TEMP TABLE {name} ({cols})")
        try:
            c.execute("INSERT INTO bills VALUES (1),(2),(3),(4)")
            c.execute("INSERT INTO old_pairs VALUES (4,1,3,.7,'m'),(5,1,2,.7,'m')")
            gate.populate(c, "old_pairs", "shortlist")
            assert gate.verify(c, "old_pairs", "shortlist", "bills") == (4, 4)
            c.execute("UPDATE shortlist SET rank=3-rank WHERE source_id=1")
            with pytest.raises(RuntimeError):
                gate.verify(c, "old_pairs", "shortlist", "bills")
            c.execute("UPDATE shortlist SET rank=3-rank WHERE source_id=1")
            c.execute("DELETE FROM shortlist WHERE source_id=1 AND rank=2")
            with pytest.raises(RuntimeError):
                gate.verify(c, "old_pairs", "shortlist", "bills")
        finally:
            for name in ("shortlist", "bills", "old_pairs"):
                c.execute(f"DROP TABLE {name}")
