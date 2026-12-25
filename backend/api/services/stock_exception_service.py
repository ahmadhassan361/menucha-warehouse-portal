import logging
from django.db import transaction
from django.db.models import F
from typing import Dict, List, Tuple
from ..models import OrderItem, StockException, StockExceptionEvent, Order

logger = logging.getLogger(__name__)


class StockExceptionService:
    """
    Service to handle stock exceptions (out-of-stock / shortage tracking)
    """
    
    @staticmethod
    @transaction.atomic
    def mark_not_in_stock(
        sku: str,
        allocations: List[Dict[str, int]],
        user,
        notes: str = ''
    ) -> Tuple[bool, str, List[int]]:
        """
        Mark items as not in stock for specific orders
        
        Args:
            sku: The SKU that is out of stock
            allocations: List of dicts with 'order_id' and 'qty_short'
            user: User reporting the shortage
            notes: Optional notes
            
        Returns:
            (success: bool, message: str, affected_order_ids: List[int])
        """
        if not allocations:
            return False, "No allocations provided", []
        
        affected_order_ids = []
        total_qty_short = 0
        order_numbers = []
        
        # Process each allocation
        for allocation in allocations:
            order_id = allocation.get('order_id')
            qty_short = allocation.get('qty_short', 0)
            
            if qty_short <= 0:
                continue
            
            try:
                # Find the order item
                order_item = OrderItem.objects.select_related('order', 'product').get(
                    order_id=order_id,
                    sku=sku
                )
                
                # Check if we can mark this quantity as short
                if order_item.qty_remaining < qty_short:
                    logger.warning(
                        f"Cannot mark {qty_short} units as short for order {order_item.order.number}. "
                        f"Only {order_item.qty_remaining} units remaining."
                    )
                    continue
                
                # Update qty_short
                order_item.qty_short = F('qty_short') + qty_short
                order_item.save(update_fields=['qty_short', 'updated_at'])
                
                # Refresh to get updated value
                order_item.refresh_from_db()
                
                # Track order
                if order_item.order_id not in affected_order_ids:
                    affected_order_ids.append(order_item.order_id)
                    order_numbers.append(order_item.order.number)
                
                total_qty_short += qty_short
                
                logger.info(
                    f"Marked {qty_short}x {sku} as not in stock for order {order_item.order.number} "
                    f"by {user.username}"
                )
                
            except OrderItem.DoesNotExist:
                logger.error(f"Order item not found: order_id={order_id}, sku={sku}")
                continue
        
        if total_qty_short == 0:
            return False, "No items were marked as not in stock", []
        
        # Create stock exception record
        try:
            # Get product info
            order_item = OrderItem.objects.filter(sku=sku).select_related('product').first()
            product_title = order_item.title if order_item else sku
            category = order_item.category if order_item else 'Unknown'
            
            stock_exception = StockException.objects.create(
                sku=sku,
                product_title=product_title,
                category=category,
                qty_short=total_qty_short,
                order_numbers=order_numbers,
                reported_by=user,
                notes=notes
            )
            
            logger.info(f"Created stock exception: {stock_exception}")

            StockExceptionService._log(
                stock_exception, user, StockExceptionEvent.MARKED_SHORT,
                qty=total_qty_short,
                detail=f"across {len(order_numbers)} order(s)",
            )

        except Exception as e:
            logger.error(f"Failed to create stock exception: {str(e)}")
        
        # NOTE: Orders with shortages should NOT be automatically marked as ready to pack
        # They will only appear in ready-to-pack once ALL items are fully picked (no shortages)
        
        message = f"Marked {total_qty_short}x {sku} as not in stock across {len(order_numbers)} order(s)"
        
        return True, message, affected_order_ids
    
    @staticmethod
    def _log(exception, user, action: str, qty: int = None, detail: str = ''):
        """Record one thing that happened to a shortage. Never raises."""
        try:
            StockExceptionEvent.objects.create(
                exception=exception, action=action, qty=qty,
                detail=detail[:255], user=user if user and user.is_authenticated else None,
            )
        except Exception as exc:  # noqa: BLE001 - an audit write must never
            # break the operation it is recording
            logger.warning(f"Could not log stock exception event: {exc}")

    @staticmethod
    @transaction.atomic
    def dismiss_exception(exception_id: int, user, reason: str = '') -> Tuple[bool, str]:
        """
        Write a shortage off as no longer needed.

        Along with the stock arriving, this is the only thing that takes an
        item off the Out of Stock list. Releasing an order to ship without the
        item deliberately does not, because the item is still owed to someone.
        """
        try:
            exception = StockException.objects.get(id=exception_id)
        except StockException.DoesNotExist:
            return False, f"Stock exception {exception_id} not found"

        if exception.dismissed:
            return True, f"{exception.sku} was already written off"

        from django.utils import timezone as tz
        exception.dismissed = True
        exception.dismissed_at = tz.now()
        exception.dismissed_by = user if user and user.is_authenticated else None
        if reason:
            exception.notes = f"{exception.notes}\nWritten off: {reason}".strip()
        exception.save(update_fields=[
            'dismissed', 'dismissed_at', 'dismissed_by', 'notes',
        ])
        StockExceptionService._log(exception, user, StockExceptionEvent.DISMISSED, detail=reason)
        logger.info(f"Stock exception {exception_id} ({exception.sku}) written off by {user}")
        return True, f"{exception.sku} removed from the shortage list"

    @staticmethod
    @transaction.atomic
    def reopen_exception(exception_id: int, user) -> Tuple[bool, str]:
        """Put a written-off shortage back on the list."""
        try:
            exception = StockException.objects.get(id=exception_id)
        except StockException.DoesNotExist:
            return False, f"Stock exception {exception_id} not found"

        if not exception.dismissed:
            return True, f"{exception.sku} is already on the list"

        exception.dismissed = False
        exception.dismissed_at = None
        exception.dismissed_by = None
        exception.save(update_fields=['dismissed', 'dismissed_at', 'dismissed_by'])
        StockExceptionService._log(exception, user, StockExceptionEvent.REOPENED)
        return True, f"{exception.sku} is back on the shortage list"

    @staticmethod
    def get_stock_exceptions(resolved: bool = None, from_date=None, to_date=None) -> List[StockException]:
        """
        Get stock exceptions with optional filters
        
        Args:
            resolved: Filter by resolved status (None = all, True = resolved, False = unresolved)
            from_date: Filter exceptions from this date
            to_date: Filter exceptions to this date
            
        Returns:
            List of StockException objects
        """
        # Releasing an order to ship without an item does NOT mean the item
        # stopped being needed, so na_cancel is deliberately not filtered here
        # any more. A shortage leaves this list only when the stock arrives
        # (resolved) or someone writes it off (dismissed).
        queryset = StockException.objects.filter(dismissed=False).all()
        
        if resolved is not None:
            queryset = queryset.filter(resolved=resolved)
        
        if from_date:
            queryset = queryset.filter(timestamp__gte=from_date)
        
        if to_date:
            queryset = queryset.filter(timestamp__lte=to_date)
        
        return queryset.order_by('-timestamp')
    
    @staticmethod
    @transaction.atomic
    def resolve_exception(exception_id: int, user, qty_received: int = None) -> Tuple[bool, str]:
        """
        Record stock arriving back and put those units back on the pick list.

        `qty_received` allows a partial delivery: order 5, 2 turn up, and the
        shortage stays open for the remaining 3 rather than being written off
        as fully handled. Omitting it means the whole shortage arrived, which
        is the old all-or-nothing behaviour.

        Units are released oldest order first, so the customer who has waited
        longest is served first.

        Args:
            exception_id: ID of the stock exception
            user: User recording the delivery
            qty_received: Units that arrived; None means "all of them"

        Returns:
            (success: bool, message: str)
        """
        try:
            exception = StockException.objects.select_for_update().get(id=exception_id)

            sku = exception.sku
            order_numbers = exception.order_numbers

            outstanding = exception.qty_outstanding
            if outstanding <= 0:
                return False, "This shortage has already been fully received"

            if qty_received is None:
                qty_received = outstanding
            try:
                qty_received = int(qty_received)
            except (TypeError, ValueError):
                return False, "Quantity received must be a whole number"
            if qty_received <= 0:
                return False, "Quantity received must be at least 1"
            if qty_received > outstanding:
                return False, (
                    f"Only {outstanding} unit(s) are outstanding on this shortage, "
                    f"but {qty_received} were entered"
                )

            # Oldest order first: whoever has waited longest gets served first.
            affected_items = OrderItem.objects.filter(
                sku=sku,
                order__number__in=order_numbers,
                order__status__in=['open', 'picking', 'ready_to_pack'],
                qty_short__gt=0,
            ).select_related('order').order_by('order__created_at', 'order_id')

            remaining = qty_received
            items_updated = 0
            items_skipped = 0
            orders_to_revert = set()
            # Collected as we go: the queryset filters on qty_short > 0, so it
            # matches nothing once the loop has reduced it
            orders_touched = set()
            skipped_batches = []

            for item in affected_items:
                if remaining <= 0:
                    break

                # An item in a batch that already shipped cannot be restored
                if item.order.total_shipments > 1 and item.order.current_shipment > item.shipment_batch:
                    items_skipped += 1
                    skipped_batches.append({
                        'order': item.order.number,
                        'batch': item.shipment_batch,
                        'current_batch': item.order.current_shipment,
                    })
                    logger.warning(
                        f"Cannot restore SKU {sku} for order {item.order.number} - "
                        f"item is in batch {item.shipment_batch} which is already packed "
                        f"(order currently on batch {item.order.current_shipment})"
                    )
                    continue

                give = min(item.qty_short, remaining)
                item.qty_short -= give
                item.save(update_fields=['qty_short', 'updated_at'])
                remaining -= give
                items_updated += 1
                orders_touched.add(item.order)

                # Back in stock means it has to be picked again, so an order
                # already sitting in ready-to-pack has to return to picking.
                if item.order.status == 'ready_to_pack' or item.order.ready_to_pack:
                    orders_to_revert.add(item.order)

                logger.info(
                    f"Released {give}x {sku} back to order {item.order.number} "
                    f"({item.qty_short} still short)"
                )

            applied = qty_received - remaining

            if applied == 0:
                if items_skipped:
                    message = "Cannot restore items - they belong to already-packed batches"
                    for skip in skipped_batches:
                        message += (
                            f"\nOrder {skip['order']}: Batch {skip['batch']} is already packed "
                            f"(currently on batch {skip['current_batch']})"
                        )
                    return False, message
                return False, "No open order lines are waiting for this item any more"

            for order in orders_to_revert:
                order.status = 'picking'
                order.ready_to_pack = False
                order.save(update_fields=['status', 'ready_to_pack', 'updated_at'])
                logger.info(
                    f"Reverted order {order.number} from ready_to_pack back to picking "
                    f"because SKU {sku} is back in stock"
                )

            # Units just came back onto these orders, so what their bins have
            # to hold has grown. Orders with no bin may now be placeable too.
            from .bin_service import BinService
            for order in orders_touched:
                BinService.resync_slots(order)
            BinService.admit_orders(user=user)

            exception.qty_received += applied
            fully_received = exception.qty_outstanding <= 0
            exception.resolved = fully_received
            note = (
                f"{user.username} recorded {applied} unit(s) received "
                f"({exception.qty_received}/{exception.qty_short})"
            )
            exception.notes = f"{exception.notes}\n{note}".strip()
            exception.save(update_fields=['qty_received', 'resolved', 'notes'])

            StockExceptionService._log(
                exception, user,
                'received' if not fully_received else 'resolved',
                qty=applied,
                detail=f"{exception.qty_received}/{exception.qty_short} received",
            )

            logger.info(
                f"Stock exception {exception_id} ({sku}): {applied} received, "
                f"{exception.qty_outstanding} still outstanding, "
                f"{len(orders_to_revert)} orders reverted to picking, "
                f"{items_skipped} items skipped"
            )

            if fully_received:
                message = f"All {applied} unit(s) received - shortage closed"
            else:
                message = (
                    f"{applied} unit(s) received - {exception.qty_outstanding} "
                    f"still outstanding, shortage stays open"
                )
            if orders_to_revert:
                message += f". {len(orders_to_revert)} order(s) moved back to picking"
            if items_skipped:
                message += f"\nWarning: {items_skipped} item(s) could not be restored (already-packed batches)"

            return True, message

        except StockException.DoesNotExist:
            return False, f"Stock exception {exception_id} not found"
        except Exception as e:
            logger.error(f"Error resolving stock exception {exception_id}: {str(e)}", exc_info=True)
            return False, f"Error resolving exception: {str(e)}"

    
    LIVE_ORDER_STATUSES = ('open', 'picking', 'ready_to_pack')

    @staticmethod
    @transaction.atomic
    def close_finished_orders(dry_run: bool = False) -> Dict:
        """
        Drop finished orders out of open shortages, and close shortages whose
        orders have all finished.

        An order that has shipped, been packed or been cancelled no longer
        needs the stock. Left in place its order number keeps the shortage
        alive, so the list overstates what to reorder and staff keep chasing
        items for customers who are not waiting for them.
        """
        result = {'exceptions_checked': 0, 'refs_removed': 0,
                  'exceptions_closed': 0, 'dry_run': dry_run, 'closed': []}

        open_exceptions = StockException.objects.filter(dismissed=False, resolved=False)
        result['exceptions_checked'] = open_exceptions.count()
        if not result['exceptions_checked']:
            return result

        # One query for every order number mentioned anywhere
        all_numbers = set()
        for exc in open_exceptions:
            all_numbers.update(str(n) for n in (exc.order_numbers or []))
        if not all_numbers:
            return result

        live = set(
            Order.objects.filter(
                number__in=all_numbers,
                status__in=StockExceptionService.LIVE_ORDER_STATUSES,
            ).values_list('number', flat=True)
        )

        for exc in open_exceptions:
            numbers = [str(n) for n in (exc.order_numbers or [])]
            still_live = [n for n in numbers if n in live]
            if len(still_live) == len(numbers):
                continue

            removed = len(numbers) - len(still_live)
            result['refs_removed'] += removed

            if dry_run:
                if not still_live:
                    result['exceptions_closed'] += 1
                    result['closed'].append(exc.sku)
                continue

            if still_live:
                # Some orders still need it: keep the shortage, shrink it to
                # what is genuinely outstanding.
                exc.order_numbers = still_live
                exc.save(update_fields=['order_numbers'])
                StockExceptionService._log(
                    exc, None, StockExceptionEvent.DISMISSED,
                    qty=removed,
                    detail=f"{removed} finished order(s) removed from this shortage",
                )
            else:
                exc.dismissed = True
                from django.utils import timezone as tz
                exc.dismissed_at = tz.now()
                exc.notes = f"{exc.notes}\nClosed automatically - every order finished".strip()
                exc.save(update_fields=['dismissed', 'dismissed_at', 'notes'])
                StockExceptionService._log(
                    exc, None, StockExceptionEvent.DISMISSED,
                    detail='every order shipped, packed or cancelled',
                )
                result['exceptions_closed'] += 1
                result['closed'].append(exc.sku)

        if result['refs_removed'] or result['exceptions_closed']:
            logger.info(
                f"Shortage cleanup: {result['refs_removed']} finished order reference(s) "
                f"removed, {result['exceptions_closed']} shortage(s) closed"
            )
        return result

    @staticmethod
    def get_aggregated_exceptions() -> List[Dict]:
        """
        Get aggregated stock exceptions grouped by SKU
        Useful for reporting
        """
        exceptions = StockException.objects.filter(resolved=False)
        
        # Group by SKU
        sku_dict = {}
        for exc in exceptions:
            sku = exc.sku
            if sku not in sku_dict:
                sku_dict[sku] = {
                    'sku': sku,
                    'product_title': exc.product_title,
                    'category': exc.category,
                    'total_qty_short': 0,
                    'order_numbers': set(),
                    'exception_count': 0,
                }
            
            sku_dict[sku]['total_qty_short'] += exc.qty_short
            sku_dict[sku]['order_numbers'].update(exc.order_numbers)
            sku_dict[sku]['exception_count'] += 1
        
        # Convert sets to lists
        result = []
        for sku, data in sku_dict.items():
            data['order_numbers'] = sorted(list(data['order_numbers']))
            result.append(data)
        
        # Sort by total quantity short (descending)
        result.sort(key=lambda x: x['total_qty_short'], reverse=True)
        
        return result
