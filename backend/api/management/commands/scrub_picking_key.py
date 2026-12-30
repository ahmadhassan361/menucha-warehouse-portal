"""
Remove the picking feed's code from rows that already recorded it.

Capital C have made that code double as the key for cancelling orders and
refunding cards. Before that it was read-only, so past failures that stored
the full address in a sync log were harmless. They are not harmless now:
`SyncLog.error_message` is served to the admin screen, so anyone who can open
that page can read a key that moves money.

The code itself is fixed - the address is redacted before it is logged or
stored - but that does nothing for rows written earlier. This cleans those.

    python manage.py scrub_picking_key --dry-run
    python manage.py scrub_picking_key

Server log FILES are not touched by this and will still hold the code. Rotate
or purge them separately, and ask Capital C to reissue the code if it may have
been seen.
"""
from django.core.management.base import BaseCommand

from api.models import APIConfiguration, SyncLog
from api.services.picking_key import extract, redact


class Command(BaseCommand):
    help = "Strip the picking code out of stored sync messages"

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **opts):
        dry = opts['dry_run']
        if dry:
            self.stdout.write(self.style.WARNING("DRY RUN - nothing will be written\n"))

        total = 0
        total += self._scrub_sync_logs(dry)
        total += self._scrub_config(dry)

        if not total:
            self.stdout.write(self.style.SUCCESS("Nothing to clean."))
            return

        self.stdout.write(self.style.SUCCESS(f"\n{total} row(s) {'would be ' if dry else ''}cleaned."))
        if not dry:
            self.stdout.write(self.style.WARNING(
                "\nServer log files are NOT covered by this. Rotate or purge them too,\n"
                "and consider asking Capital C to reissue the code."
            ))

    def _scrub_sync_logs(self, dry):
        rows = SyncLog.objects.exclude(error_message='').exclude(error_message=None)
        hits = [r for r in rows if extract_present(r.error_message)]
        if not hits:
            self.stdout.write("sync_logs.error_message : clean")
            return 0

        self.stdout.write(self.style.MIGRATE_HEADING(
            f"sync_logs.error_message : {len(hits)} row(s) hold the code"
        ))
        for row in hits[:3]:
            self.stdout.write(f"  before: {row.error_message[:100]}")
            self.stdout.write(f"  after : {redact(row.error_message)[:100]}\n")
        if len(hits) > 3:
            self.stdout.write(f"  ... and {len(hits) - 3} more")

        if not dry:
            for row in hits:
                row.error_message = redact(row.error_message)
                row.save(update_fields=['error_message'])
        return len(hits)

    def _scrub_config(self, dry):
        cleaned = 0
        for cfg in APIConfiguration.objects.all():
            message = cfg.last_sync_message or ''
            if not extract_present(message):
                continue
            self.stdout.write(self.style.MIGRATE_HEADING(
                "api_configuration.last_sync_message holds the code"
            ))
            self.stdout.write(f"  before: {message[:100]}")
            self.stdout.write(f"  after : {redact(message)[:100]}")
            if not dry:
                cfg.last_sync_message = redact(message)
                cfg.save(update_fields=['last_sync_message'])
            cleaned += 1
        if not cleaned:
            self.stdout.write("api_configuration.last_sync_message : clean")
        return cleaned


def extract_present(text: str) -> bool:
    """True when redacting `text` would actually change it."""
    return bool(text) and redact(text) != text
