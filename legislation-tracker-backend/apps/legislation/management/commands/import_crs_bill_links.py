"""Bootstrap official candidate evidence from GovInfo BILLSTATUS archives."""

import re
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.legislation.crs_matches import parse_evidence
from apps.legislation.models import CRSBillLink, CRSBillReporter


class Command(BaseCommand):
    help = "Import CRS evidence before first startup; ongoing updates use relationship sync."

    def add_arguments(self, parser):
        parser.add_argument("archives", nargs="+")
        parser.add_argument("--congress", type=int, required=True)

    def handle(self, archives, congress, **kwargs):
        expected = {}
        reporters = set()
        for path in archives:
            with ZipFile(path) as z:
                start = len(reporters)
                for filename in z.namelist():
                    if not filename.endswith(".xml"):
                        continue
                    match = re.fullmatch(
                        r"BILLSTATUS-(\d+)(hr|s)(\d+)\.xml", Path(filename).name
                    )
                    if not match or int(match[1]) != congress:
                        raise CommandError(f"Unexpected bill file: {filename}")
                    with z.open(filename) as f:
                        b = ET.parse(f).getroot().find("bill")
                    if b is None or (
                        b.findtext("congress"),
                        b.findtext("type"),
                        b.findtext("number"),
                    ) != (match[1], match[2].upper(), match[3]):
                        raise CommandError(f"Bill identity mismatch: {filename}")
                    reporter = f"{match[2].upper()} {int(match[3])}"
                    if reporter in reporters:
                        raise CommandError(f"Duplicate bill: {reporter}")
                    reporters.add(reporter)
                    records = [
                        dict(
                            congress=r.findtext("congress"),
                            type=r.findtext("type"),
                            number=r.findtext("number"),
                            relationshipDetails=[
                                dict(
                                    type=d.findtext("type"),
                                    identifiedBy=d.findtext("identifiedBy"),
                                )
                                for d in r.findall("relationshipDetails/item")
                            ],
                        )
                        for r in b.findall("relatedBills/item")
                    ]
                    for target, kind in parse_evidence(
                        congress, reporter, records
                    ).items():
                        expected[reporter, target] = kind
                if len(reporters) == start:
                    raise CommandError(f"No bill records in {path}")
        with transaction.atomic():
            CRSBillReporter.objects.bulk_create(
                [CRSBillReporter(session=congress, reporter=r) for r in sorted(reporters)],
                ignore_conflicts=True, batch_size=500,
            )
            snapshots = CRSBillReporter.objects.filter(session=congress, reporter__in=reporters)
            known = {
                r for r, recorded in snapshots.select_for_update().order_by("reporter")
                .values_list("reporter", "recorded") if recorded
            }
            saved = {
                (r, t): k
                for r, t, k in CRSBillLink.objects.filter(session=congress, reporter__in=reporters).values_list(
                    "reporter", "counterpart", "kind"
                )
            }
            known.update(r for r, _ in saved)
            if (
                any(r in known and saved.get((r, t)) != v for (r, t), v in expected.items())
                or any(pair[0] in reporters and pair not in expected for pair in saved)
            ):
                raise CommandError(
                    "Existing evidence differs: refusing to overwrite newer relationship syncs with a bootstrap snapshot."
                )
            rows = [
                CRSBillLink(session=congress, reporter=r, counterpart=t, kind=k)
                for (r, t), k in expected.items()
                if (r, t) not in saved
            ]
            CRSBillLink.objects.bulk_create(rows, batch_size=500)
            snapshots.filter(recorded=False).update(recorded=True)
        self.stdout.write(
            f"{len(reporters)} reporting bills; {len(expected)} directed evidence records; {len(rows)} inserted."
        )
