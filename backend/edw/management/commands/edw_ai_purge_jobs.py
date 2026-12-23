"""Purge finished or abandoned System-One `AIJob` rows (scrubbed payloads) past `EDW_AI['job_retention_hours']`."""
from django.core.management.base import BaseCommand

from edw.ai import service


class Command(BaseCommand):
    help = "Delete finished/abandoned non-training AIJob rows older than the configured retention window."

    def add_arguments(self, parser):
        parser.add_argument(
            "--retention-hours",
            type=float,
            default=None,
            help="Override EDW_AI['job_retention_hours'] (0 disables purging).",
        )

    def handle(self, *args, **options):
        deleted = service.purge_expired_jobs(retention_hours=options.get("retention_hours"))
        self.stdout.write(f"EDW_AI_JOB_PURGE deleted={deleted}")
