from django.core.management.base import BaseCommand

from apps.legislation.provision_index import refresh


class Command(BaseCommand):
    help = "Refresh a Congress's local provision matches if its active texts or CRS evidence changed."

    def add_arguments(self, parser):
        parser.add_argument("--congress", type=int, required=True)

    def handle(self, congress, **options):
        self.stdout.write(str(refresh(congress)))
