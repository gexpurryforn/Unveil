from django.conf import settings
from django.core.management.base import BaseCommand

from core.registry import import_brokers, import_jurisdictions


class Command(BaseCommand):
    help = "Import jurisdiction and (fictional example) broker seed data from data/"

    def handle(self, *args, **options):
        data_dir = settings.BASE_DIR / "data"
        j_created, j_updated = import_jurisdictions(str(data_dir / "jurisdictions.json"))
        b_created, b_updated = import_brokers(
            str(data_dir / "brokers.example.json")
        )
        r_created, r_updated = import_brokers(
            str(data_dir / "brokers.researched.json")
        )
        self.stdout.write(
            f"jurisdictions: created={j_created} updated={j_updated}"
        )
        self.stdout.write(f"brokers: created={b_created} updated={b_updated}")
        self.stdout.write(
            f"researched brokers: created={r_created} updated={r_updated}"
        )
