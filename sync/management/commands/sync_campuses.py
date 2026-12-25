from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from pymongo.errors import PyMongoError

from sync.engine import SyncAlreadyRunning, SyncEngine
from sync.mappings import DatabasesNotReady


class Command(BaseCommand):
    help = "Sync the Campus A and Campus B databases in both directions."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true",
                            help="Show what would change, but do not save anything.")
        parser.add_argument("--trigger", choices=["manual", "weekly"], default="manual",
                            help="Written in the sync history. The weekly job uses 'weekly'.")

    def handle(self, *args, dry_run, trigger, **options):
        self.stdout.write(f"{timezone.localtime():%Y-%m-%d %H:%M:%S}  "
                          f"{'Dry run' if dry_run else 'Sync'} started ({trigger})")
        try:
            engine = SyncEngine(trigger=trigger, dry_run=dry_run).run()
        except (SyncAlreadyRunning, DatabasesNotReady) as exc:
            raise CommandError(str(exc))
        except PyMongoError as exc:
            raise CommandError(
                "Cannot use the databases. Is MongoDB running? On Windows, open PowerShell "
                "as administrator and run: Start-Service MongoDB\n"
                f"Details: {str(exc)[:300]}"
            )

        c = engine.counts
        rows = [("", "Campus A", "Campus B")] + [
            (name, c[f"{key}_a"], c[f"{key}_b"])
            for name, key in [
                ("Records read", "read"), ("Rejected", "rejected"), ("New records added", "new_in"),
                ("Records updated", "updated_in"), ("Records deleted", "deleted_in"),
            ]
        ]
        for name, a, b in rows:
            self.stdout.write(f"  {name:<20}{a:>10}{b:>10}")
        self.stdout.write(f"  Same students found and linked: {c['students_linked']}")
        self.stdout.write(f"  Possible duplicates to check:   {c['to_check']}")
        self.stdout.write(f"  Conflicts (newest change won):  {c['conflicts']}")

        if dry_run:
            for change in engine.changes:
                self.stdout.write(f"    {change['action']:<8} {change['entity']:<11} "
                                  f"{change['from']} -> {change['to']}  {change['label']}")
            for problem in engine.problems:
                self.stdout.write(f"    problem  {problem['entity']:<11} Campus {problem['side']}  "
                                  f"{problem['label']}: {problem['field_name']} - {problem['reason']}")
            self.stdout.write(self.style.WARNING("Dry run: nothing was saved."))
        else:
            self.stdout.write(self.style.SUCCESS("Sync completed."))
