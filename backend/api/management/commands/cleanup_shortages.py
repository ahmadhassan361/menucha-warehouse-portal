"""
Drop finished orders out of open shortages.

    python manage.py cleanup_shortages --dry-run
    python manage.py cleanup_shortages
"""
from django.core.management.base import BaseCommand

from api.services import StockExceptionService


class Command(BaseCommand):
    help = "Remove shipped/packed/cancelled orders from open shortages and close empty ones"

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true',
                            help='Report what would change without touching anything')

    def handle(self, *args, **options):
        result = StockExceptionService.close_finished_orders(dry_run=options['dry_run'])

        header = 'DRY RUN - nothing was changed' if result['dry_run'] else 'Shortage cleanup complete'
        self.stdout.write(self.style.WARNING(header) if result['dry_run']
                          else self.style.SUCCESS(header))
        self.stdout.write(f"  open shortages checked   : {result['exceptions_checked']}")
        self.stdout.write(f"  finished order refs      : {result['refs_removed']}")
        self.stdout.write(f"  shortages fully closed   : {result['exceptions_closed']}")
        for sku in result['closed'][:40]:
            self.stdout.write(f"      {sku}")
