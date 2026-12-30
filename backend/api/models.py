from django.db import models
from django.contrib.auth.models import AbstractUser
from django.core.validators import MinValueValidator
from django.utils import timezone


class User(AbstractUser):
    """
    Custom User model with role-based permissions
    Roles: Staff, Admin, Superadmin
    """
    ROLE_CHOICES = [
        ('staff', 'Staff'),
        ('admin', 'Admin'),
        ('superadmin', 'Superadmin'),
    ]
    
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default='staff')
    phone = models.CharField(max_length=20, blank=True, null=True)
    
    class Meta:
        db_table = 'users'
        ordering = ['username']
    
    def __str__(self):
        return f"{self.username} ({self.get_role_display()})"


class Product(models.Model):
    """
    Product/Item master data
    """
    sku = models.CharField(max_length=100, unique=True, db_index=True)
    title = models.CharField(max_length=500)
    category = models.CharField(max_length=100, db_index=True)
    subcategory = models.CharField(max_length=100, blank=True)
    vendor_name = models.CharField(max_length=255, blank=True, null=True)
    variation_details = models.CharField(max_length=255, blank=True, null=True)
    image_url = models.URLField(max_length=1000, blank=True, null=True)
    price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    weight = models.CharField(max_length=50, blank=True)
    item_type = models.CharField(max_length=50, default='product')
    store_quantity_available = models.IntegerField(default=0)

    # Made to order rather than stocked — custom stamps, engraving, nameplates,
    # binding. These are never on a shelf, so offering them to a picker only
    # invites them being filed as out of stock.
    is_production_item = models.BooleanField(default=False, db_index=True)

    # Item-level flag from the external API: this product needs book binding
    book_binding = models.BooleanField(default=False, db_index=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'products'
        ordering = ['category', 'sku']
        indexes = [
            models.Index(fields=['sku']),
            models.Index(fields=['category']),
        ]
    
    def __str__(self):
        return f"{self.sku} - {self.title}"


class Order(models.Model):
    """
    Order header information
    """
    STATUS_CHOICES = [
        ('open', 'Open'),
        ('picking', 'Picking in Progress'),
        ('ready_to_pack', 'Ready to Pack'),
        ('packed', 'Packed'),
        ('shipped', 'Shipped'),
        ('cancelled', 'Cancelled'),
    ]
    
    external_order_id = models.CharField(max_length=100, unique=True, db_index=True)
    number = models.CharField(max_length=100, db_index=True)
    customer_name = models.CharField(max_length=255)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='open', db_index=True)
    ready_to_pack = models.BooleanField(default=False, db_index=True)

    # The bin holding this order's picked goods. Also what admits the order to
    # the pick list: an order without a bin has nowhere for its items to go, so
    # it is not offered to pickers.
    current_bin = models.ForeignKey(
        'Bin', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='current_orders', db_index=True,
    )

    packed_at = models.DateTimeField(null=True, blank=True)
    packed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='packed_orders')

    # ── Shipping (fed by ShipStation) ────────────────────────────────────────
    # ShipStation is the only place that knows an order physically left the
    # building: a label printed there is the shipment itself. The orders feed
    # from the website carries no status at all, so absence from that feed was
    # our only previous signal - and that depends on someone completing the
    # fulfilment step on the website, which is exactly the step that gets
    # missed. These fields record what ShipStation reported.
    shipped_at = models.DateTimeField(null=True, blank=True, db_index=True)
    # Blank when the order was marked shipped in ShipStation by hand rather
    # than by printing a label - that happens, so tracking is never required.
    tracking_number = models.CharField(max_length=100, blank=True, default='')
    carrier = models.CharField(max_length=50, blank=True, default='')

    # ── Cancellation ─────────────────────────────────────────────────────────
    # A customer cancelling never reached the warehouse before: the website
    # feed simply stops listing the order's lines, which looks identical to it
    # being fulfilled. So cancelled orders sat on the floor looking like live
    # work and pickers kept pulling stock for them.
    CANCELLED_MANUAL = 'manual'
    CANCELLED_SHIPSTATION = 'shipstation'
    CANCELLATION_SOURCES = [
        (CANCELLED_MANUAL, 'Cancelled in the warehouse'),
        (CANCELLED_SHIPSTATION, 'Cancelled in ShipStation'),
    ]
    cancelled_at = models.DateTimeField(null=True, blank=True, db_index=True)
    cancellation_source = models.CharField(
        max_length=20, choices=CANCELLATION_SOURCES, blank=True, default='',
    )

    # Set when an order is cancelled after stock was already picked for it.
    # Those goods are physically sitting in a bin and have to go back on the
    # shelf, so the order KEEPS its bin until somebody confirms that happened -
    # releasing it early would let the next order's stock mix in with it.
    restock_required = models.BooleanField(default=False, db_index=True)
    restock_done_at = models.DateTimeField(null=True, blank=True)
    restock_done_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='restocked_orders',
    )
    
    # Telling the website an order was cancelled. ShipStation is where the
    # cancelling happens, but until the website is told, the customer's order
    # stays open there and they can still be charged for it.
    WEBSITE_CANCEL_NOT_NEEDED = ''
    WEBSITE_CANCEL_PENDING = 'pending'
    WEBSITE_CANCEL_SENT = 'sent'
    WEBSITE_CANCEL_REFUSED = 'refused'
    WEBSITE_CANCEL_FAILED = 'failed'
    WEBSITE_CANCEL_STATES = [
        (WEBSITE_CANCEL_NOT_NEEDED, 'Not needed'),
        (WEBSITE_CANCEL_PENDING, 'Waiting to tell the website'),
        (WEBSITE_CANCEL_SENT, 'Cancelled on the website'),
        # 404 and 409: the website will never accept this one, so we stop
        # trying and put it in front of a person instead.
        (WEBSITE_CANCEL_REFUSED, 'Website refused - needs a person'),
        # 429/5xx/timeout: worth another go on the next sync.
        (WEBSITE_CANCEL_FAILED, 'Could not reach the website - will retry'),
    ]
    website_cancel_state = models.CharField(
        max_length=10, choices=WEBSITE_CANCEL_STATES,
        default=WEBSITE_CANCEL_NOT_NEEDED, blank=True, db_index=True,
    )
    website_cancel_at = models.DateTimeField(null=True, blank=True)
    website_cancel_attempts = models.IntegerField(default=0)
    # The reason text from a 409, shown to staff verbatim - it says things
    # like "order has a personalized item; cancel it in admin".
    website_cancel_detail = models.CharField(max_length=500, blank=True, default='')

    # True when the order was closed by the import sweep because it vanished
    # from the website feed, rather than by a packer pressing Packed. The feed
    # drops an order whether it shipped, was delivered, picked up, cancelled or
    # refunded, so 'packed' on one of these means only "the website is done
    # with it" - it is not a claim that anybody packed anything.
    auto_closed = models.BooleanField(default=False, db_index=True)

    # Every line on the order was written off with "Ship without", so there is
    # nothing left to send. Such an order must never reach Packed: a packer
    # would be handed an empty box to ship.
    nothing_to_ship = models.BooleanField(default=False, db_index=True)

    # Tags as they are set in ShipStation, e.g. EXPRESS, GIFT NOTE, LOCAL
    # DELIVERY. Stored as [{"id": int, "name": str, "color": "#RRGGBB"}] so the
    # warehouse screens can show any of them without another API round trip,
    # and so a tag that is renamed in ShipStation still reads correctly here.
    shipstation_tags = models.JSONField(default=list, blank=True)

    # Denormalised from the tags above: this order was paid for fast shipping
    # and should be picked and packed ahead of the queue. Kept as its own
    # column so the pick list can filter and sort on it in the database.
    is_express = models.BooleanField(default=False, db_index=True)

    # Customer communication fields
    customer_message = models.TextField(blank=True, default='')
    email_sent = models.BooleanField(default=False)
    
    # Shipment splitting fields
    total_shipments = models.IntegerField(default=1, validators=[MinValueValidator(1)])
    current_shipment = models.IntegerField(default=1, validators=[MinValueValidator(1)])
    
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'orders'
        ordering = ['created_at']  # FIFO: oldest first
        indexes = [
            models.Index(fields=['external_order_id']),
            models.Index(fields=['status']),
            models.Index(fields=['ready_to_pack']),
            models.Index(fields=['created_at']),
            models.Index(fields=['shipped_at']),
            models.Index(fields=['cancelled_at']),
            models.Index(fields=['restock_required']),
        ]
    
    def __str__(self):
        return f"Order #{self.number} - {self.customer_name}"
    
    @property
    def units_to_ship(self) -> int:
        """Units actually going in the box for the current shipment batch."""
        return sum(
            item.qty_picked
            for item in self.items.filter(shipment_batch=self.current_shipment)
        )

    def check_ready_to_pack(self):
        """
        Check if all items in CURRENT SHIPMENT BATCH are fully picked or have cancelled out-of-stock
        Returns True if ready to pack current shipment
        
        Logic:
        - Only checks items in current_shipment batch
        - Items fully picked (qty_picked == qty_ordered) are complete
        - Items with shortage (qty_short > 0) are complete IF the shortage has na_cancel=True
        - Items with remaining qty (qty_remaining > 0) are NOT complete
        - Items with qty_in_production > 0 are NOT complete — they are still being made
        """
        # Only check items in the current shipment batch
        items = self.items.filter(shipment_batch=self.current_shipment)
        
        if not items.exists():
            return False
        
        for item in items:
            # Anything still being made holds the order back, whatever else is
            # done. qty_remaining nets production out, so this has to be
            # checked first or a wholly in-production line reads as complete.
            if item.qty_in_production > 0:
                return False

            # If item is fully picked, it's complete
            if item.qty_picked == item.qty_ordered:
                continue
            
            # If item has remaining qty that's not picked or short, it's not complete
            if item.qty_remaining > 0:
                return False
            
            # If item has shortage, check if it's cancelled
            if item.qty_short > 0:
                # Check if there's a cancelled stock exception for this SKU in this order
                # Get all cancelled exceptions for this SKU
                cancelled_exceptions = StockException.objects.filter(
                    sku=item.sku,
                    na_cancel=True
                )
                
                # Check if any exception includes this order number
                has_cancelled_exception = any(
                    self.number in exc.order_numbers 
                    for exc in cancelled_exceptions
                )
                
                if not has_cancelled_exception:
                    # Shortage exists but not cancelled, order is NOT ready
                    return False

        # Every line is "settled", but settled by a write-off ships nothing.
        # An order where nothing at all will go in the box must not be handed
        # to a packer - there is no parcel to make.
        if not any(item.qty_picked > 0 for item in items):
            return False

        return True
    
    def mark_as_ready(self):
        """Mark order as ready to pack"""
        self.ready_to_pack = True
        self.status = 'ready_to_pack'
        self.save(update_fields=['ready_to_pack', 'status', 'updated_at'])


class OrderItem(models.Model):
    """
    Line items within an order
    """
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='order_items')
    
    sku = models.CharField(max_length=100, db_index=True)
    title = models.CharField(max_length=500)
    category = models.CharField(max_length=100)
    image_url = models.URLField(max_length=1000, blank=True, null=True)
    
    qty_ordered = models.IntegerField(validators=[MinValueValidator(1)])
    qty_picked = models.IntegerField(default=0, validators=[MinValueValidator(0)])
    qty_short = models.IntegerField(default=0, validators=[MinValueValidator(0)])
    # Units being made rather than picked. Not a shortage: the goods are coming.
    qty_in_production = models.IntegerField(default=0, validators=[MinValueValidator(0)])
    # Set when a person marked this line special by hand, rather than the
    # title/category rules catching it. Detection misses things, and a missed
    # special item gets picked as ordinary stock and then cancelled.
    manually_marked_special = models.BooleanField(default=False, db_index=True)

    # Book binding is decided per order line, not per product: the same SKU can
    # be ordered by one customer with binding and by another without. The
    # external API sends the instruction (e.g. "1 of 1 copies") on the order
    # line, and it is absent when that line needs no binding.
    book_binding = models.BooleanField(default=False, db_index=True)
    book_binding_detail = models.CharField(max_length=255, blank=True, default='')


    # Shipment batch assignment (1, 2, 3, etc.)
    shipment_batch = models.IntegerField(default=1, validators=[MinValueValidator(1)])
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'order_items'
        ordering = ['order__created_at', 'id']
        indexes = [
            models.Index(fields=['sku']),
            models.Index(fields=['order', 'sku']),
        ]
        unique_together = ['order', 'product']
    
    def __str__(self):
        return f"{self.order.number} - {self.sku} (x{self.qty_ordered})"
    
    @property
    def qty_remaining(self):
        """Calculate remaining quantity to pick"""
        return max(0, self.qty_ordered - self.qty_picked - self.qty_short - self.qty_in_production)
    
    @property
    def is_complete(self):
        """Check if this item is fully picked or accounted for"""
        return self.qty_picked + self.qty_short >= self.qty_ordered


class PickEvent(models.Model):
    """
    Audit log for pick actions
    """
    order_item = models.ForeignKey(OrderItem, on_delete=models.CASCADE, related_name='pick_events')
    qty = models.IntegerField(validators=[MinValueValidator(1)])
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='pick_events')
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)
    notes = models.TextField(blank=True)
    
    class Meta:
        db_table = 'pick_events'
        ordering = ['-timestamp']
        indexes = [
            models.Index(fields=['timestamp']),
            models.Index(fields=['order_item']),
        ]
    
    def __str__(self):
        return f"{self.user.username if self.user else 'Unknown'} picked {self.qty}x {self.order_item.sku} at {self.timestamp}"


class StockException(models.Model):
    """
    Out-of-stock / shortage tracking
    """
    sku = models.CharField(max_length=100, db_index=True)
    product_title = models.CharField(max_length=500)
    category = models.CharField(max_length=100)
    qty_short = models.IntegerField(validators=[MinValueValidator(1)])
    order_numbers = models.JSONField(default=list)  # List of order numbers affected
    
    reported_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='stock_exceptions')
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)
    # Set when the stock actually arrived. Partial receipts reduce qty_short
    # instead, so an exception only resolves once every unit is accounted for.
    resolved = models.BooleanField(default=False)
    ordered_from_company = models.BooleanField(default=False)  # Track if item ordered from supplier

    # "The order may ship without this item." Releases the ORDER only - it does
    # NOT mean the item is no longer wanted, and it no longer hides the item
    # from the shortage list. Conflating those two was why short items vanished
    # before anyone ordered them.
    na_cancel = models.BooleanField(default=False)

    # "This item is no longer needed at all." The only thing besides receiving
    # the stock that takes a shortage off the list.
    dismissed = models.BooleanField(default=False, db_index=True)
    dismissed_at = models.DateTimeField(null=True, blank=True)
    dismissed_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='dismissed_exceptions',
    )

    # How many units have actually come in, for partial deliveries.
    qty_received = models.IntegerField(default=0)

    notes = models.TextField(blank=True)

    class Meta:
        db_table = 'stock_exceptions'
        ordering = ['-timestamp']
        indexes = [
            models.Index(fields=['sku']),
            models.Index(fields=['timestamp']),
            models.Index(fields=['resolved']),
            models.Index(fields=['dismissed']),
        ]

    @property
    def qty_outstanding(self):
        """Units still owed to customers on this shortage."""
        return max(self.qty_short - self.qty_received, 0)

    @property
    def is_open(self):
        """Still needs chasing: not received in full and not written off."""
        return not self.resolved and not self.dismissed
    
    def __str__(self):
        return f"{self.sku} - Short {self.qty_short} units (Orders: {', '.join(map(str, self.order_numbers))})"


class StockExceptionEvent(models.Model):
    """
    Audit trail for a shortage: who did what to it, and when.

    Picking itself is already recorded in PickEvent; this covers everything
    that happens to the shortage afterwards - reporting it, ordering from the
    supplier, receiving stock, releasing the order, writing it off. Without it
    nobody could answer "who cleared this and when", which is exactly how
    short items were going missing unnoticed.
    """
    MARKED_SHORT = 'marked_short'
    ORDERED = 'ordered'
    RECEIVED = 'received'
    RESOLVED = 'resolved'
    RELEASED = 'released'
    UNRELEASED = 'unreleased'
    DISMISSED = 'dismissed'
    REOPENED = 'reopened'

    ACTION_CHOICES = [
        (MARKED_SHORT, 'Marked short'),
        (ORDERED, 'Ordered from supplier'),
        (RECEIVED, 'Stock received'),
        (RESOLVED, 'Fully received'),
        (RELEASED, 'Order released to ship without it'),
        (UNRELEASED, 'Release undone'),
        (DISMISSED, 'Written off as not needed'),
        (REOPENED, 'Reopened'),
    ]

    exception = models.ForeignKey(
        StockException, on_delete=models.CASCADE, related_name='events',
    )
    action = models.CharField(max_length=20, choices=ACTION_CHOICES, db_index=True)
    qty = models.IntegerField(null=True, blank=True)
    detail = models.CharField(max_length=255, blank=True, default='')
    user = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='stock_exception_events',
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = 'stock_exception_events'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['exception', '-created_at']),
        ]

    def __str__(self):
        who = self.user.username if self.user else 'system'
        return f"{self.exception.sku} {self.get_action_display()} by {who}"


class ItemIssue(models.Model):
    """
    Catalog data problem reported by a picker from the pick list

    One row per (product field, open report). When a picker flags the same
    field on the same SKU again the existing open row is reused and its
    report_count incremented, so the export stays one line per real problem
    instead of one line per click.
    """
    FIELD_CHOICES = [
        ('image', 'Photo / Image'),
        ('title', 'Title / Name'),
        ('sku', 'SKU / Barcode'),
        ('price', 'Price'),
        ('category', 'Category / Subcategory'),
        ('vendor', 'Vendor'),
        ('variation', 'Variation Details'),
        ('weight', 'Weight / Size'),
        ('other', 'Other'),
    ]

    STATUS_CHOICES = [
        ('open', 'Open'),
        ('fixed', 'Fixed'),
        ('dismissed', 'Dismissed'),
    ]

    # Ready-made notes offered per field so a picker can report a problem in one
    # tap. Served to the frontend by /api/item-issues/fields — edit them here and
    # the pick list picks up the change, no frontend deploy needed. A picker can
    # always type their own note instead.
    PRESET_NOTES = {
        'image': [
            'Wrong image - shows a different product',
            'Image is missing / blank',
            'Image is blurry or low quality',
            'Image shows the wrong cover or edition',
            'Image shows the wrong colour or variation',
        ],
        'title': [
            'Title does not match the actual product',
            'Title is misspelled',
            'Title is incomplete / cut off',
            'Wrong volume or edition in the title',
            'Wrong language in the title',
        ],
        'sku': [
            'SKU does not match the product',
            'Same SKU used for two different products',
            'SKU is missing from the item',
            'Barcode does not scan',
        ],
        'price': [
            'Price is wrong',
            'Price is missing / shows zero',
            'Price does not match the sticker on the item',
        ],
        'category': [
            'Item is in the wrong category',
            'Subcategory is wrong',
            'Category is missing',
        ],
        'vendor': [
            'Wrong vendor listed',
            'Vendor is missing',
        ],
        'variation': [
            'Wrong size or colour listed',
            'Variation details are missing',
            'Variation does not match the actual product',
        ],
        'weight': [
            'Weight is wrong',
            'Weight is missing',
        ],
        'other': [
            'Item is not the one described',
            'Duplicate listing on the website',
            'Item should be removed from the website',
        ],
    }

    product = models.ForeignKey(
        Product, on_delete=models.SET_NULL, null=True, blank=True, related_name='issues'
    )

    # Snapshot of the product as it looked when reported, so the export still
    # makes sense after the catalog is corrected
    sku = models.CharField(max_length=100, db_index=True)
    title = models.CharField(max_length=500)
    category = models.CharField(max_length=100, blank=True)
    subcategory = models.CharField(max_length=100, blank=True)
    vendor_name = models.CharField(max_length=255, blank=True)
    image_url = models.URLField(max_length=1000, blank=True, null=True)
    book_binding = models.BooleanField(default=False)

    field = models.CharField(max_length=20, choices=FIELD_CHOICES, db_index=True)
    note = models.TextField(blank=True)
    report_count = models.IntegerField(default=1, validators=[MinValueValidator(1)])

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='open', db_index=True)
    reported_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name='reported_item_issues'
    )
    resolved_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name='resolved_item_issues'
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolution_notes = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'item_issues'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['sku']),
            models.Index(fields=['status']),
            models.Index(fields=['field']),
            models.Index(fields=['created_at']),
            models.Index(fields=['sku', 'field', 'status']),
        ]

    def __str__(self):
        return f"{self.sku} - {self.get_field_display()} ({self.get_status_display()})"

    def mark_resolved(self, user, status='fixed', notes=''):
        """Close the issue as fixed or dismissed"""
        self.status = status
        self.resolved_by = user
        self.resolved_at = timezone.now()
        if notes:
            self.resolution_notes = notes
        self.save(update_fields=[
            'status', 'resolved_by', 'resolved_at', 'resolution_notes', 'updated_at'
        ])

    def reopen(self):
        """Put a closed issue back on the open list"""
        self.status = 'open'
        self.resolved_by = None
        self.resolved_at = None
        self.save(update_fields=['status', 'resolved_by', 'resolved_at', 'updated_at'])


class APIConfiguration(models.Model):
    """
    Configuration for external API and sync settings
    Single row configuration
    """
    api_base_url = models.URLField(max_length=500)
    sync_interval_minutes = models.IntegerField(default=10, validators=[MinValueValidator(1)])
    auto_sync_enabled = models.BooleanField(default=True)
    
    last_sync_at = models.DateTimeField(null=True, blank=True)
    last_sync_status = models.CharField(max_length=20, default='never')  # success, error, never
    last_sync_message = models.TextField(blank=True)

    # High-water mark for the ShipStation poll. Kept here rather than in a
    # separate table so one row still holds all sync state. Null means the
    # poller has never run, which triggers a first-run lookback instead.
    shipstation_last_sync_at = models.DateTimeField(null=True, blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'api_configuration'
        verbose_name = 'API Configuration'
        verbose_name_plural = 'API Configuration'
    
    def __str__(self):
        return f"API Config - Sync every {self.sync_interval_minutes} min"
    
    def save(self, *args, **kwargs):
        # Ensure only one configuration exists
        if not self.pk and APIConfiguration.objects.exists():
            raise ValueError("Only one API configuration can exist")
        return super().save(*args, **kwargs)
    
    @classmethod
    def get_config(cls):
        """Get or create the single configuration instance"""
        config, created = cls.objects.get_or_create(
            id=1,
            defaults={
                'api_base_url': 'https://www.1800eichlers.com/api/picking/items/f8e2a1c9-4b7d-4e3f-9a2c-8d5e6f7a8b9c',
                'sync_interval_minutes': 10,
            }
        )
        return config


class EmailSMSSettings(models.Model):
    """
    Email and SMS configuration for notifications
    Single row configuration
    """
    # Email Settings
    email_enabled = models.BooleanField(default=False)
    smtp_host = models.CharField(max_length=255, blank=True)
    smtp_port = models.IntegerField(default=587, blank=True)
    smtp_use_tls = models.BooleanField(default=True)
    smtp_use_ssl = models.BooleanField(default=False)  # For port 465
    smtp_username = models.CharField(max_length=255, blank=True)
    smtp_password = models.CharField(max_length=255, blank=True)
    from_email = models.EmailField(blank=True)
    notification_recipients = models.JSONField(default=list)  # List of email addresses
    
    # SMS Settings
    sms_enabled = models.BooleanField(default=False)
    twilio_account_sid = models.CharField(max_length=255, blank=True)
    twilio_auth_token = models.CharField(max_length=255, blank=True)
    twilio_from_number = models.CharField(max_length=20, blank=True)
    sms_recipients = models.JSONField(default=list)  # List of phone numbers
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'email_sms_settings'
        verbose_name = 'Email/SMS Settings'
        verbose_name_plural = 'Email/SMS Settings'
    
    def __str__(self):
        return "Email/SMS Settings"
    
    def save(self, *args, **kwargs):
        # Ensure only one settings record exists
        if not self.pk and EmailSMSSettings.objects.exists():
            raise ValueError("Only one Email/SMS settings record can exist")
        return super().save(*args, **kwargs)
    
    @classmethod
    def get_settings(cls):
        """Get or create the single settings instance"""
        settings, created = cls.objects.get_or_create(id=1)
        return settings


class SyncLog(models.Model):
    """
    Log of sync operations with external API
    """
    STATUS_CHOICES = [
        ('success', 'Success'),
        ('error', 'Error'),
        ('in_progress', 'In Progress'),
    ]
    
    started_at = models.DateTimeField(auto_now_add=True, db_index=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='in_progress')
    
    orders_fetched = models.IntegerField(default=0)
    orders_created = models.IntegerField(default=0)
    orders_updated = models.IntegerField(default=0)
    products_created = models.IntegerField(default=0)
    products_updated = models.IntegerField(default=0)
    
    error_message = models.TextField(blank=True)
    detailed_errors = models.JSONField(default=list, blank=True)  # List of detailed error objects
    triggered_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    
    class Meta:
        db_table = 'sync_logs'
        ordering = ['-started_at']
        indexes = [
            models.Index(fields=['started_at']),
            models.Index(fields=['status']),
        ]
    
    def __str__(self):
        return f"Sync at {self.started_at} - {self.status}"
    
    @property
    def duration(self):
        """Calculate sync duration"""
        if self.completed_at:
            return (self.completed_at - self.started_at).total_seconds()
        return None


class Bin(models.Model):
    """
    A physical container on the packing floor.

    Shared bins are a fixed, reusable pool that small orders are combined into,
    so the floor never holds more than the pool can carry. Orders too big to
    share get a carton of their own, labelled with the order number — cartons
    are created on demand and never consume a slot from the shared pool, which
    stops a handful of large orders from eating it.
    """
    SHARED = 'shared'
    CARTON = 'carton'
    KIND_CHOICES = [
        (SHARED, 'Shared bin'),
        (CARTON, 'Order carton'),
    ]

    label = models.CharField(max_length=32, unique=True, db_index=True)
    kind = models.CharField(max_length=10, choices=KIND_CHOICES, default=SHARED, db_index=True)
    capacity = models.IntegerField(default=10, validators=[MinValueValidator(1)])
    is_active = models.BooleanField(default=True, db_index=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'bins'
        ordering = ['kind', 'label']
        indexes = [
            models.Index(fields=['kind', 'is_active']),
        ]

    def __str__(self):
        return f"Bin {self.label}"

    @property
    def used_slots(self) -> int:
        """Units currently reserved by orders that have not been packed yet."""
        return self.assignments.filter(released_at__isnull=True).aggregate(
            total=models.Sum('slots')
        )['total'] or 0

    @property
    def free_slots(self) -> int:
        return max(0, self.capacity - self.used_slots)


class BinAssignment(models.Model):
    """
    Links an order to the bin holding its picked goods.

    One row per order per shipment batch. `slots` reserves the order's whole
    expected footprint up front rather than growing pick by pick — otherwise a
    9-unit order could be dropped into a bin with 2 slots free and overflow it
    several picks later. Released rows are kept as history.
    """
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='bin_assignments')
    bin = models.ForeignKey(Bin, on_delete=models.PROTECT, related_name='assignments')

    slots = models.IntegerField(validators=[MinValueValidator(1)])
    shipment_batch = models.IntegerField(default=1)

    assigned_at = models.DateTimeField(auto_now_add=True, db_index=True)
    assigned_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name='bin_assignments'
    )
    released_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        db_table = 'bin_assignments'
        ordering = ['-assigned_at']
        constraints = [
            # An order can only be sitting in one bin at a time
            models.UniqueConstraint(
                fields=['order'],
                condition=models.Q(released_at__isnull=True),
                name='one_active_bin_per_order',
            ),
        ]
        indexes = [
            models.Index(fields=['bin', 'released_at']),
        ]

    def __str__(self):
        state = 'released' if self.released_at else 'active'
        return f"Order #{self.order.number} -> {self.bin.label} ({state})"


class ProductionJob(models.Model):
    """
    An item being made rather than picked — a custom stamp, an engraving, a
    binding job.

    These were previously recorded as out-of-stock because that was the only
    disposition a picker had, which both corrupted shortage reporting and got
    real orders cancelled. A production job says the opposite: the goods are
    coming, nobody should go looking for them on a shelf, and the order waits.
    """
    STAMP = 'stamp'
    ENGRAVING = 'engraving'
    BINDING = 'binding'
    OTHER = 'other'
    KIND_CHOICES = [
        (STAMP, 'Custom Stamp'),
        (ENGRAVING, 'Engraving / Nameplate'),
        (BINDING, 'Book Binding'),
        (OTHER, 'Other Special Item'),
    ]

    WAITING = 'waiting'
    IN_PROGRESS = 'in_progress'
    READY = 'ready'
    CANCELLED = 'cancelled'
    STAGE_CHOICES = [
        (WAITING, 'Waiting to Start'),
        (IN_PROGRESS, 'In Production'),
        (READY, 'Ready'),
        (CANCELLED, 'Cancelled'),
    ]

    order_item = models.ForeignKey(OrderItem, on_delete=models.CASCADE, related_name='production_jobs')
    qty = models.IntegerField(validators=[MinValueValidator(1)])
    kind = models.CharField(max_length=20, choices=KIND_CHOICES, default=OTHER, db_index=True)
    stage = models.CharField(max_length=20, choices=STAGE_CHOICES, default=WAITING, db_index=True)

    # Free-text detail the maker needs — the wording on a stamp, the name on a
    # plate. Seeded from the binding note when there is one.
    instructions = models.TextField(blank=True, default='')
    notes = models.TextField(blank=True, default='')
    due_date = models.DateField(null=True, blank=True)

    # Every job used to read simply "Waiting", which told nobody anything.
    # These answer the two questions actually asked of a special order: has it
    # been ordered, and what is holding it up.
    ordered_from_supplier = models.BooleanField(default=False, db_index=True)
    ordered_at = models.DateTimeField(null=True, blank=True)
    supplier = models.CharField(max_length=120, blank=True, default='')
    # Short phrase shown on the card: "waiting on engraver", "artwork approval"
    waiting_on = models.CharField(max_length=160, blank=True, default='')

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    ready_at = models.DateTimeField(null=True, blank=True)

    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name='production_jobs_created'
    )
    completed_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name='production_jobs_completed'
    )

    class Meta:
        db_table = 'production_jobs'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['stage', 'kind']),
            models.Index(fields=['created_at']),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} x{self.qty} - {self.order_item.sku} ({self.stage})"

    @property
    def is_open(self) -> bool:
        return self.stage in (self.WAITING, self.IN_PROGRESS)

    @property
    def days_waiting(self) -> int:
        end = self.ready_at or timezone.now()
        return (end - self.created_at).days
