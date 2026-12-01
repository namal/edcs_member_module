import csv
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from members.member_migration import read_member_csv
from members.models import Member, MemberMigrationRecord


class Command(BaseCommand):
    help = "Import incomplete legacy members for administrator review and completion."

    def add_arguments(self, parser):
        parser.add_argument("csv_file", type=Path)
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        try:
            records = read_member_csv(options["csv_file"])
        except (OSError, UnicodeError, ValueError, csv.Error) as error:
            raise CommandError(str(error)) from error
        created = skipped = 0
        with transaction.atomic():
            for record in records:
                existing = MemberMigrationRecord.objects.filter(
                    member_no=record.member_no
                ).first()
                if existing:
                    if existing.source_data != record.source_data:
                        raise CommandError(
                            f"Row {record.source_row} conflicts with an earlier import. "
                            "No records were changed. Review the existing migration record."
                        )
                    skipped += 1
                    continue
                if Member.objects.filter(member_no__iexact=record.member_no).exists():
                    raise CommandError(
                        f"Row {record.source_row} already has a registered member number. "
                        "No records were changed. Review the existing member first."
                    )
                created += 1
                if not options["dry_run"]:
                    record.save()
        review_count = sum(bool(record.import_issues) for record in records)
        action = "Would import" if options["dry_run"] else "Imported"
        self.stdout.write(
            self.style.SUCCESS(
                f"{action} {created} incomplete members; skipped {skipped} previously imported rows. "
                f"{review_count} rows have source values to review."
            )
        )
