from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from pymongo.errors import PyMongoError

from sync.mappings import save_first_settings


class Command(BaseCommand):
    help = "Create the collections in both databases and save the mapping rules."

    def handle(self, *args, **options):
        try:
            for alias in ("default", "campus_b"):
                call_command("migrate", database=alias, verbosity=0)
        except PyMongoError as exc:
            raise CommandError(
                "Cannot use the databases. Is MongoDB running? On Windows, open PowerShell "
                "as administrator and run: Start-Service MongoDB\n"
                f"Details: {str(exc)[:300]}"
            )
        save_first_settings()
        self.stdout.write(self.style.SUCCESS("Both databases are ready."))
