from django.conf import settings
from django.core.management.base import BaseCommand

from core.registry import import_brokers, import_jurisdictions


class Command(BaseCommand):
    help = "Import jurisdiction and broker seed data from data/"

    def handle(self, *args, **options):
        data_dir = settings.BASE_DIR / "data"
        j_created, j_updated = import_jurisdictions(str(data_dir / "jurisdictions.json"))
        b_created, b_updated = import_brokers(
            str(data_dir / "brokers.researched.json")
        )
        g_created, g_updated = import_brokers(
            str(data_dir / "brokers.researched-global.json")
        )
        self.stdout.write(
            f"jurisdictions: created={j_created} updated={j_updated}"
        )
        self.stdout.write(
            f"researched brokers: created={b_created} updated={b_updated}"
        )
        self.stdout.write(
            f"global brokers: created={g_created} updated={g_updated}"
        )
