import requests
import logging
from django.db import transaction
from django.utils import timezone
from typing import Dict, List, Any, Tuple
from .picking_key import redact
from ..models import Product, Order, OrderItem, APIConfiguration, SyncLog

logger = logging.getLogger(__name__)


class OrderImportService:
    """
    Service to import orders from external API
    Parses nested JSON structure: categories → subcategories → items → orders
    """
    
    def __init__(self, triggered_by=None):
        self.triggered_by = triggered_by
        self.sync_log = None
        # Running per-(order, product) totals for the sync in progress, see
        # _upsert_order_item
        self.line_state = {}
        self.stats = {
            'orders_fetched': 0,
            'orders_created': 0,
            'orders_updated': 0,
            'products_created': 0,
            'products_updated': 0,
            'order_items_created': 0,
            'order_items_updated': 0,
            'errors': [],
        }
    
    def sync_orders(self) -> Tuple[bool, str, Dict[str, int]]:
        """
        Main method to sync orders from external API
        Returns: (success: bool, message: str, stats: dict)
        """
        # Create sync log
        self.sync_log = SyncLog.objects.create(
            triggered_by=self.triggered_by,
            status='in_progress'
        )
        
        try:
            # Get API configuration
            config = APIConfiguration.get_config()
            api_url = config.api_base_url
            
            # Redacted: the code at the end of this address can now cancel
            # orders and refund cards, and this line ran every ten minutes.
            logger.info(f"Starting order sync from {redact(api_url)}")
            
            # Fetch data from external API
            response = requests.get(api_url, timeout=120)
            response.raise_for_status()
            data = response.json()
            
            # Validate response structure
            if not data.get('success', False):
                raise ValueError("API response indicates failure")
            
            # Parse and import orders
            self._parse_and_import(data)
            
            # Update sync log
            self.sync_log.status = 'success'
            self.sync_log.completed_at = timezone.now()
            self.sync_log.orders_fetched = self.stats['orders_fetched']
            self.sync_log.orders_created = self.stats['orders_created']
            self.sync_log.orders_updated = self.stats['orders_updated']
            self.sync_log.products_created = self.stats['products_created']
            self.sync_log.products_updated = self.stats['products_updated']
            self.sync_log.detailed_errors = self.stats.get('errors', [])
            self.sync_log.save()
            
            # Update API configuration
            config.last_sync_at = timezone.now()
            config.last_sync_status = 'success'
            
            # Build message with auto-packed info if applicable
            message_parts = [f"Synced {self.stats['orders_fetched']} orders"]
            if self.stats.get('orders_auto_packed', 0) > 0:
                message_parts.append(f"{self.stats['orders_auto_packed']} auto-packed")
            
            config.last_sync_message = ", ".join(message_parts)
            config.save()
            
            message = f"Sync completed successfully. Orders: {self.stats['orders_created']} created, {self.stats['orders_updated']} updated"
            if self.stats.get('orders_auto_packed', 0) > 0:
                message += f", {self.stats['orders_auto_packed']} auto-packed (no longer open on website)"
            logger.info(message)
            
            return True, message, self.stats
            
        except requests.RequestException as e:
            # requests puts the full URL in its exception text, and this
            # message is stored on APIConfiguration and SyncLog - both of
            # which are served to the admin screen.
            error_msg = f"API request failed: {redact(str(e))}"
            logger.error(error_msg)
            self._handle_sync_error(error_msg)
            return False, error_msg, self.stats
            
        except Exception as e:
            error_msg = f"Sync failed: {str(e)}"
            logger.error(error_msg, exc_info=True)
            self._handle_sync_error(error_msg)
            return False, error_msg, self.stats
    
    def _handle_sync_error(self, error_msg: str):
        """Handle sync error by updating logs and configuration"""
        if self.sync_log:
            self.sync_log.status = 'error'
            self.sync_log.completed_at = timezone.now()
            self.sync_log.error_message = error_msg
            self.sync_log.save()
        
        config = APIConfiguration.get_config()
        config.last_sync_status = 'error'
        config.last_sync_message = error_msg
        config.save()
    
    @transaction.atomic
    def _parse_and_import(self, data: Dict[str, Any]):
        """
        Parse nested JSON structure and import to database
        Structure: categories → subcategories → items → orders
        
        Also marks orders as packed if they're no longer in the API response
        """
        items_by_category = data.get('items_by_category', [])
        
        # Track all order IDs we've seen in this sync
        synced_order_ids = set()

        # Quantities accumulate across the feed lines of a single sync, so this
        # has to start empty or a second sync would add to the first one's totals
        self.line_state = {}
        
        for category in items_by_category:
            category_name = category.get('category_name', 'Uncategorized')
            subcategories = category.get('subcategories', [])
            
            for subcategory in subcategories:
                subcategory_name = subcategory.get('subcategory_name', '')
                items = subcategory.get('items', [])
                
                for item in items:
                    try:
                        # Process product/item
                        product = self._upsert_product(item, category_name, subcategory_name)
                        
                        # Process orders for this item
                        orders_data = item.get('orders', [])
                        self._validate_item_quantity(item, orders_data)
                        for order_data in orders_data:
                            try:
                                order = self._upsert_order(order_data)
                                synced_order_ids.add(order.external_order_id)
                                
                                # Create/update order item
                                self._upsert_order_item(
                                    order=order,
                                    product=product,
                                    item=item,
                                    quantity=order_data.get('quantity', 1),
                                    book_binding_detail=order_data.get('book_binding_detail')
                                )
                            except Exception as e:
                                error_msg = f"Failed to process order {order_data.get('order_id')}: {str(e)}"
                                logger.error(error_msg)
                                self.stats['errors'].append(error_msg)
                    except Exception as e:
                        error_msg = f"Failed to process product {item.get('sku', 'UNKNOWN')}: {str(e)}"
                        logger.error(error_msg)
                        self.stats['errors'].append(error_msg)
        
        # Update orders_fetched to be accurate count of unique orders
        self.stats['orders_fetched'] = len(synced_order_ids)
        logger.info(f"Parsed {len(synced_order_ids)} unique orders from API")
        logger.info(f"Stats: Created {self.stats['orders_created']} orders, Updated {self.stats['orders_updated']} orders")
        logger.info(f"Stats: Created {self.stats['order_items_created']} order items, Updated {self.stats['order_items_updated']} order items")
        if self.stats['errors']:
            logger.warning(f"Encountered {len(self.stats['errors'])} errors during sync")
        
        # Auto-mark orders as packed if they're no longer in the API response
        # This ensures pick list only shows currently open orders from the website.
        # Kiosk-imported orders (prefix "KIOSK-") and staff-cart orders (prefix
        # "STAFF-") are pushed in by the scraper service and never appear in the
        # external API response, so they must be excluded from this sweep.
        orders_to_pack = Order.objects.filter(
            status__in=['open', 'picking', 'ready_to_pack']
        ).exclude(
            external_order_id__in=synced_order_ids
        ).exclude(
            external_order_id__startswith='KIOSK-'
        ).exclude(
            external_order_id__startswith='STAFF-'
        )
        
        from .bin_service import BinService

        packed_count = 0
        bins_freed = 0
        nothing_to_ship = 0
        for order in orders_to_pack:
            order.status = 'packed'
            order.packed_at = timezone.now()
            order.ready_to_pack = False
            # The feed drops an order whether it shipped, was delivered, picked
            # up, cancelled or refunded. We cannot tell which from the feed, so
            # record that this was the website's doing and not a packer's -
            # ShipStation resolves the real outcome on its next pass.
            order.auto_closed = True
            # Nothing was ever picked for it, so nothing shipped from here.
            # Flagged rather than presented as a packed parcel.
            order.nothing_to_ship = order.units_to_ship == 0
            if order.nothing_to_ship:
                nothing_to_ship += 1
            order.save(update_fields=[
                'status', 'packed_at', 'ready_to_pack',
                'auto_closed', 'nothing_to_ship', 'updated_at',
            ])

            # An order fulfilled on the website leaves the floor exactly as one
            # packed by hand does. Without this its bin stays reserved for ever
            # and the pool silently shrinks with every sync.
            if BinService.release(order, reason='auto-packed by sync'):
                bins_freed += 1

            packed_count += 1
            logger.info(f"Auto-closed order {order.number} (not in latest API response)")

        if packed_count > 0:
            logger.info(
                f"Auto-packed {packed_count} orders that are no longer open on website "
                f"({bins_freed} bin reservation(s) freed)"
            )
        
        self.stats['orders_auto_packed'] = packed_count
    
    def _validate_item_quantity(self, item: Dict[str, Any], orders_data: List[Dict[str, Any]]):
        """
        Cross-check an item's order lines against the total the feed reports.

        The feed carries its own per-item total, so a disagreement means the
        payload shape changed and the quantities we are about to import can no
        longer be trusted. Surface it on the sync log rather than silently
        picking the wrong amount.
        """
        expected = item.get('total_quantity_needed')
        if expected is None:
            return

        actual = sum(order_data.get('quantity', 1) or 0 for order_data in orders_data)
        if actual != expected:
            error_msg = (
                f"Quantity mismatch for SKU {item.get('sku', 'UNKNOWN')}: "
                f"order lines total {actual} but feed reports "
                f"total_quantity_needed {expected}"
            )
            logger.warning(error_msg)
            self.stats['errors'].append(error_msg)

    def _upsert_product(self, item: Dict[str, Any], category: str, subcategory: str) -> Product:
        """Create or update product"""
        # Handle SKU - can be int, string, or missing
        raw_sku = item.get('sku')
        
        if raw_sku is None or raw_sku == '':
            # Generate a SKU from title if missing
            title = item.get('title', 'Unknown')
            sku = f"NO_SKU_{title[:20].replace(' ', '_').upper()}"
            logger.warning(f"Item missing SKU, generated: {sku} for '{title}'")
        else:
            sku = str(raw_sku).strip()
        
        if not sku:
            raise ValueError("Product SKU is required and could not be generated")
        
        product, created = Product.objects.update_or_create(
            sku=sku,
            defaults={
                'title': item.get('title', ''),
                'category': category,
                'subcategory': subcategory,
                'vendor_name': item.get('vendor_name', ''),
                'variation_details': item.get('variation_details', ''),
                'image_url': item.get('image_url'),
                'price': item.get('price'),
                'weight': str(item.get('weight', '')),
                'item_type': item.get('item_type', 'product'),
                'store_quantity_available': item.get('store_quantity_available', 0),
                'book_binding': bool(item.get('book_binding', False)),
            }
        )
        
        if created:
            self.stats['products_created'] += 1
            logger.debug(f"Created product: {sku}")
        else:
            self.stats['products_updated'] += 1
            logger.debug(f"Updated product: {sku}")
        
        return product
    
    def _upsert_order(self, order_data: Dict[str, Any]) -> Order:
        """Create or update order"""
        order_id = str(order_data.get('order_id', ''))
        customer_name = order_data.get('customer_name', 'Unknown')
        
        if not order_id:
            raise ValueError("Order ID is required")
        
        # Check if order exists
        order, created = Order.objects.get_or_create(
            external_order_id=order_id,
            defaults={
                'number': order_id,  # Use order_id as number if not provided separately
                'customer_name': customer_name,
                'status': 'open',
            }
        )
        
        if created:
            self.stats['orders_created'] += 1
            logger.debug(f"Created order: {order_id} for {customer_name}")
        else:
            # Only update if order is still open (not packed yet)
            if order.status in ['open', 'picking']:
                order.customer_name = customer_name
                order.save(update_fields=['customer_name', 'updated_at'])
                self.stats['orders_updated'] += 1
            logger.debug(f"Found existing order: {order_id}")
        
        return order
    
    def _upsert_order_item(self, order: Order, product: Product, item: Dict[str, Any],
                           quantity: int, book_binding_detail: Any = None):
        """Create or update order item"""
        # book_binding_detail is null on lines that need no binding, so its
        # presence is what marks this particular line as a binding job
        detail = str(book_binding_detail).strip() if book_binding_detail else ''

        # One website order can carry several lines for the same SKU - an order
        # for 18 copies arrives as 18 lines of quantity 1 - but an order item is
        # unique per (order, product). So each line adds to what earlier lines in
        # this same sync already contributed; overwriting would keep only the
        # last line and send the picker out for 1 unit instead of 18.
        line_key = (order.pk, product.pk)
        state = self.line_state.setdefault(line_key, {'quantity': 0, 'detail': ''})
        state['quantity'] += quantity
        # Binding is decided per line, so the item needs binding if any line asks
        state['detail'] = state['detail'] or detail

        quantity = state['quantity']
        detail = state['detail']
        needs_binding = bool(detail)

        # Check if this order item already exists
        order_item, created = OrderItem.objects.get_or_create(
            order=order,
            product=product,
            defaults={
                'sku': product.sku,
                'title': item.get('title', product.title),
                'category': product.category,
                'image_url': item.get('image_url', product.image_url),
                'qty_ordered': quantity,
                'qty_picked': 0,
                'qty_short': 0,
                'book_binding': needs_binding,
                'book_binding_detail': detail,
            }
        )

        if created:
            self.stats['order_items_created'] += 1
            logger.debug(f"Created order item: {order.number} - {product.sku} x{quantity}")
        else:
            # Update quantity if different (but preserve picked/short quantities)
            changed = []
            if order_item.qty_ordered != quantity:
                order_item.qty_ordered = quantity
                changed.append('qty_ordered')

            # Binding instructions can be added or withdrawn after the order is
            # placed, so keep them in step with the feed on every sync
            if order_item.book_binding != needs_binding:
                order_item.book_binding = needs_binding
                changed.append('book_binding')
            if order_item.book_binding_detail != detail:
                order_item.book_binding_detail = detail
                changed.append('book_binding_detail')

            if changed:
                order_item.save(update_fields=changed + ['updated_at'])
                self.stats['order_items_updated'] += 1
                logger.debug(f"Updated order item ({', '.join(changed)}): {order.number} - {product.sku}")
