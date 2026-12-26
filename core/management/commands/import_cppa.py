import datetime

from django.core.management.base import BaseCommand, CommandError

from core.cpparegistry import (
    CppaTransformError,
    build_payloads,
    parse_csv_file,
    run_import,
)


class Command(BaseCommand):
    help = (
        "Import brokers from an official CPPA Data Broker Registry CSV "
        "(downloaded snapshot; no network access at runtime)"
    )

    def add_arguments(self, parser):
        parser.add_argument("path", help="Path to the CPPA registry.csv file")
        parser.add_argument(
            "--checked-at",
            default=None,
            help="Snapshot check date YYYY-MM-DD (default: today)",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Validate and report counts without writing anything",
        )

    def handle(self, *args, **options):
        checked_at = datetime.date.today()
        if options["checked_at"]:
            try:
                checked_at = datetime.date.fromisoformat(options["checked_at"])
            except ValueError as exc:
                raise CommandError(
                    f"invalid --checked-at: {options['checked_at']!r}"
                ) from exc
        try:
            rows = parse_csv_file(options["path"])
            payloads = build_payloads(rows, checked_at)
        except CppaTransformError as exc:
            raise CommandError(str(exc)) from exc
        created, updated = run_import(payloads, dry_run=options["dry_run"])
        prefix = "[dry-run] " if options["dry_run"] else ""
        self.stdout.write(
            f"{prefix}brokers: created={created} updated={updated} "
            f"(rows={len(rows)}, checked_at={checked_at.isoformat()})"
        )
