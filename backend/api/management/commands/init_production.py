"""
One-time setup for special (made-to-order) items.

Flags the catalogue, opens production jobs for items already sitting in open
orders, and optionally converts the out-of-stock records that were being used
as a stand-in for "it's being made".

    python manage.py init_production --dry-run
    python manage.py init_production --convert

Safe to re-run.
"""
from django.core.management.base import BaseCommand

from api.models import Order, OrderItem, Product, ProductionJob, StockException
from api.services import ProductionService


class Command(BaseCommand):
    help = "Flag made-to-order products and open production jobs for them"

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true',
                            help="Report what would happen without writing anything")
        parser.add_argument('--convert', action='store_true',
                            help="Convert existing out-of-stock records for production "
                                 "items into production jobs")

    def handle(self, *args, **options):
        dry = options['dry_run']

        would_flag = sum(
            1 for p in Product.objects.filter(is_production_item=False).iterator()
            if ProductionService.classify(p)
        )
        self.stdout.write(f"Products the rules recognise as made-to-order: {would_flag}")

        if dry:
            candidates = OrderItem.objects.filter(
                order__status__in=['open', 'picking'], order__ready_to_pack=False,
                qty_picked=0, qty_in_production=0, qty_short=0,
            ).select_related('product')
            would_open = sum(
                1 for i in candidates if ProductionService.classify(i.product, i)
            )
            self.stdout.write(f"Production jobs that would open: {would_open}")
            self.stdout.write(self.style.WARNING("Dry run — nothing written"))
            return

        flagged = ProductionService.flag_catalogue()
        self.stdout.write(
            f"Flagged {flagged['newly_flagged']} products "
            f"({flagged['total_flagged']} total)"
        )

        opened = ProductionService.auto_open_jobs()
        self.stdout.write(self.style.SUCCESS(f"Opened {opened['opened']} production jobs"))

        if options['convert']:
            # Items already filed as short are invisible to the auto-opener, so
            # without this the ones stuck today stay stuck
            moved = ProductionService.convert_shortages()
            self.stdout.write(self.style.SUCCESS(
                f"Converted {moved['converted']} shortage lines "
                f"({moved['units']} units) into production jobs"
            ))

            # These were only ever marked short because production had nowhere
            # else to live; close them so shortage reporting stops counting them
            skus = set(
                Product.objects.filter(is_production_item=True).values_list('sku', flat=True)
            )
            stale = StockException.objects.filter(sku__in=skus, resolved=False)
            count = stale.count()
            stale.update(resolved=True, notes='Resolved: tracked as a production job instead')
            self.stdout.write(self.style.SUCCESS(
                f"Resolved {count} out-of-stock records that were really production items"
            ))

        stats = ProductionService.get_stats()
        self.stdout.write(
            f"Open jobs: {stats['open_jobs']} "
            f"(stamps {stats['stamps']}, engraving {stats['engraving']}, "
            f"binding {stats['binding']}, other {stats['other']}); "
            f"{stats['orders_held']} orders held off the floor"
        )
