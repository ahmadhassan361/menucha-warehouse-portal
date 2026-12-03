"""
Correct bin reservations that have drifted.

A bin reserves an order's footprint when the order reaches the floor, but the
quantity underneath keeps moving — the sync rewrites quantities when an order
is amended, splits move lines between shipments, resolved shortages put units
back. This recomputes every live reservation from the current order.

Runs automatically on each order sync; this is for running it by hand.

    python manage.py reconcile_bins --dry-run
    python manage.py reconcile_bins
"""
from django.core.management.base import BaseCommand
from django.db.models import F, Q, Sum

from api.models import Bin, BinAssignment, Order
from api.services import BinService


class Command(BaseCommand):
    help = "Recompute bin reservations from current order quantities"

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true',
                            help="Report the drift without correcting it")

    def handle(self, *args, **options):
        if options['dry_run']:
            footprints = dict(
                Order.objects.filter(current_bin__isnull=False).annotate(
                    footprint=Sum(
                        'items__qty_ordered',
                        filter=Q(items__shipment_batch=F('current_shipment')),
                    )
                ).values_list('id', 'footprint')
            )
            drifted = empty = orphan = departed = 0
            LIVE = ('open', 'picking', 'ready_to_pack')
            for a in BinAssignment.objects.filter(released_at__isnull=True).select_related('order', 'bin'):
                if a.order.status not in LIVE:
                    departed += 1
                    self.stdout.write(
                        f"  order {a.order.number} is {a.order.status} but still holds "
                        f"bin {a.bin.label} ({a.slots} units)"
                    )
                    continue
                if a.order_id not in footprints:
                    orphan += 1
                    continue
                footprint = footprints[a.order_id] or 0
                if footprint <= 0:
                    empty += 1
                elif footprint != a.slots:
                    drifted += 1
                    self.stdout.write(
                        f"  order {a.order.number} in bin {a.bin.label}: "
                        f"reserved {a.slots}, needs {footprint}"
                    )
            self.stdout.write(
                f"\n{drifted} drifted, {empty} now empty, {orphan} orphaned, "
                f"{departed} held by orders that have left the floor"
            )
            self.stdout.write(self.style.WARNING("Dry run — nothing written"))
            return

        result = BinService.reconcile()
        self.stdout.write(self.style.SUCCESS(
            f"Corrected {result['corrected']} reservations, "
            f"freed {result['emptied']} empty, cleared {result['orphans_cleared']} orphans, "
            f"released {result['departed_released']} from orders no longer on the floor"
        ))

        if result['bins_over_capacity']:
            self.stdout.write(self.style.WARNING(
                f"{result['bins_over_capacity']} bin(s) now hold more than their capacity — "
                "orders grew after they were placed. Goods are already in them, so nothing "
                "was moved; they will clear as those orders pack out."
            ))

        placed = BinService.admit_orders()
        if placed['admitted']:
            self.stdout.write(f"Placed {placed['admitted']} waiting order(s) in the freed space")
