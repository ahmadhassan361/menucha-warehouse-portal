from rest_framework import serializers
from django.contrib.auth import authenticate
from .models import (
    User, Product, Order, OrderItem, PickEvent,
    StockException, APIConfiguration, EmailSMSSettings, SyncLog, ItemIssue
)


class UserSerializer(serializers.ModelSerializer):
    """Serializer for User model"""
    
    class Meta:
        model = User
        fields = ['id', 'username', 'email', 'first_name', 'last_name', 'role', 'phone', 'is_active']
        read_only_fields = ['id']


class UserCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating users"""
    password = serializers.CharField(write_only=True, min_length=8)
    
    class Meta:
        model = User
        fields = ['username', 'email', 'password', 'first_name', 'last_name', 'role', 'phone']
    
    def create(self, validated_data):
        user = User.objects.create_user(**validated_data)
        return user


class LoginSerializer(serializers.Serializer):
    """Serializer for user login"""
    username = serializers.CharField()
    password = serializers.CharField(write_only=True)
    
    def validate(self, data):
        username = data.get('username')
        password = data.get('password')
        
        if username and password:
            user = authenticate(username=username, password=password)
            if user:
                if not user.is_active:
                    raise serializers.ValidationError('User account is disabled.')
                data['user'] = user
                return data
            else:
                raise serializers.ValidationError('Unable to log in with provided credentials.')
        else:
            raise serializers.ValidationError('Must include "username" and "password".')


class ProductSerializer(serializers.ModelSerializer):
    """Serializer for Product model"""
    
    class Meta:
        model = Product
        fields = [
            'id', 'sku', 'title', 'category', 'subcategory', 'vendor_name', 'variation_details',
            'image_url', 'price', 'weight', 'item_type', 'book_binding',
            'store_quantity_available', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class OrderItemSerializer(serializers.ModelSerializer):
    """Serializer for OrderItem model"""
    qty_remaining = serializers.IntegerField(read_only=True)
    is_complete = serializers.BooleanField(read_only=True)
    product = serializers.SerializerMethodField()
    
    class Meta:
        model = OrderItem
        fields = [
            'id', 'order', 'product', 'sku', 'title', 'category',
            'image_url', 'qty_ordered', 'qty_picked', 'qty_short',
            'qty_remaining', 'is_complete', 'shipment_batch',
            'book_binding', 'book_binding_detail',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def get_product(self, obj):
        """Return product info with vendor_name and variation_details"""
        if obj.product:
            return {
                'id': obj.product.id,
                'vendor_name': obj.product.vendor_name or '',
                'variation_details': obj.product.variation_details or ''
            }
        return None


class OrderSerializer(serializers.ModelSerializer):
    """Serializer for Order model"""
    items = OrderItemSerializer(many=True, read_only=True)
    items_count = serializers.SerializerMethodField()
    # Bin the packer should go to for this order
    bin_label = serializers.CharField(source='current_bin.label', read_only=True, default=None)
    bin_kind = serializers.CharField(source='current_bin.kind', read_only=True, default=None)

    class Meta:
        model = Order
        fields = [
            'id', 'external_order_id', 'number', 'customer_name', 
            'status', 'ready_to_pack', 'packed_at', 'packed_by',
            'shipped_at', 'tracking_number', 'carrier',
            'is_express', 'shipstation_tags', 'auto_closed', 'nothing_to_ship',
            'total_shipments', 'current_shipment', 'bin_label', 'bin_kind',
            'items', 'items_count', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def get_items_count(self, obj):
        return obj.items.count()


class OrderListSerializer(serializers.ModelSerializer):
    """Simplified serializer for listing orders"""
    items_count = serializers.SerializerMethodField()
    # Bin the packer should go to for this order
    bin_label = serializers.CharField(source='current_bin.label', read_only=True, default=None)
    bin_kind = serializers.CharField(source='current_bin.kind', read_only=True, default=None)

    class Meta:
        model = Order
        fields = [
            'id', 'external_order_id', 'number', 'customer_name', 
            'status', 'ready_to_pack', 'total_shipments', 'current_shipment',
            'bin_label', 'bin_kind',
            'shipped_at', 'tracking_number', 'carrier',
            'is_express', 'shipstation_tags', 'auto_closed', 'nothing_to_ship',
            'items_count', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def get_items_count(self, obj):
        return obj.items.count()


class PickEventSerializer(serializers.ModelSerializer):
    """Serializer for PickEvent model"""
    user_name = serializers.CharField(source='user.username', read_only=True)
    order_number = serializers.CharField(source='order_item.order.number', read_only=True)
    
    class Meta:
        model = PickEvent
        fields = [
            'id', 'order_item', 'qty', 'user', 'user_name', 
            'order_number', 'timestamp', 'notes'
        ]
        read_only_fields = ['id', 'timestamp']


class StockExceptionSerializer(serializers.ModelSerializer):
    """Serializer for StockException model"""
    reported_by_name = serializers.CharField(source='reported_by.username', read_only=True)
    vendor_name = serializers.SerializerMethodField()
    variation_details = serializers.SerializerMethodField()
    image_url = serializers.SerializerMethodField()
    book_binding = serializers.SerializerMethodField()
    book_binding_details = serializers.SerializerMethodField()
    # Units still owed after any partial delivery
    qty_outstanding = serializers.IntegerField(read_only=True)
    dismissed_by_name = serializers.CharField(
        source='dismissed_by.username', read_only=True, default=None,
    )
    last_action = serializers.SerializerMethodField()
    # What the shop has on hand. The whole point of the Out of Stock list is
    # deciding what to chase, and an item the shop already holds does not need
    # chasing - it needs fetching.
    store_quantity_available = serializers.SerializerMethodField()

    class Meta:
        model = StockException
        fields = [
            'id', 'sku', 'product_title', 'category', 'qty_short',
            'order_numbers', 'reported_by', 'reported_by_name',
            'timestamp', 'resolved', 'ordered_from_company', 'na_cancel', 'notes',
            'qty_received', 'qty_outstanding', 'dismissed', 'dismissed_at',
            'dismissed_by_name', 'last_action',
            'vendor_name', 'variation_details', 'image_url',
            'book_binding', 'book_binding_details', 'store_quantity_available'
        ]
        read_only_fields = ['id', 'timestamp', 'qty_outstanding', 'last_action']

    def get_last_action(self, obj):
        """Most recent thing that happened to this shortage, for the list row."""
        event = obj.events.all()[:1]
        event = event[0] if event else None
        if not event:
            return None
        return {
            'action': event.action,
            'label': event.get_action_display(),
            'user': event.user.username if event.user else 'system',
            'at': event.created_at,
            'qty': event.qty,
        }

    def get_book_binding(self, obj):
        """Whether any of the shorted orders asked for this SKU to be bound"""
        from .models import OrderItem
        return OrderItem.objects.filter(
            sku=obj.sku, order__number__in=obj.order_numbers, book_binding=True
        ).exists()

    def get_book_binding_details(self, obj):
        """Per-order binding instructions for the orders this shortage affects"""
        from .models import OrderItem
        items = OrderItem.objects.filter(
            sku=obj.sku, order__number__in=obj.order_numbers, book_binding=True
        ).select_related('order')
        return [
            {
                'order_number': i.order.number,
                'qty': i.qty_ordered,
                'detail': i.book_binding_detail,
            }
            for i in items
        ]

    def get_store_quantity_available(self, obj):
        """POS stock for this SKU, or None when the SKU is unknown to us."""
        from .models import Product
        product = Product.objects.filter(sku=obj.sku).first()
        return product.store_quantity_available if product else None

    def get_vendor_name(self, obj):
        """Get vendor_name from related product"""
        try:
            from .models import Product
            product = Product.objects.filter(sku=obj.sku).first()
            return product.vendor_name if product else ''
        except:
            return ''
    
    def get_variation_details(self, obj):
        """Get variation_details from related product"""
        try:
            from .models import Product
            product = Product.objects.filter(sku=obj.sku).first()
            return product.variation_details if product else ''
        except:
            return ''
    
    def get_image_url(self, obj):
        """Get image_url from related product"""
        try:
            from .models import Product
            product = Product.objects.filter(sku=obj.sku).first()
            return product.image_url if product else None
        except:
            return None


class ItemIssueSerializer(serializers.ModelSerializer):
    """Serializer for reading ItemIssue records"""
    field_label = serializers.CharField(source='get_field_display', read_only=True)
    status_label = serializers.CharField(source='get_status_display', read_only=True)
    reported_by_name = serializers.CharField(source='reported_by.username', read_only=True, default='')
    resolved_by_name = serializers.CharField(source='resolved_by.username', read_only=True, default='')

    class Meta:
        model = ItemIssue
        fields = [
            'id', 'sku', 'title', 'category', 'subcategory', 'vendor_name', 'image_url',
            'book_binding',
            'field', 'field_label', 'note', 'report_count',
            'status', 'status_label', 'resolution_notes',
            'reported_by', 'reported_by_name', 'resolved_by', 'resolved_by_name',
            'resolved_at', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'resolved_at', 'report_count']


class ItemIssueEntrySerializer(serializers.Serializer):
    """A single flagged field within a report"""
    field = serializers.ChoiceField(choices=[c[0] for c in ItemIssue.FIELD_CHOICES])
    note = serializers.CharField(allow_blank=True, required=False, default='')


class ItemIssueCreateSerializer(serializers.Serializer):
    """
    Serializer for reporting inaccurate item data from the pick list.
    One submission can flag several fields at once.
    """
    sku = serializers.CharField()
    issues = ItemIssueEntrySerializer(many=True)

    def validate_issues(self, value):
        if not value:
            raise serializers.ValidationError("Select at least one problem to report")

        seen = set()
        for entry in value:
            if entry['field'] in seen:
                raise serializers.ValidationError(f"Duplicate field in report: {entry['field']}")
            seen.add(entry['field'])
        return value


class ItemIssueStatusSerializer(serializers.Serializer):
    """Serializer for changing the status of an issue"""
    status = serializers.ChoiceField(choices=[c[0] for c in ItemIssue.STATUS_CHOICES])
    resolution_notes = serializers.CharField(required=False, allow_blank=True)


class APIConfigurationSerializer(serializers.ModelSerializer):
    """Serializer for APIConfiguration model"""
    
    class Meta:
        model = APIConfiguration
        fields = [
            'id', 'api_base_url', 'sync_interval_minutes', 'auto_sync_enabled',
            'last_sync_at', 'last_sync_status', 'last_sync_message',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'last_sync_at', 'last_sync_status', 'last_sync_message', 'created_at', 'updated_at']


class EmailSMSSettingsSerializer(serializers.ModelSerializer):
    """Serializer for EmailSMSSettings model"""
    
    class Meta:
        model = EmailSMSSettings
        fields = [
            'id', 'email_enabled', 'smtp_host', 'smtp_port', 'smtp_use_tls',
            'smtp_username', 'smtp_password', 'from_email', 'notification_recipients',
            'sms_enabled', 'twilio_account_sid', 'twilio_auth_token',
            'twilio_from_number', 'sms_recipients', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
        extra_kwargs = {
            'smtp_password': {'write_only': True},
            'twilio_auth_token': {'write_only': True},
        }


class SyncLogSerializer(serializers.ModelSerializer):
    """Serializer for SyncLog model"""
    triggered_by_name = serializers.CharField(source='triggered_by.username', read_only=True)
    duration = serializers.FloatField(read_only=True)
    
    class Meta:
        model = SyncLog
        fields = [
            'id', 'started_at', 'completed_at', 'status', 'orders_fetched',
            'orders_created', 'orders_updated', 'products_created', 'products_updated',
            'error_message', 'triggered_by', 'triggered_by_name', 'duration'
        ]
        read_only_fields = ['id', 'started_at', 'completed_at']


# Custom serializers for specific API endpoints

class PickListItemSerializer(serializers.Serializer):
    """
    Serializer for aggregated pick list items
    Groups by SKU across all orders
    """
    sku = serializers.CharField()
    title = serializers.CharField()
    category = serializers.CharField()
    subcategory = serializers.CharField(allow_blank=True)
    vendor_name = serializers.CharField(allow_blank=True)
    variation_details = serializers.CharField(allow_blank=True)
    image_url = serializers.URLField(allow_null=True)
    price = serializers.DecimalField(max_digits=10, decimal_places=2, allow_null=True)
    needed = serializers.IntegerField()
    picked = serializers.IntegerField()
    remaining = serializers.IntegerField()
    store_quantity_available = serializers.IntegerField()
    open_issue_count = serializers.IntegerField()
    # True when any order needing this SKU asked for binding. book_binding_qty
    # is how many of `needed` those orders account for, and the details list
    # breaks that down per order.
    book_binding = serializers.BooleanField()
    book_binding_qty = serializers.IntegerField()
    # Set when at least one order needing this SKU is tagged EXPRESS in
    # ShipStation. express_qty is how many of the outstanding units are urgent.
    is_express = serializers.BooleanField()
    express_qty = serializers.IntegerField()
    express_orders = serializers.ListField(child=serializers.CharField())
    # Tags the warehouse chose to surface (LOCAL DELIVERY, CANCEL ITEM, ...),
    # each with the orders it came from.
    order_tags = serializers.ListField(child=serializers.DictField())
    book_binding_details = serializers.ListField(child=serializers.DictField(), allow_empty=True)


class PickActionSerializer(serializers.Serializer):
    """Serializer for pick action"""
    sku = serializers.CharField()
    qty = serializers.IntegerField(min_value=1)
    notes = serializers.CharField(required=False, allow_blank=True)


class NotInStockAllocationSerializer(serializers.Serializer):
    """Serializer for individual order allocation in not-in-stock action"""
    order_id = serializers.IntegerField()
    qty_short = serializers.IntegerField(min_value=1)


class NotInStockActionSerializer(serializers.Serializer):
    """Serializer for not-in-stock action"""
    sku = serializers.CharField()
    allocations = NotInStockAllocationSerializer(many=True)
    notes = serializers.CharField(required=False, allow_blank=True)


class MarkPackedSerializer(serializers.Serializer):
    """Serializer for marking order as packed"""
    notes = serializers.CharField(required=False, allow_blank=True)


class SendNotificationSerializer(serializers.Serializer):
    """Serializer for sending out-of-stock notifications"""
    channel = serializers.ChoiceField(choices=['email', 'sms'])
    recipients = serializers.ListField(
        child=serializers.CharField(),
        required=False,
        help_text="Optional: Override default recipients"
    )
    message = serializers.CharField(required=False, allow_blank=True)


class PickListStatsSerializer(serializers.Serializer):
    """Serializer for pick list statistics"""
    total_skus = serializers.IntegerField()
    total_items_needed = serializers.IntegerField()
    total_items_picked = serializers.IntegerField()
    total_items_remaining = serializers.IntegerField()
    total_orders = serializers.IntegerField()
    categories_count = serializers.IntegerField()


class ItemBatchAssignmentSerializer(serializers.Serializer):
    """Serializer for assigning item to shipment batch"""
    item_id = serializers.IntegerField()
    batch = serializers.IntegerField(min_value=1)


class SplitOrderSerializer(serializers.Serializer):
    """Serializer for splitting order into shipments"""
    item_batches = ItemBatchAssignmentSerializer(many=True)
    
    def validate_item_batches(self, value):
        """Ensure at least one item assigned"""
        if not value:
            raise serializers.ValidationError("At least one item must be assigned")
        return value


class BinOrderSerializer(serializers.Serializer):
    """One order sitting in a bin"""
    order_id = serializers.IntegerField()
    order_number = serializers.CharField()
    customer_name = serializers.CharField()
    slots = serializers.IntegerField()
    status = serializers.CharField()
    ready_to_pack = serializers.BooleanField()


class BinOverviewSerializer(serializers.Serializer):
    """A bin and everything currently in it"""
    id = serializers.IntegerField()
    label = serializers.CharField()
    kind = serializers.CharField()
    capacity = serializers.IntegerField()
    used = serializers.IntegerField()
    free = serializers.IntegerField()
    orders = BinOrderSerializer(many=True)


class BinStatsSerializer(serializers.Serializer):
    """Floor capacity at a glance"""
    shared_bins = serializers.IntegerField()
    capacity_units = serializers.IntegerField()
    used_units = serializers.IntegerField()
    free_units = serializers.IntegerField()
    orders_on_floor = serializers.IntegerField()
    orders_waiting = serializers.IntegerField()
    cartons_open = serializers.IntegerField()


class ProductionJobSerializer(serializers.Serializer):
    """A special item being made"""
    id = serializers.IntegerField()
    kind = serializers.CharField()
    kind_display = serializers.CharField()
    stage = serializers.CharField()
    stage_display = serializers.CharField()
    qty = serializers.IntegerField()
    instructions = serializers.CharField(allow_blank=True)
    notes = serializers.CharField(allow_blank=True)
    due_date = serializers.DateField(allow_null=True)
    days_waiting = serializers.IntegerField()
    created_at = serializers.DateTimeField()
    ready_at = serializers.DateTimeField(allow_null=True)
    created_by = serializers.CharField(allow_null=True)
    order_id = serializers.IntegerField()
    order_number = serializers.CharField()
    customer_name = serializers.CharField()
    order_status = serializers.CharField()
    bin_label = serializers.CharField(allow_null=True)
    item_id = serializers.IntegerField()
    sku = serializers.CharField()
    title = serializers.CharField()
    image_url = serializers.CharField(allow_null=True)
    category = serializers.CharField()
    blocking_only = serializers.BooleanField()


class ProductionStatsSerializer(serializers.Serializer):
    open_jobs = serializers.IntegerField()
    waiting = serializers.IntegerField()
    in_progress = serializers.IntegerField()
    ready_today = serializers.IntegerField()
    stamps = serializers.IntegerField()
    engraving = serializers.IntegerField()
    binding = serializers.IntegerField()
    other = serializers.IntegerField()
    orders_held = serializers.IntegerField()


class SendToProductionSerializer(serializers.Serializer):
    item_id = serializers.IntegerField()
    qty = serializers.IntegerField(required=False, min_value=1)
    kind = serializers.ChoiceField(
        choices=['stamp', 'engraving', 'binding', 'other'], required=False
    )
    instructions = serializers.CharField(required=False, allow_blank=True)
    notes = serializers.CharField(required=False, allow_blank=True)


class ProductionStageSerializer(serializers.Serializer):
    stage = serializers.ChoiceField(
        choices=['waiting', 'in_progress', 'ready', 'cancelled']
    )
    notes = serializers.CharField(required=False, allow_blank=True)
