"""SQLite table rebuilds in legislation 0041 discarded the reader triggers."""

from importlib import import_module

from django.db import migrations


def restore(apps, editor):
    if editor.connection.vendor != "sqlite":
        return
    original = import_module("apps.accounts.migrations.0012_dashboardrevision")
    original.uninstall(apps, editor)
    original.install(apps, editor)
    # Invalidate cards cached while a trigger was missing.
    for kind in original.TABLES:
        editor.execute(
            "INSERT INTO accounts_dashboardrevision (kind, sequence) VALUES (%s, 1) "
            "ON CONFLICT(kind) DO UPDATE SET sequence = sequence + 1",
            [kind],
        )


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0012_dashboardrevision"),
        ("legislation", "0041_widen_enhancement_estimate"),
    ]
    operations = [migrations.RunPython(restore, migrations.RunPython.noop)]
