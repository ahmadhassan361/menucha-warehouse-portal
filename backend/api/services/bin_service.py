import logging
from typing import Dict, List, Optional, Tuple

from django.conf import settings
from django.db import transaction
from django.db.models import F, Prefetch, Q, Sum
from django.utils import timezone

from ..models import Bin, BinAssignment, Order

logger = logging.getLogger(__name__)


class BinService:
    """
    Allocates orders to physical bins and, through that, decides what the floor
    is working on.

    The shared-bin pool is deliberately small — far smaller than the open
    backlog — so it doubles as the limit on how much stock can be sitting out
    at once. An order only reaches the pick list once it holds a bin, and the
    bin is freed when the order is packed, which admits the next order behind
    it. Nothing is picked that has nowhere to go.
    """

    @staticmethod
    def capacity() -> int:
        return getattr(settings, 'BIN_CAPACITY_UNITS', 10)

    @staticmethod
    def pool_size() -> int:
        return getattr(settings, 'SHARED_BIN_COUNT', 40)

    # ── Pool setup ───────────────────────────────────────────────────────────

    @staticmethod
    def ensure_pool() -> int:
        """
        Make sure the numbered shared bins exist. Safe to call repeatedly;
        only ever adds bins, never removes one that might hold goods.
        """
        capacity = BinService.capacity()
        created = 0
        for n in range(1, BinService.pool_size() + 1):
            _, was_created = Bin.objects.get_or_create(
                label=str(n),
                kind=Bin.SHARED,
                defaults={'capacity': capacity},
            )
            created += int(was_created)
        if created:
            logger.info("Bin pool: created %d shared bins", created)
        return created

    # ── Footprint ────────────────────────────────────────────────────────────

    @staticmethod
    def order_footprint(order: Order) -> int:
        """
        Units expected to land in the bin for this order's current shipment.

        Reserved in full at assignment time rather than growing pick by pick,
        so an order can never outgrow the bin it was dropped into.
        """
        return order.items.filter(
            shipment_batch=order.current_shipment
        ).aggregate(total=Sum('qty_ordered'))['total'] or 0

    # ── Assignment ───────────────────────────────────────────────────────────

    @staticmethod
    @transaction.atomic
    def assign(order: Order, user=None) -> Tuple[Optional[Bin], str]:
        """
        Give an order somewhere to go.

        Orders larger than a bin get a carton of their own, which keeps the
        shared pool free for the small orders that benefit from combining.
        Returns (bin, message); bin is None when the pool is full.
        """
        if order.current_bin_id:
            return order.current_bin, f"Order {order.number} already in bin {order.current_bin.label}"

        footprint = BinService.order_footprint(order)
        if footprint <= 0:
            return None, f"Order {order.number} has nothing to pick in shipment {order.current_shipment}"

        capacity = BinService.capacity()

        if footprint > capacity:
            # Too big to share — its own carton, outside the pool
            target, _ = Bin.objects.get_or_create(
                label=f"BOX-{order.number}",
                defaults={'kind': Bin.CARTON, 'capacity': footprint},
            )
            if target.capacity < footprint:
                target.capacity = footprint
                target.save(update_fields=['capacity', 'updated_at'])
        else:
            target = BinService._best_fit(footprint)
            if target is None:
                return None, "All bins are full"

        BinAssignment.objects.create(
            order=order,
            bin=target,
            slots=footprint,
            shipment_batch=order.current_shipment,
            assigned_by=user,
        )
        order.current_bin = target
        order.save(update_fields=['current_bin', 'updated_at'])

        logger.info(
            "Order %s -> bin %s (%d units, shipment %d)",
            order.number, target.label, footprint, order.current_shipment,
        )
        return target, f"Order {order.number} assigned to bin {target.label}"

    @staticmethod
    def _best_fit(footprint: int) -> Optional[Bin]:
        """
        Tightest bin the order still fits in, so small orders fill the gaps
        left by earlier ones instead of each opening a fresh bin.

        Rows are locked while free space is measured — two pickers admitting
        orders at the same moment must not both claim the same last slot.
        """
        candidates = Bin.objects.select_for_update().filter(
            kind=Bin.SHARED, is_active=True
        ).order_by('id')

        best, best_free = None, None
        for b in candidates:
            free = b.free_slots
            if free >= footprint and (best_free is None or free < best_free):
                best, best_free = b, free
                if free == footprint:
                    break  # exact fit, nothing will beat it
        return best

    # ── Release ──────────────────────────────────────────────────────────────

    @staticmethod
    @transaction.atomic
    def release(order: Order, reason: str = 'packed') -> bool:
        """
        Free the space an order was holding. Called when it is packed, or when
        its picks are undone and it drops out of the wave.
        """
        updated = BinAssignment.objects.filter(
            order=order, released_at__isnull=True
        ).update(released_at=timezone.now())

        if order.current_bin_id:
            label = order.current_bin.label
            order.current_bin = None
            order.save(update_fields=['current_bin', 'updated_at'])
            logger.info("Order %s released from bin %s (%s)", order.number, label, reason)

        # A carton exists only for its order; retire it so it stops being listed
        Bin.objects.filter(
            kind=Bin.CARTON, label=f"BOX-{order.number}", is_active=True
        ).update(is_active=False)

        return updated > 0

    # ── Keeping reservations honest ──────────────────────────────────────────

    @staticmethod
    @transaction.atomic
    def resync_slots(order: Order) -> bool:
        """
        Bring one order's reservation back in line with what it actually needs.

        A reservation is taken once, when the order reaches the floor, but the
        quantity underneath it keeps moving: the sync rewrites `qty_ordered`
        whenever an order is amended upstream, splits move lines between
        shipments, and resolving a shortage puts units back. Left alone the
        reservation silently stops describing the bin, which defeats the point
        of reserving at all.

        An order that outgrows its bin is reported over capacity rather than
        moved — the goods are already physically in there.
        """
        assignment = BinAssignment.objects.select_for_update().filter(
            order=order, released_at__isnull=True
        ).first()
        if assignment is None:
            return False

        footprint = BinService.order_footprint(order)

        if footprint <= 0:
            # Nothing left in this shipment; the bin space is free
            BinService.release(order, reason='nothing left to pick')
            return True

        if footprint == assignment.slots:
            return False

        previous = assignment.slots
        assignment.slots = footprint
        assignment.save(update_fields=['slots'])

        bin_obj = assignment.bin
        if bin_obj.used_slots > bin_obj.capacity:
            logger.warning(
                "Bin %s is over capacity (%d/%d) after order %s grew from %d to %d units",
                bin_obj.label, bin_obj.used_slots, bin_obj.capacity,
                order.number, previous, footprint,
            )
        else:
            logger.info(
                "Order %s reservation %d -> %d units in bin %s",
                order.number, previous, footprint, bin_obj.label,
            )
        return True

    @staticmethod
    def reconcile() -> Dict[str, int]:
        """
        Sweep every live reservation and correct the ones that have drifted.

        Cheap enough to run on every sync: one query for the footprints, one
        bulk update for whatever moved.
        """
        footprints = dict(
            Order.objects.filter(current_bin__isnull=False).annotate(
                footprint=Sum(
                    'items__qty_ordered',
                    filter=Q(items__shipment_batch=F('current_shipment')),
                )
            ).values_list('id', 'footprint')
        )

        assignments = list(
            BinAssignment.objects.filter(released_at__isnull=True).select_related('order')
        )

        # Anything no longer being picked or packed has left the floor, whatever
        # route it took to get there — a packer, the website marking it
        # fulfilled, a cancellation. Holding its space would shrink the pool.
        LIVE_STATUSES = ('open', 'picking', 'ready_to_pack')

        changed, emptied, orphaned, departed = [], [], [], []
        for assignment in assignments:
            if assignment.order.status not in LIVE_STATUSES:
                # One exception: an order cancelled after stock was picked for
                # it still has those goods sitting in its bin. Freeing the slot
                # now would hand the space to another order and mix the two
                # lots together. It keeps the bin until someone confirms the
                # stock went back on the shelf.
                if assignment.order.restock_required and not assignment.order.restock_done_at:
                    continue
                departed.append(assignment)
                continue

            if assignment.order_id not in footprints:
                # Active reservation on an order that no longer points at a bin.
                # Left in place it would trip the one-bin-per-order constraint
                # the next time the order is placed.
                orphaned.append(assignment)
                continue

            footprint = footprints[assignment.order_id] or 0
            if footprint <= 0:
                emptied.append(assignment)
            elif footprint != assignment.slots:
                assignment.slots = footprint
                changed.append(assignment)

        if changed:
            BinAssignment.objects.bulk_update(changed, ['slots'])
        for assignment in emptied + orphaned + departed:
            BinService.release(assignment.order, reason='reconcile')

        over_capacity = sum(
            1 for b in Bin.objects.filter(kind=Bin.SHARED, is_active=True)
            if b.used_slots > b.capacity
        )

        if changed or emptied or orphaned or departed:
            logger.info(
                "Bin reconcile: %d corrected, %d emptied, %d orphans cleared, "
                "%d released from orders that have left the floor",
                len(changed), len(emptied), len(orphaned), len(departed),
            )
        return {
            'corrected': len(changed),
            'emptied': len(emptied),
            'orphans_cleared': len(orphaned),
            'departed_released': len(departed),
            'bins_over_capacity': over_capacity,
        }

    # ── Admission ────────────────────────────────────────────────────────────

    @staticmethod
    @transaction.atomic
    def admit_orders(limit: Optional[int] = None, user=None) -> Dict[str, int]:
        """
        Fill whatever bin space is free with the oldest waiting orders.

        Runs after every pack and after each order sync, so a freed bin is
        refilled without anyone asking.

        Orders waiting on production are not admitted at all — see below.

        Orders that already hold picked stock go first: their goods are
        physically on the floor already, so leaving them without a bin is the
        one state that makes no sense. Everything else is oldest-first.

        An order that does not fit is skipped rather than halting the queue —
        a single 9-unit order waiting on space must not keep 100 one-unit
        orders off the floor. Skipping cannot starve it either: the queue is
        walked oldest-first, so it gets first refusal on every bin, including
        the next one to empty out completely.
        """
        BinService.ensure_pool()
        capacity = BinService.capacity()

        # An order waiting on a custom stamp or an engraving cannot be completed
        # for days. Keeping it off the floor is the whole point: it would
        # otherwise sit on a bin the rest of the queue needs.
        held_for_production = Order.objects.filter(
            items__shipment_batch=F('current_shipment'),
            items__production_jobs__stage__in=['waiting', 'in_progress'],
        ).values('id')

        waiting = Order.objects.filter(
            status__in=['open', 'picking'],
            ready_to_pack=False,
            current_bin__isnull=True,
        ).exclude(id__in=held_for_production).annotate(
            footprint=Sum(
                'items__qty_ordered',
                filter=Q(items__shipment_batch=F('current_shipment')),
            ),
            already_picked=Sum(
                'items__qty_picked',
                filter=Q(items__shipment_batch=F('current_shipment')),
            ),
        ).order_by('-already_picked', 'created_at', 'id')

        if limit:
            waiting = waiting[:limit]

        # Occupancy for the whole pool in one query, then packed in memory —
        # re-measuring every bin for every order turns admission into
        # thousands of round trips once the queue is long.
        bins = list(
            Bin.objects.select_for_update()
            .filter(kind=Bin.SHARED, is_active=True)
            .order_by('id')
        )
        used = dict(
            BinAssignment.objects.filter(
                released_at__isnull=True, bin__kind=Bin.SHARED
            ).values_list('bin_id').annotate(total=Sum('slots'))
        )
        free = {b.id: b.capacity - used.get(b.id, 0) for b in bins}

        admitted = skipped = blocked = 0

        for order in waiting:
            footprint = order.footprint or 0
            if footprint <= 0:
                skipped += 1          # nothing to pick; not a capacity problem
                continue

            if footprint > capacity:
                # Its own carton — never competes for the shared pool, so it is
                # never blocked by it
                target, _ = Bin.objects.get_or_create(
                    label=f"BOX-{order.number}",
                    defaults={'kind': Bin.CARTON, 'capacity': footprint},
                )
                if not target.is_active or target.capacity < footprint:
                    target.is_active = True
                    target.capacity = max(target.capacity, footprint)
                    target.save(update_fields=['is_active', 'capacity', 'updated_at'])
            else:
                # Tightest bin it still fits in, so small orders fill the gaps
                # left by earlier ones instead of each opening a fresh bin
                candidates = [b for b in bins if free[b.id] >= footprint]
                if not candidates:
                    blocked += 1
                    continue
                target = min(candidates, key=lambda b: free[b.id])
                free[target.id] -= footprint

            BinAssignment.objects.create(
                order=order,
                bin=target,
                slots=footprint,
                shipment_batch=order.current_shipment,
                assigned_by=user,
            )
            order.current_bin = target
            order.save(update_fields=['current_bin', 'updated_at'])
            admitted += 1

        if admitted or blocked:
            logger.info(
                "Bin admission: %d admitted, %d waiting on space, %d empty",
                admitted, blocked, skipped,
            )
        return {'admitted': admitted, 'blocked': blocked, 'skipped': skipped}

    # ── Reporting ────────────────────────────────────────────────────────────

    @staticmethod
    def get_bin_overview() -> List[Dict]:
        """Every active bin with what is sitting in it — the packer's map."""
        # Only the live assignments. Prefetching every row would drag in each
        # bin's whole history, which grows by an order per pack, for ever.
        bins = Bin.objects.filter(is_active=True).prefetch_related(
            Prefetch(
                'assignments',
                queryset=BinAssignment.objects.filter(
                    released_at__isnull=True
                ).select_related('order'),
                to_attr='active_assignments',
            )
        ).order_by('kind', 'id')

        overview = []
        for b in bins:
            active = b.active_assignments
            if b.kind == Bin.CARTON and not active:
                continue  # retired carton
            overview.append({
                'id': b.id,
                'label': b.label,
                'kind': b.kind,
                'capacity': b.capacity,
                'used': sum(a.slots for a in active),
                'free': max(0, b.capacity - sum(a.slots for a in active)),
                'orders': [
                    {
                        'order_id': a.order_id,
                        'order_number': a.order.number,
                        'customer_name': a.order.customer_name,
                        'slots': a.slots,
                        'status': a.order.status,
                        'ready_to_pack': a.order.ready_to_pack,
                    }
                    for a in active
                ],
            })
        return overview

    @staticmethod
    def get_stats() -> Dict[str, int]:
        shared = Bin.objects.filter(kind=Bin.SHARED, is_active=True)
        total_capacity = sum(b.capacity for b in shared)
        used = BinAssignment.objects.filter(
            released_at__isnull=True, bin__kind=Bin.SHARED
        ).aggregate(total=Sum('slots'))['total'] or 0

        return {
            'shared_bins': shared.count(),
            'capacity_units': total_capacity,
            'used_units': used,
            'free_units': max(0, total_capacity - used),
            'orders_on_floor': Order.objects.filter(current_bin__isnull=False).count(),
            'orders_waiting': Order.objects.filter(
                status__in=['open', 'picking'],
                ready_to_pack=False,
                current_bin__isnull=True,
            ).count(),
            'cartons_open': Bin.objects.filter(kind=Bin.CARTON, is_active=True).count(),
        }
