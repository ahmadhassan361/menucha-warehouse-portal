"""
One-time setup for bin picking.

The pick list only offers orders that hold a bin, so on the day this ships
every existing order has to be placed — otherwise pickers open the app to an
empty list. Run this once after migrating:

    python manage.py init_bins

Safe to re-run: it only ever adds bins and places orders that have none.
"""
from django.core.management.base import BaseCommand

from api.models import Bin, Order
from api.services import BinService


class Command(BaseCommand):
    help = "Create the shared bin pool and place existing orders into bins"

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run', action='store_true',
            help="Report what would happen without writing anything",
        )

    def handle(self, *args, **options):
        capacity, pool = BinService.capacity(), BinService.pool_size()
        self.stdout.write(f"Pool: {pool} shared bins x {capacity} units")

        waiting = Order.objects.filter(
            status__in=['open', 'picking'], ready_to_pack=False, current_bin__isnull=True,
        )
        self.stdout.write(f"Orders needing a bin: {waiting.count()}")

        if options['dry_run']:
            self.stdout.write(self.style.WARNING("Dry run — nothing written"))
            return

        created = BinService.ensure_pool()
        self.stdout.write(f"Shared bins created: {created}")

        result = BinService.admit_orders()
        stats = BinService.get_stats()

        self.stdout.write(self.style.SUCCESS(
            f"Admitted {result['admitted']} orders "
            f"({stats['orders_on_floor']} on the floor, {stats['cartons_open']} in cartons)"
        ))
        self.stdout.write(
            f"Shared capacity: {stats['used_units']}/{stats['capacity_units']} units used, "
            f"{stats['orders_waiting']} orders queued"
        )
        if result['blocked']:
            self.stdout.write(self.style.WARNING(
                f"{result['blocked']} orders could not fit and are waiting for space"
            ))
