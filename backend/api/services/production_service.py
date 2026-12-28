import logging
from typing import Any, Dict, List, Optional, Tuple

from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone

from ..models import Order, OrderItem, Product, ProductionJob
from .bin_service import BinService

logger = logging.getLogger(__name__)

# Rules for spotting a made-to-order item from catalogue data. Category alone
# misses some — several custom stamps carry no category at all — so titles are
# matched too, and anything still missed can be flagged by hand once.
SERVICE_CATEGORIES = {'SER'}
STAMP_SUBCATEGORIES = {'STAMP'}
TITLE_RULES = [
    (ProductionJob.STAMP, ('custom stamp', 'seforim stamp', 'stamp -')),
    (ProductionJob.ENGRAVING, ('nameplate', 'name plate', 'plaque', 'engrav')),
]


class ProductionService:
    """
    Keeps made-to-order items out of the picking flow.

    An order holding an unfinished production item is not admitted to the
    floor, so it never takes a bin while a stamp is being cut, and no picker
    is sent looking for something that does not exist yet. The order can still
    be shipped without it on request, which splits the production line into a
    later shipment.
    """

    # ── Classification ───────────────────────────────────────────────────────

    @staticmethod
    def classify(product: Optional[Product], order_item: OrderItem = None) -> Optional[str]:
        """Which kind of production this item needs, or None if it is ordinary stock."""
        if order_item is not None and order_item.book_binding:
            return ProductionJob.BINDING

        if product is None:
            return None

        title = (product.title or '').lower()
        for kind, needles in TITLE_RULES:
            if any(n in title for n in needles):
                return kind

        if (product.subcategory or '').upper() in STAMP_SUBCATEGORIES:
            return ProductionJob.STAMP
        if (product.category or '').upper() in SERVICE_CATEGORIES:
            return ProductionJob.ENGRAVING
        if product.is_production_item:
            return ProductionJob.OTHER
        return None

    @staticmethod
    def flag_catalogue() -> Dict[str, int]:
        """
        Set `is_production_item` on every product the rules recognise.

        Only ever turns the flag on: a product someone flagged by hand stays
        flagged even if the rules would not have found it.
        """
        flagged = 0
        for product in Product.objects.filter(is_production_item=False).iterator():
            if ProductionService.classify(product):
                product.is_production_item = True
                product.save(update_fields=['is_production_item', 'updated_at'])
                flagged += 1

        total = Product.objects.filter(is_production_item=True).count()
        logger.info("Production catalogue: flagged %d new, %d total", flagged, total)
        return {'newly_flagged': flagged, 'total_flagged': total}

    # ── Opening jobs ─────────────────────────────────────────────────────────

    @staticmethod
    @transaction.atomic
    def send_to_production(
        order_item: OrderItem, qty: int = None, user=None,
        kind: str = None, instructions: str = '', notes: str = '',
    ) -> Tuple[Optional[ProductionJob], str]:
        """
        Move units off the pick list and into production.

        If the order has nothing picked yet, its bin is handed straight back —
        there is no reason to hold floor space for an order that cannot be
        completed for days. If part of it is already in a bin, the bin is kept
        so nobody has to go fishing those items back out; `ship_without` is
        the way to release it.
        """
        qty = qty if qty is not None else order_item.qty_remaining
        if qty <= 0:
            return None, "Nothing left to send to production"
        if qty > order_item.qty_remaining:
            return None, f"Only {order_item.qty_remaining} units remaining"

        kind = kind or ProductionService.classify(order_item.product, order_item) or ProductionJob.OTHER
        if not instructions and order_item.book_binding:
            instructions = order_item.book_binding_detail or ''

        job = ProductionJob.objects.create(
            order_item=order_item,
            qty=qty,
            kind=kind,
            instructions=instructions,
            notes=notes,
            created_by=user,
        )

        order_item.qty_in_production = order_item.qty_in_production + qty
        order_item.save(update_fields=['qty_in_production', 'updated_at'])

        order = order_item.order
        picked = order.items.filter(
            shipment_batch=order.current_shipment
        ).aggregate(total=Sum('qty_picked'))['total'] or 0

        if picked == 0 and order.current_bin_id:
            BinService.release(order, reason='waiting on production')
            BinService.admit_orders()

        logger.info(
            "Order %s: %dx %s sent to production (%s)",
            order.number, qty, order_item.sku, kind,
        )
        return job, f"{qty}x {order_item.sku} sent to production"

    @staticmethod
    def open_jobs_for_order(order: Order) -> int:
        """Count of unfinished production jobs in the order's current shipment."""
        return ProductionJob.objects.filter(
            order_item__order=order,
            order_item__shipment_batch=order.current_shipment,
            stage__in=[ProductionJob.WAITING, ProductionJob.IN_PROGRESS],
        ).count()

    @staticmethod
    def auto_open_jobs() -> Dict[str, int]:
        """
        Open jobs for made-to-order lines that arrived in a sync.

        Running this at import time is what keeps these items off the pick
        list entirely — a picker never sees a custom stamp, so a picker can
        never file one as out of stock.
        """
        candidates = OrderItem.objects.filter(
            order__status__in=['open', 'picking'],
            order__ready_to_pack=False,
            qty_picked=0,
            qty_in_production=0,
            qty_short=0,
        ).filter(
            Q(product__is_production_item=True) | Q(book_binding=True)
        ).select_related('product', 'order').exclude(
            # READY has to be here too. Without it, finishing a job made the
            # item a candidate again on the very next sync, which opened a
            # fresh job minutes later and left the order stuck on the Special
            # tab for ever - order 555254 had three jobs for one stamp.
            #
            # A cancelled job is deliberately not excluded: cancelling records
            # the units as short, and the qty_short=0 filter above already
            # keeps those out.
            production_jobs__stage__in=[
                ProductionJob.WAITING,
                ProductionJob.IN_PROGRESS,
                ProductionJob.READY,
            ]
        )

        opened = 0
        for item in candidates:
            job, _ = ProductionService.send_to_production(item, qty=item.qty_ordered)
            opened += int(job is not None)

        if opened:
            logger.info("Production: opened %d jobs automatically", opened)
        return {'opened': opened}

    @staticmethod
    @transaction.atomic
    def convert_shortages() -> Dict[str, int]:
        """
        Rescue made-to-order items already filed as out of stock.

        Before there was anywhere else to put them, every stamp and nameplate
        was recorded as a shortage — which is why some were cancelled outright.
        This moves those units from short to in-production so they are tracked
        as what they are. Only untouched lines are converted: anything already
        picked is left alone.
        """
        items = OrderItem.objects.filter(
            order__status__in=['open', 'picking'],
            order__ready_to_pack=False,
            qty_short__gt=0,
            qty_picked=0,
        ).select_related('product', 'order')

        converted, units = 0, 0
        for item in items:
            kind = ProductionService.classify(item.product, item)
            if not kind:
                continue

            qty = item.qty_short
            item.qty_short = 0
            item.save(update_fields=['qty_short', 'updated_at'])

            job, _ = ProductionService.send_to_production(
                item, qty=qty, kind=kind,
                notes='Converted from an out-of-stock record',
            )
            if job is None:
                # Put it back rather than lose the quantity
                item.qty_short = qty
                item.save(update_fields=['qty_short', 'updated_at'])
                continue

            converted += 1
            units += qty

        if converted:
            logger.info(
                "Production: converted %d shortage lines (%d units) into jobs",
                converted, units,
            )
        return {'converted': converted, 'units': units}

    # ── Closing jobs ─────────────────────────────────────────────────────────

    @staticmethod
    @transaction.atomic
    def mark_ready(job: ProductionJob, user=None) -> Tuple[bool, str]:
        """
        Production finished — the units go back on the pick list and the order
        becomes eligible for the floor again.
        """
        if not job.is_open:
            return False, f"Job is already {job.stage}"

        job.stage = ProductionJob.READY
        job.ready_at = timezone.now()
        job.completed_by = user
        job.save(update_fields=['stage', 'ready_at', 'completed_by', 'updated_at'])

        item = job.order_item
        item.qty_in_production = max(0, item.qty_in_production - job.qty)
        item.save(update_fields=['qty_in_production', 'updated_at'])

        # With nothing left in production the order can compete for a bin again
        BinService.admit_orders()

        logger.info("Production job %d ready: %dx %s", job.id, job.qty, item.sku)
        return True, f"{job.qty}x {item.sku} ready — returned to the pick list"

    @staticmethod
    @transaction.atomic
    def cancel_job(job: ProductionJob, user=None, notes: str = '') -> Tuple[bool, str]:
        """Give up on a production item — the units come off the order."""
        if not job.is_open:
            return False, f"Job is already {job.stage}"

        job.stage = ProductionJob.CANCELLED
        job.completed_by = user
        if notes:
            job.notes = f"{job.notes}\n{notes}".strip()
        job.save(update_fields=['stage', 'completed_by', 'notes', 'updated_at'])

        item = job.order_item
        item.qty_in_production = max(0, item.qty_in_production - job.qty)
        # Cancelled production is a genuine shortage: record it as one so the
        # order can still close out
        item.qty_short = item.qty_short + job.qty
        item.save(update_fields=['qty_in_production', 'qty_short', 'updated_at'])

        BinService.admit_orders()
        return True, f"Production cancelled for {item.sku}"

    # ── Shipping without the production item ─────────────────────────────────

    @staticmethod
    @transaction.atomic
    def ship_without(order: Order, user=None) -> Tuple[bool, str]:
        """
        Send what is ready now and let the production item follow.

        The in-production lines move to a later shipment batch, which leaves
        the current batch pickable and lets the order take a bin immediately.
        """
        open_jobs = ProductionJob.objects.filter(
            order_item__order=order,
            order_item__shipment_batch=order.current_shipment,
            stage__in=[ProductionJob.WAITING, ProductionJob.IN_PROGRESS],
        ).select_related('order_item')

        if not open_jobs.exists():
            return False, f"Order {order.number} has nothing in production"

        remaining_items = order.items.filter(
            shipment_batch=order.current_shipment
        ).exclude(id__in=[j.order_item_id for j in open_jobs])

        if not remaining_items.exists():
            return False, (
                f"Order {order.number} is only production items — "
                "there is nothing to ship without them"
            )

        next_batch = max(order.total_shipments, order.current_shipment) + 1
        moved = set()
        for job in open_jobs:
            item = job.order_item
            if item.id in moved:
                continue
            item.shipment_batch = next_batch
            item.save(update_fields=['shipment_batch', 'updated_at'])
            moved.add(item.id)

        order.total_shipments = next_batch
        order.save(update_fields=['total_shipments', 'updated_at'])

        # The current batch is all stock now, so it can go on the floor
        BinService.admit_orders(user=user)

        logger.info(
            "Order %s shipping without %d production item(s); they move to shipment %d",
            order.number, len(moved), next_batch,
        )
        return True, (
            f"Order {order.number} will ship without {len(moved)} production item(s); "
            f"they follow as shipment {next_batch}"
        )

    # ── Reporting ────────────────────────────────────────────────────────────

    @staticmethod
    def get_production_list(stage: str = None, kind: str = None) -> List[Dict[str, Any]]:
        """Everything currently being made — the Special Items screen."""
        jobs = ProductionJob.objects.select_related(
            'order_item__order', 'order_item__product', 'created_by', 'completed_by'
        ).order_by('stage', 'created_at')

        if stage:
            jobs = jobs.filter(stage=stage)
        else:
            jobs = jobs.filter(stage__in=[ProductionJob.WAITING, ProductionJob.IN_PROGRESS])
        if kind:
            jobs = jobs.filter(kind=kind)

        result = []
        for job in jobs:
            item = job.order_item
            order = item.order
            result.append({
                'id': job.id,
                'kind': job.kind,
                'kind_display': job.get_kind_display(),
                'stage': job.stage,
                'stage_display': job.get_stage_display(),
                'qty': job.qty,
                'instructions': job.instructions,
                'notes': job.notes,
                'due_date': job.due_date,
                # Everything below answers the two questions a special order
                # actually raises: has it been ordered, and what is holding
                # it up. Before this every job just read "Waiting".
                'ordered_from_supplier': job.ordered_from_supplier,
                'ordered_at': job.ordered_at,
                'supplier': job.supplier,
                'waiting_on': job.waiting_on,
                'status_summary': ProductionService.describe_status(job),
                'days_waiting': job.days_waiting,
                'created_at': job.created_at,
                'ready_at': job.ready_at,
                'created_by': job.created_by.username if job.created_by else None,
                'order_id': order.id,
                'order_number': order.number,
                'customer_name': order.customer_name,
                'order_status': order.status,
                'bin_label': order.current_bin.label if order.current_bin_id else None,
                'item_id': item.id,
                'sku': item.sku,
                'title': item.title,
                'image_url': item.image_url,
                'category': item.category,
                # True when the rest of the order is done and only this holds it up,
                # which is what makes an order worth shipping without it
                'blocking_only': all(
                    other.qty_remaining <= 0
                    for other in order.items.filter(
                        shipment_batch=order.current_shipment
                    ).exclude(id=item.id)
                ),
            })
        return result

    @staticmethod
    @transaction.atomic
    def mark_item_special(item: OrderItem, user=None, kind: str = None,
                          instructions: str = '', flag_product: bool = True) -> Tuple[bool, str]:
        """
        Flag one order line as a special item by hand.

        The title and category rules catch most made-to-order goods, but not
        all, and anything missed is picked as ordinary stock and then
        cancelled when it cannot be found. This is the manual escape hatch.

        With flag_product set, the product itself is marked too, so future
        orders for the same thing are caught automatically.
        """
        existing = item.production_jobs.filter(
            stage__in=[ProductionJob.WAITING, ProductionJob.IN_PROGRESS]
        ).first()
        if existing:
            return False, f"{item.sku} is already a special item"

        qty = item.qty_remaining
        if qty <= 0:
            qty = max(item.qty_ordered - item.qty_picked, 0)
        if qty <= 0:
            return False, f"Nothing left on {item.sku} to send to production"

        job, message = ProductionService.send_to_production(
            order_item=item, qty=qty, kind=kind or ProductionJob.OTHER,
            instructions=instructions, user=user,
        )
        if job is None:
            return False, message

        item.manually_marked_special = True
        item.save(update_fields=['manually_marked_special', 'updated_at'])

        if flag_product and item.product_id and not item.product.is_production_item:
            item.product.is_production_item = True
            item.product.save(update_fields=['is_production_item'])

        logger.info(f"{item.sku} on order {item.order.number} marked special by {user}")
        return True, message

    @staticmethod
    def describe_status(job: ProductionJob) -> str:
        """
        One line a person can act on, instead of the bare word "Waiting".

        Reads the job in priority order: what it is blocked on, whether it has
        been ordered, and how long it has been sitting.
        """
        if job.stage == ProductionJob.READY:
            return 'Ready to pack'
        if job.stage == ProductionJob.CANCELLED:
            return 'Cancelled'

        if job.waiting_on:
            base = f"Waiting on {job.waiting_on}"
        elif job.stage == ProductionJob.IN_PROGRESS:
            base = 'Being made'
        elif job.ordered_from_supplier:
            who = job.supplier or 'supplier'
            base = f"Ordered from {who}"
        else:
            base = 'Not ordered yet'

        days = job.days_waiting
        if days:
            base += f" — {days} day{'s' if days != 1 else ''}"
        if job.due_date:
            base += f", due {job.due_date:%-d %b}"
        return base

    @staticmethod
    def update_job(job: ProductionJob, user=None, **fields) -> Tuple[bool, str]:
        """Update the detail on one special order. Only named fields change."""
        allowed = ('stage', 'waiting_on', 'supplier', 'notes', 'instructions',
                   'due_date', 'ordered_from_supplier')
        changed = []
        for name in allowed:
            if name not in fields or fields[name] is None:
                continue
            value = fields[name]
            if name == 'stage' and value not in dict(ProductionJob.STAGE_CHOICES):
                return False, f"Unknown stage '{value}'"
            if name == 'ordered_from_supplier':
                value = bool(value)
                if value and not job.ordered_at:
                    job.ordered_at = timezone.now()
                    changed.append('ordered_at')
                elif not value:
                    job.ordered_at = None
                    changed.append('ordered_at')
            setattr(job, name, value)
            changed.append(name)

        if not changed:
            return False, 'Nothing to update'

        if 'stage' in changed and job.stage == ProductionJob.READY:
            return ProductionService.mark_ready(job, user=user)

        changed.append('updated_at')
        job.save(update_fields=list(dict.fromkeys(changed)))
        logger.info(f"Production job {job.id} updated by {user}: {sorted(set(changed))}")
        return True, ProductionService.describe_status(job)

    @staticmethod
    def get_stats() -> Dict[str, int]:
        open_q = Q(stage__in=[ProductionJob.WAITING, ProductionJob.IN_PROGRESS])
        by_kind = dict(
            ProductionJob.objects.filter(open_q).values_list('kind').annotate(n=Count('id'))
        )
        return {
            'open_jobs': ProductionJob.objects.filter(open_q).count(),
            'waiting': ProductionJob.objects.filter(stage=ProductionJob.WAITING).count(),
            'in_progress': ProductionJob.objects.filter(stage=ProductionJob.IN_PROGRESS).count(),
            'ready_today': ProductionJob.objects.filter(
                stage=ProductionJob.READY, ready_at__date=timezone.now().date()
            ).count(),
            'stamps': by_kind.get(ProductionJob.STAMP, 0),
            'engraving': by_kind.get(ProductionJob.ENGRAVING, 0),
            'binding': by_kind.get(ProductionJob.BINDING, 0),
            'other': by_kind.get(ProductionJob.OTHER, 0),
            'orders_held': Order.objects.filter(
                items__production_jobs__stage__in=[ProductionJob.WAITING, ProductionJob.IN_PROGRESS]
            ).distinct().count(),
        }
