"""
Repair the state these three bugs left behind.

1. Duplicate production jobs. The auto-detection sweep excluded items with a
   waiting or in-progress job but not a ready one, so finishing a job made the
   item a candidate again on the next sync. Order 555254 collected three jobs
   for one stamp and could never leave the Special tab.

2. Orders with nothing to ship. Every line written off with "Ship without"
   leaves no parcel, but the import sweep still stamped them 'packed'.

3. qty_in_production left behind by the duplicates above.

Safe to run repeatedly. --dry-run shows what it would do.
"""
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Count, Sum

from api.models import Order, OrderItem, ProductionJob


# Most advanced first: when an item has several jobs, the furthest along is the
# real one and the rest are the loop's copies.
STAGE_RANK = {
    ProductionJob.READY: 0,
    ProductionJob.IN_PROGRESS: 1,
    ProductionJob.WAITING: 2,
    ProductionJob.CANCELLED: 3,
}


class Command(BaseCommand):
    help = "Repair duplicate production jobs and orders with nothing left to ship"

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        dry = options['dry_run']
        if dry:
            self.stdout.write(self.style.WARNING("DRY RUN - nothing will be written\n"))

        self._dedupe_jobs(dry)
        self._flag_nothing_to_ship(dry)
        self._resync_production_counts(dry)

    # ── 1. duplicate production jobs ─────────────────────────────────────────

    def _dedupe_jobs(self, dry):
        dupes = (
            ProductionJob.objects
            .values('order_item_id')
            .annotate(n=Count('id'))
            .filter(n__gt=1)
        )
        if not dupes:
            self.stdout.write("Duplicate production jobs: none\n")
            return

        self.stdout.write(self.style.MIGRATE_HEADING(
            f"Duplicate production jobs: {len(dupes)} item(s)"
        ))
        removed = 0
        for row in dupes:
            jobs = list(ProductionJob.objects.filter(order_item_id=row['order_item_id']))
            jobs.sort(key=lambda j: (STAGE_RANK.get(j.stage, 9), j.id))
            keep, drop = jobs[0], jobs[1:]
            item = keep.order_item

            self.stdout.write(
                f"  {item.order.number} {item.sku}: keeping job {keep.id} ({keep.stage}), "
                f"removing {', '.join(f'{j.id} ({j.stage})' for j in drop)}"
            )
            if not dry:
                with transaction.atomic():
                    ProductionJob.objects.filter(id__in=[j.id for j in drop]).delete()
            removed += len(drop)

        self.stdout.write(self.style.SUCCESS(f"  removed {removed} duplicate job(s)\n"))

    # ── 2. orders where nothing will ship ────────────────────────────────────

    def _flag_nothing_to_ship(self, dry):
        """
        A packed or ready order where not one unit was picked has no parcel
        behind it. Flagging moves it off the Packed tab and onto Cancelled for
        review, rather than leaving it to be shipped as an empty box.
        """
        candidates = (
            Order.objects
            .filter(status__in=['packed', 'ready_to_pack'], nothing_to_ship=False)
            .annotate(picked=Sum('items__qty_picked'))
            .filter(picked=0)
        )
        total = candidates.count()
        if not total:
            self.stdout.write("Orders with nothing to ship: none\n")
            return

        self.stdout.write(self.style.MIGRATE_HEADING(
            f"Orders with nothing to ship: {total}"
        ))
        for order in candidates[:20]:
            self.stdout.write(f"  {order.number} ({order.status}, packed {order.packed_at:%Y-%m-%d})"
                              if order.packed_at else f"  {order.number} ({order.status})")
        if total > 20:
            self.stdout.write(f"  ... and {total - 20} more")

        if not dry:
            updated = candidates.update(nothing_to_ship=True)
            self.stdout.write(self.style.SUCCESS(f"  flagged {updated}\n"))
        else:
            self.stdout.write("")

    # ── 3. qty_in_production drift ───────────────────────────────────────────

    def _resync_production_counts(self, dry):
        """
        qty_in_production is incremented when a job opens. The duplicate jobs
        above incremented it more than once, so some lines claim more units in
        production than they have ordered - which holds the order back for ever.
        """
        fixed = 0
        items = OrderItem.objects.filter(qty_in_production__gt=0).select_related('order')
        for item in items:
            open_units = (
                ProductionJob.objects
                .filter(
                    order_item=item,
                    stage__in=[ProductionJob.WAITING, ProductionJob.IN_PROGRESS],
                )
                .aggregate(total=Sum('qty'))['total'] or 0
            )
            if open_units == item.qty_in_production:
                continue
            self.stdout.write(
                f"  {item.order.number} {item.sku}: "
                f"qty_in_production {item.qty_in_production} -> {open_units}"
            )
            if not dry:
                item.qty_in_production = open_units
                item.save(update_fields=['qty_in_production', 'updated_at'])
            fixed += 1

        if fixed:
            self.stdout.write(self.style.SUCCESS(f"  corrected {fixed} line(s)\n"))
        else:
            self.stdout.write("qty_in_production drift: none\n")
