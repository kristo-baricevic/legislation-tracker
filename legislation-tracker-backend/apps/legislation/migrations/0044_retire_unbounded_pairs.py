from importlib import import_module

from django.db import migrations
from django.db.migrations.exceptions import IrreversibleError


def retire(apps, editor):
    gate = import_module("apps.legislation.migrations.0043_backfill_bill_matches")
    with editor.connection.cursor() as c:
        gate.lock(c, editor.connection.vendor)
        checked, stored = gate.verify(c)
        # No CASCADE. A dependency we did not anticipate must block the drop.
        c.execute("DROP TABLE legislation_billsimilarity")
        print(
            f"Retired old pairs after checking {checked} bills / {stored} results; zero differences."
        )


def restore_empty_schema(apps, editor):
    # Schema-only rollback for an empty install. Never claim to restore the
    # discarded long tail from the production shortlist.
    with editor.connection.cursor() as c:
        if editor.connection.vendor == "postgresql":
            c.execute("LOCK TABLE legislation_billmatch IN SHARE ROW EXCLUSIVE MODE")
        c.execute("SELECT 1 FROM legislation_billmatch LIMIT 1")
        if c.fetchone():
            raise IrreversibleError(
                "Cannot restore a populated similarity database from a shortlist."
            )
    editor.create_model(apps.get_model("legislation", "BillSimilarity"))


class Migration(migrations.Migration):
    dependencies = [("legislation", "0043_backfill_bill_matches")]
    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunPython(retire, restore_empty_schema)],
            state_operations=[migrations.DeleteModel(name="BillSimilarity")],
        )
    ]
