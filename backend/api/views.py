from rest_framework import viewsets, status, generics
from rest_framework.decorators import action, api_view, permission_classes, authentication_classes
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework_simplejwt.tokens import RefreshToken
from django.conf import settings as django_settings
from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from django.db.models import Q, F
from drf_spectacular.utils import extend_schema, OpenApiParameter
from datetime import datetime, timedelta
import logging
import secrets

logger = logging.getLogger(__name__)

from .models import (
    User, Product, Order, OrderItem, PickEvent,
    StockException, APIConfiguration, EmailSMSSettings, SyncLog, ItemIssue,
    Bin, BinAssignment, ProductionJob,
)
from .serializers import (
    UserSerializer, UserCreateSerializer, LoginSerializer,
    ProductSerializer, OrderSerializer, OrderListSerializer,
    OrderItemSerializer, PickEventSerializer, StockExceptionSerializer,
    APIConfigurationSerializer, EmailSMSSettingsSerializer, SyncLogSerializer,
    PickListItemSerializer, PickActionSerializer, NotInStockActionSerializer,
    MarkPackedSerializer, SendNotificationSerializer, PickListStatsSerializer,
    SplitOrderSerializer, ItemIssueSerializer, ItemIssueCreateSerializer,
    ItemIssueStatusSerializer, BinOverviewSerializer, BinStatsSerializer,
    ProductionJobSerializer, ProductionStatsSerializer,
    SendToProductionSerializer, ProductionStageSerializer
)
from .permissions import (
    IsAdmin, IsPicker, IsPacker, IsPickerOrPacker,
    IsAdminOrReadOnly, IsAdminOrPicker, IsAdminOrPacker,
    IsSuperadmin, IsAdminOrSuperadmin, IsStaffOrAbove
)
from .services import (
    OrderImportService, PickService,
    StockExceptionService, NotificationService, BinService, ProductionService,
    ShipStationService
)


# ============================================================================
# Authentication Views
# ============================================================================

@extend_schema(
    request=LoginSerializer,
    responses={200: UserSerializer}
)
@api_view(['POST'])
@permission_classes([AllowAny])
def login_view(request):
    """Login with username and password, returns JWT tokens"""
    serializer = LoginSerializer(data=request.data)
    if serializer.is_valid():
        user = serializer.validated_data['user']
        refresh = RefreshToken.for_user(user)
        
        return Response({
            'user': UserSerializer(user).data,
            'tokens': {
                'refresh': str(refresh),
                'access': str(refresh.access_token),
            }
        })
    return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def logout_view(request):
    """Logout (client should discard tokens)"""
    return Response({'message': 'Logged out successfully'})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def current_user_view(request):
    """Get current authenticated user info"""
    serializer = UserSerializer(request.user)
    return Response(serializer.data)


# ============================================================================
# Pick List Views
# ============================================================================

@extend_schema(
    responses={200: PickListItemSerializer(many=True)}
)
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def pick_list_view(request):
    """
    Get aggregated pick list grouped by SKU
    Shows needed, picked, and remaining quantities
    """
    pick_list = PickService.get_pick_list()
    serializer = PickListItemSerializer(pick_list, many=True)
    return Response(serializer.data)


@extend_schema(
    responses={200: PickListStatsSerializer}
)
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def pick_list_stats_view(request):
    """Get statistics for the pick list"""
    stats = PickService.get_pick_list_stats()
    serializer = PickListStatsSerializer(stats)
    return Response(serializer.data)


@extend_schema(
    parameters=[
        OpenApiParameter('sort_by', str, description='Sort by field (picked_at, sku, order_number, category)'),
        OpenApiParameter('order', str, description='Sort order (asc, desc)'),
        OpenApiParameter('search', str, description='Search by SKU, order number, or title'),
        OpenApiParameter('category', str, description='Filter by category'),
        OpenApiParameter('subcategory', str, description='Filter by subcategory'),
    ],
    responses={200: OrderItemSerializer(many=True)}
)
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def picked_items_view(request):
    """
    Get all picked items that are not yet ready to pack
    Shows items with qty_picked > 0 from orders that are still in picking
    """
    # Get order items with picks but order not ready
    picked_items = OrderItem.objects.filter(
        qty_picked__gt=0,
        order__ready_to_pack=False,
        order__status__in=['open', 'picking']
    ).select_related(
        'order',
        'order__current_bin',
        'product'
    ).prefetch_related(
        'pick_events__user'
    ).order_by('-pick_events__timestamp')
    
    # Apply search filter
    search = request.query_params.get('search', '').strip()
    if search:
        picked_items = picked_items.filter(
            Q(sku__icontains=search) |
            Q(title__icontains=search) |
            Q(order__number__icontains=search)
        )
    
    # Apply category filter
    category = request.query_params.get('category', '').strip()
    if category:
        picked_items = picked_items.filter(category=category)
    
    # Apply subcategory filter
    subcategory = request.query_params.get('subcategory', '').strip()
    if subcategory:
        picked_items = picked_items.filter(product__subcategory=subcategory)
    
    # Get unique items (in case of multiple pick events)
    seen_items = {}
    unique_items = []
    for item in picked_items:
        if item.id not in seen_items:
            seen_items[item.id] = True
            unique_items.append(item)
    
    # Apply sorting
    sort_by = request.query_params.get('sort_by', 'picked_at')
    sort_order = request.query_params.get('order', 'desc')
    
    if sort_by == 'sku':
        unique_items.sort(key=lambda x: x.sku, reverse=(sort_order == 'desc'))
    elif sort_by == 'order_number':
        unique_items.sort(key=lambda x: x.order.number, reverse=(sort_order == 'desc'))
    elif sort_by == 'category':
        unique_items.sort(key=lambda x: x.category, reverse=(sort_order == 'desc'))
    else:  # picked_at (default)
        unique_items.sort(
            key=lambda x: x.pick_events.latest('timestamp').timestamp if x.pick_events.exists() else x.updated_at,
            reverse=(sort_order == 'desc')
        )
    
    # Build response with pick event details
    result = []
    for item in unique_items:
        # Get latest pick event for user info
        latest_pick = item.pick_events.order_by('-timestamp').first()
        
        item_data = {
            'id': item.id,
            'order_id': item.order.id,
            'order_number': item.order.number,
            'customer_name': item.order.customer_name,
            # Where this item was dropped, so the packer can find it
            'bin_label': item.order.current_bin.label if item.order.current_bin_id else None,
            'bin_kind': item.order.current_bin.kind if item.order.current_bin_id else None,
            'sku': item.sku,
            'title': item.title,
            'category': item.category,
            'subcategory': item.product.subcategory if item.product else '',
            'vendor_name': item.product.vendor_name if item.product else '',
            'variation_details': item.product.variation_details if item.product else '',
            'image_url': item.image_url,
            'qty_ordered': item.qty_ordered,
            'qty_picked': item.qty_picked,
            'qty_short': item.qty_short,
            'qty_remaining': item.qty_remaining,
            'book_binding': item.book_binding,
            'book_binding_detail': item.book_binding_detail,
            'picked_by': latest_pick.user.username if latest_pick and latest_pick.user else 'Unknown',
            'picked_by_id': latest_pick.user.id if latest_pick and latest_pick.user else None,
            'picked_at': latest_pick.timestamp if latest_pick else item.updated_at,
            'created_at': item.created_at,
        }
        result.append(item_data)
    
    return Response(result)


@extend_schema(
    request=PickActionSerializer,
    responses={200: {'message': 'string', 'affected_orders': 'array'}}
)
@api_view(['POST'])
@permission_classes([IsAdminOrPicker])
def pick_action_view(request):
    """
    Pick items for a given SKU with FIFO allocation
    Allocates to oldest outstanding orders first
    """
    serializer = PickActionSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    sku = serializer.validated_data['sku']
    qty = serializer.validated_data['qty']
    notes = serializer.validated_data.get('notes', '')
    
    success, message, affected_order_ids, allocations = PickService.pick_items(
        sku=sku,
        qty=qty,
        user=request.user,
        notes=notes
    )
    
    if success:
        return Response({
            'message': message,
            'affected_orders': affected_order_ids,
            # Per-order breakdown so the picker knows which bin each unit goes in
            'allocations': allocations,
        })
    else:
        return Response(
            {'error': message},
            status=status.HTTP_400_BAD_REQUEST
        )


@extend_schema(
    request=NotInStockActionSerializer,
    responses={200: {'message': 'string', 'affected_orders': 'array'}}
)
@api_view(['POST'])
@permission_classes([IsAdminOrPicker])
def not_in_stock_action_view(request):
    """
    Mark items as not in stock for specific orders
    Creates stock exception records
    """
    serializer = NotInStockActionSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    sku = serializer.validated_data['sku']
    allocations = serializer.validated_data['allocations']
    notes = serializer.validated_data.get('notes', '')
    
    success, message, affected_order_ids = StockExceptionService.mark_not_in_stock(
        sku=sku,
        allocations=allocations,
        user=request.user,
        notes=notes
    )
    
    if success:
        return Response({
            'message': message,
            'affected_orders': affected_order_ids
        })
    else:
        return Response(
            {'error': message},
            status=status.HTTP_400_BAD_REQUEST
        )


# ============================================================================
# Ready to Pack Views
# ============================================================================

@extend_schema(
    responses={200: OrderSerializer(many=True)}
)
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def ready_to_pack_list_view(request):
    """Get list of orders ready to pack with items"""
    orders = Order.objects.filter(
        ready_to_pack=True,
        status='ready_to_pack'
    ).select_related('current_bin').prefetch_related('items').order_by('created_at')

    serializer = OrderSerializer(orders, many=True)
    return Response(serializer.data)


@extend_schema(
    responses={200: OrderSerializer}
)
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def order_detail_view(request, order_id):
    """Get detailed order information including all items"""
    try:
        order = Order.objects.prefetch_related('items').get(id=order_id)
        serializer = OrderSerializer(order)
        return Response(serializer.data)
    except Order.DoesNotExist:
        return Response(
            {'error': 'Order not found'},
            status=status.HTTP_404_NOT_FOUND
        )


@extend_schema(
    request=MarkPackedSerializer,
    responses={200: {'message': 'string'}}
)
@api_view(['POST'])
@permission_classes([IsAdminOrPacker])
def mark_packed_view(request, order_id):
    """Mark an order shipment as packed and advance to next shipment if applicable"""
    try:
        order = Order.objects.get(id=order_id)
        
        if not order.ready_to_pack:
            return Response(
                {'error': 'Order is not ready to pack'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Check if this is the last shipment
        if order.current_shipment >= order.total_shipments:
            # Last shipment - mark order as fully packed
            order.status = 'packed'
            order.packed_at = timezone.now()
            order.packed_by = request.user
            order.save(update_fields=['status', 'packed_at', 'packed_by', 'updated_at'])

            # Goods have left the bin — free the space and let the next order in
            BinService.release(order, reason='packed')
            BinService.admit_orders()

            logger.info(f"Order {order.number} fully packed (shipment {order.current_shipment} of {order.total_shipments})")
            
            return Response({
                'message': f'Order {order.number} marked as packed (all {order.total_shipments} shipments complete)'
            })
        else:
            # Not the last shipment - advance to next shipment
            current_shipment = order.current_shipment
            order.current_shipment += 1
            order.status = 'picking'  # Back to picking for next shipment
            order.ready_to_pack = False
            order.save(update_fields=['current_shipment', 'status', 'ready_to_pack', 'updated_at'])

            # This shipment's goods are gone; the next batch needs its own space.
            # Re-bin immediately so the order keeps its place at the front.
            BinService.release(order, reason='shipment packed')
            BinService.assign(order, user=request.user)
            BinService.admit_orders()

            logger.info(
                f"Order {order.number} shipment {current_shipment} of {order.total_shipments} packed. "
                f"Advanced to shipment {order.current_shipment}"
            )
            
            return Response({
                'message': f'Shipment {current_shipment} of {order.total_shipments} packed. Order advanced to shipment {order.current_shipment}',
                'next_shipment': order.current_shipment,
                'total_shipments': order.total_shipments
            })
        
    except Order.DoesNotExist:
        return Response(
            {'error': 'Order not found'},
            status=status.HTTP_404_NOT_FOUND
        )


@extend_schema(
    parameters=[
        OpenApiParameter('from_date', str, description='Filter from date (YYYY-MM-DD)'),
        OpenApiParameter('to_date', str, description='Filter to date (YYYY-MM-DD)'),
        OpenApiParameter('search', str, description='Search by order number'),
    ],
    responses={200: OrderListSerializer(many=True)}
)
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def packed_orders_list_view(request):
    """Get list of packed orders with optional filters"""
    from_date = request.query_params.get('from_date')
    to_date = request.query_params.get('to_date')
    search = request.query_params.get('search', '').strip()
    
    # Packed and shipped are both "finished" from the floor's point of view.
    # An order confirmed shipped by ShipStation never passes through a packer
    # pressing the button, so filtering on 'packed' alone would hide it.
    orders = Order.objects.filter(status__in=['packed', 'shipped']).order_by('-packed_at')
    
    # Apply date filters
    if from_date:
        try:
            from_date_obj = datetime.strptime(from_date, '%Y-%m-%d')
            orders = orders.filter(packed_at__gte=from_date_obj)
        except ValueError:
            pass
    
    if to_date:
        try:
            to_date_obj = datetime.strptime(to_date, '%Y-%m-%d') + timedelta(days=1)
            orders = orders.filter(packed_at__lt=to_date_obj)
        except ValueError:
            pass
    
    # Apply search filter
    if search:
        orders = orders.filter(
            Q(number__icontains=search) |
            Q(external_order_id__icontains=search) |
            Q(customer_name__icontains=search)
        )
    
    serializer = OrderListSerializer(orders, many=True)
    return Response(serializer.data)


# ============================================================================
# Out of Stock Views
# ============================================================================

@extend_schema(
    parameters=[
        OpenApiParameter('resolved', bool, description='Filter by resolved status'),
        OpenApiParameter('from_date', str, description='Filter from date (YYYY-MM-DD)'),
        OpenApiParameter('to_date', str, description='Filter to date (YYYY-MM-DD)'),
    ],
    responses={200: StockExceptionSerializer(many=True)}
)
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def stock_exceptions_list_view(request):
    """Get list of stock exceptions with optional filters"""
    resolved = request.query_params.get('resolved')
    from_date = request.query_params.get('from_date')
    to_date = request.query_params.get('to_date')
    
    # Convert string to boolean
    if resolved is not None:
        resolved = resolved.lower() == 'true'
    
    # Parse dates
    from_date_obj = None
    to_date_obj = None
    
    if from_date:
        try:
            from_date_obj = datetime.strptime(from_date, '%Y-%m-%d')
        except ValueError:
            pass
    
    if to_date:
        try:
            to_date_obj = datetime.strptime(to_date, '%Y-%m-%d') + timedelta(days=1)
        except ValueError:
            pass
    
    exceptions = StockExceptionService.get_stock_exceptions(
        resolved=resolved,
        from_date=from_date_obj,
        to_date=to_date_obj
    )
    
    serializer = StockExceptionSerializer(exceptions, many=True)
    return Response(serializer.data)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def stock_exceptions_export_view(request):
    """Export stock exceptions to CSV, respecting active filters from the UI"""
    # Always export unresolved exceptions only
    exceptions = StockException.objects.filter(na_cancel=False,resolved=False).order_by('-timestamp')

    # --- Date range filter ---
    from_date = request.query_params.get('from_date')
    to_date = request.query_params.get('to_date')

    if from_date:
        try:
            from_date_obj = datetime.strptime(from_date, '%Y-%m-%d')
            exceptions = exceptions.filter(timestamp__gte=from_date_obj)
        except ValueError:
            pass

    if to_date:
        try:
            # to_date is exclusive (same as frontend: shortageDate < startOfToday)
            to_date_obj = datetime.strptime(to_date, '%Y-%m-%d')
            exceptions = exceptions.filter(timestamp__lt=to_date_obj)
        except ValueError:
            pass

    # --- Status filter ---
    status_filter = request.query_params.get('status_filter')
    if status_filter == 'ordered':
        exceptions = exceptions.filter(ordered_from_company=True)
    elif status_filter == 'na_cancel':
        exceptions = exceptions.filter(na_cancel=True)
    elif status_filter == 'remaining':
        exceptions = exceptions.filter(ordered_from_company=False, na_cancel=False)

    # --- Minimum days old filter ---
    min_days_old = request.query_params.get('min_days_old')
    if min_days_old:
        try:
            min_days = int(min_days_old)
            if min_days > 0:
                cutoff = timezone.now() - timedelta(days=min_days)
                exceptions = exceptions.filter(timestamp__lte=cutoff)
        except ValueError:
            pass

    # --- Search filter ---
    search = request.query_params.get('search', '').strip()
    if search:
        # Find SKUs whose product has a matching vendor name
        vendor_skus = Product.objects.filter(
            vendor_name__icontains=search
        ).values_list('sku', flat=True)

        exceptions = exceptions.filter(
            Q(sku__icontains=search) |
            Q(product_title__icontains=search) |
            Q(order_numbers__icontains=search) |
            Q(sku__in=vendor_skus)
        )

    csv_content = NotificationService.export_exceptions_to_csv(exceptions)

    response = HttpResponse(csv_content, content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="stock_exceptions.csv"'
    return response


@extend_schema(
    request=SendNotificationSerializer,
    responses={200: {'message': 'string'}}
)
@api_view(['POST'])
@permission_classes([IsAdmin])
def send_notification_view(request):
    """Send out-of-stock notification via email or SMS"""
    serializer = SendNotificationSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    channel = serializer.validated_data['channel']
    recipients = serializer.validated_data.get('recipients')
    custom_message = serializer.validated_data.get('message')
    
    # Get unresolved exceptions
    exceptions = StockException.objects.filter(resolved=False)
    
    if channel == 'email':
        success, message = NotificationService.send_email_notification(
            recipients=recipients,
            message=custom_message,
            exceptions=exceptions
        )
    else:  # SMS
        success, message = NotificationService.send_sms_notification(
            recipients=recipients,
            message=custom_message,
            exceptions=exceptions
        )
    
    if success:
        return Response({'message': message})
    else:
        return Response(
            {'error': message},
            status=status.HTTP_400_BAD_REQUEST
        )


# ============================================================================
# Item Issue Views (inaccurate catalog data reported from the pick list)
# ============================================================================

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def item_issue_fields_view(request):
    """
    Get the reportable fields and their ready-made notes.
    Drives the "Report Inaccurate Info" dialog on the pick list.
    """
    return Response([
        {
            'field': key,
            'label': label,
            'preset_notes': ItemIssue.PRESET_NOTES.get(key, []),
        }
        for key, label in ItemIssue.FIELD_CHOICES
    ])


@extend_schema(
    request=ItemIssueCreateSerializer,
    responses={200: ItemIssueSerializer(many=True)}
)
@api_view(['POST'])
@permission_classes([IsAuthenticated])
def report_item_issue_view(request):
    """
    Report one or more inaccurate fields for a SKU.

    Re-reporting a field that is already open bumps its report_count and keeps
    the newest note, so the export stays one row per real problem.
    """
    serializer = ItemIssueCreateSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    sku = serializer.validated_data['sku'].strip()
    entries = serializer.validated_data['issues']

    product = Product.objects.filter(sku=sku).first()
    if not product:
        return Response(
            {'error': f'No product found for SKU: {sku}'},
            status=status.HTTP_404_NOT_FOUND
        )

    created_count = 0
    updated_count = 0
    results = []

    with transaction.atomic():
        for entry in entries:
            field = entry['field']
            note = (entry.get('note') or '').strip()

            existing = ItemIssue.objects.filter(
                sku=sku, field=field, status='open'
            ).order_by('-created_at').first()

            if existing:
                existing.report_count += 1
                if note:
                    existing.note = note
                existing.reported_by = request.user
                existing.save(update_fields=['report_count', 'note', 'reported_by', 'updated_at'])
                results.append(existing)
                updated_count += 1
                logger.info(
                    f"{request.user.username} re-reported {field} issue on {sku} "
                    f"(now {existing.report_count} reports)"
                )
            else:
                issue = ItemIssue.objects.create(
                    product=product,
                    sku=sku,
                    title=product.title,
                    category=product.category or '',
                    subcategory=product.subcategory or '',
                    vendor_name=product.vendor_name or '',
                    image_url=product.image_url,
                    book_binding=product.book_binding,
                    field=field,
                    note=note,
                    reported_by=request.user,
                )
                results.append(issue)
                created_count += 1
                logger.info(f"{request.user.username} reported {field} issue on {sku}: {note}")

    parts = []
    if created_count:
        parts.append(f"{created_count} new issue{'' if created_count == 1 else 's'} reported")
    if updated_count:
        parts.append(f"{updated_count} existing issue{'' if updated_count == 1 else 's'} updated")

    return Response({
        'message': f"{sku}: " + ", ".join(parts),
        'created': created_count,
        'updated': updated_count,
        'issues': ItemIssueSerializer(results, many=True).data,
    })


@extend_schema(
    parameters=[
        OpenApiParameter('status', str, description='Filter by status (open, fixed, dismissed, all)'),
        OpenApiParameter('field', str, description='Filter by reported field'),
        OpenApiParameter('search', str, description='Search by SKU, title, vendor or note'),
        OpenApiParameter('from_date', str, description='Filter from date (YYYY-MM-DD)'),
        OpenApiParameter('to_date', str, description='Filter to date (YYYY-MM-DD)'),
    ],
    responses={200: ItemIssueSerializer(many=True)}
)
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def item_issues_list_view(request):
    """Get reported item issues with optional filters"""
    issues = _filter_item_issues(request)
    serializer = ItemIssueSerializer(issues, many=True)
    return Response(serializer.data)


def _filter_item_issues(request):
    """Shared filtering for the item issues list and its CSV export"""
    issues = ItemIssue.objects.select_related('reported_by', 'resolved_by').all()

    status_filter = request.query_params.get('status', 'open')
    if status_filter and status_filter != 'all':
        issues = issues.filter(status=status_filter)

    field_filter = request.query_params.get('field')
    if field_filter and field_filter != 'all':
        issues = issues.filter(field=field_filter)

    from_date = request.query_params.get('from_date')
    if from_date:
        try:
            issues = issues.filter(created_at__gte=datetime.strptime(from_date, '%Y-%m-%d'))
        except ValueError:
            pass

    to_date = request.query_params.get('to_date')
    if to_date:
        try:
            issues = issues.filter(
                created_at__lt=datetime.strptime(to_date, '%Y-%m-%d') + timedelta(days=1)
            )
        except ValueError:
            pass

    search = request.query_params.get('search', '').strip()
    if search:
        issues = issues.filter(
            Q(sku__icontains=search) |
            Q(title__icontains=search) |
            Q(vendor_name__icontains=search) |
            Q(note__icontains=search)
        )

    return issues.order_by('-created_at')


@extend_schema(
    request=ItemIssueStatusSerializer,
    responses={200: ItemIssueSerializer}
)
@api_view(['POST'])
@permission_classes([IsAuthenticated])
def update_item_issue_status_view(request, issue_id):
    """Mark a reported issue as fixed, dismissed, or reopen it"""
    try:
        issue = ItemIssue.objects.get(id=issue_id)
    except ItemIssue.DoesNotExist:
        return Response({'error': 'Issue not found'}, status=status.HTTP_404_NOT_FOUND)

    serializer = ItemIssueStatusSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    new_status = serializer.validated_data['status']
    notes = serializer.validated_data.get('resolution_notes', '')

    if new_status == 'open':
        issue.reopen()
    else:
        issue.mark_resolved(request.user, status=new_status, notes=notes)

    logger.info(f"{request.user.username} set issue {issue.id} ({issue.sku}) to {new_status}")

    return Response({
        'message': f'{issue.sku} - {issue.get_field_display()} marked as {issue.get_status_display()}',
        'issue': ItemIssueSerializer(issue).data,
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def item_issues_export_view(request):
    """Export reported item issues to CSV (opens directly in Excel)"""
    import csv
    from io import StringIO

    issues = _filter_item_issues(request)

    output = StringIO()
    writer = csv.writer(output)
    writer.writerow([
        'SKU',
        'Product Title',
        'Problem With',
        'Details',
        'Times Reported',
        'Category',
        'Subcategory',
        'Vendor',
        'Book Binding',
        'Image URL',
        'Reported By',
        'Reported At',
        'Status',
        'Resolved By',
        'Resolved At',
        'Resolution Notes',
    ])

    for issue in issues:
        writer.writerow([
            issue.sku,
            issue.title,
            issue.get_field_display(),
            issue.note,
            issue.report_count,
            issue.category,
            issue.subcategory,
            issue.vendor_name,
            'Yes' if issue.book_binding else 'No',
            issue.image_url or '',
            issue.reported_by.username if issue.reported_by else 'Unknown',
            issue.created_at.strftime('%Y-%m-%d %H:%M:%S'),
            issue.get_status_display(),
            issue.resolved_by.username if issue.resolved_by else '',
            issue.resolved_at.strftime('%Y-%m-%d %H:%M:%S') if issue.resolved_at else '',
            issue.resolution_notes,
        ])

    response = HttpResponse(output.getvalue(), content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="inaccurate_items.csv"'
    return response


# ============================================================================
# Admin Views
# ============================================================================

KIOSK_EXTERNAL_ID_PREFIX = 'KIOSK-'
STAFF_EXTERNAL_ID_PREFIX = 'STAFF-'
_ALLOWED_PREFIXES = (KIOSK_EXTERNAL_ID_PREFIX, STAFF_EXTERNAL_ID_PREFIX)


@extend_schema(exclude=True)
@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
def kiosk_order_import_view(request):
    """
    Receive a kiosk-style order from the website-scraper service and create a
    matching Order/OrderItem so the order shows up in the pick list.

    Two modes (controlled by the `out_of_stock` payload flag):

    * `out_of_stock=True` (default) — used for the "confirmed kiosk order"
      flow from the scraper admin page. Each line is created with
      `qty_short = qty_ordered` and a `StockException` is opened so the
      warehouse team can resolve it the same way they'd handle a manual
      "Not in Stock" click.

    * `out_of_stock=False` — used for the staff cart flow. Items are normal
      pickable lines with `qty_short = 0`; no StockException is created.

    The `external_order_id_prefix` field on the payload (`KIOSK-` or
    `STAFF-`) controls which prefix is applied to the unique
    `external_order_id`. The auto-pack sweep in order_import_service excludes
    both prefixes so neither flow gets accidentally closed.

    Auth: static token in `X-API-Key` (or `Authorization: Bearer <token>`)
    matching settings.KIOSK_IMPORT_TOKEN.

    Idempotent: if an order with the same external_order_id already exists,
    the request is a no-op and returns status="skipped".
    """
    expected_token = getattr(django_settings, 'KIOSK_IMPORT_TOKEN', '')
    if not expected_token:
        logger.error("KIOSK_IMPORT_TOKEN is not configured")
        return Response({'error': 'Import endpoint not configured'}, status=503)

    provided = request.headers.get('X-API-Key') or ''
    if not provided:
        auth = request.headers.get('Authorization', '')
        if auth.startswith('Bearer '):
            provided = auth[len('Bearer '):]
    if provided != expected_token:
        return Response({'error': 'Invalid or missing API token'}, status=401)

    data = request.data or {}
    kiosk_order_id = data.get('kiosk_order_id')
    if kiosk_order_id in (None, ''):
        return Response({'error': 'kiosk_order_id is required'}, status=400)

    prefix = data.get('external_order_id_prefix') or KIOSK_EXTERNAL_ID_PREFIX
    if prefix not in _ALLOWED_PREFIXES:
        return Response(
            {'error': f'external_order_id_prefix must be one of {list(_ALLOWED_PREFIXES)}'},
            status=400,
        )

    out_of_stock = data.get('out_of_stock')
    if out_of_stock is None:
        out_of_stock = True
    out_of_stock = bool(out_of_stock)

    external_order_id = f"{prefix}{kiosk_order_id}"

    existing = Order.objects.filter(external_order_id=external_order_id).first()
    if existing:
        return Response({
            'status': 'skipped',
            'reason': 'duplicate',
            'order_id': existing.id,
            'external_order_id': external_order_id,
        })

    customer_name = (data.get('customer_name') or '').strip() or 'Kiosk Customer'
    items = data.get('items') or []
    if not items:
        return Response({'error': 'At least one item is required'}, status=400)

    with transaction.atomic():
        order = Order.objects.create(
            external_order_id=external_order_id,
            number=str(data.get('number') or external_order_id),
            customer_name=customer_name,
            status='open',
        )

        created_items = 0
        stock_exceptions_created = 0
        for raw in items:
            title = (raw.get('title') or '').strip() or 'Unknown Item'
            raw_sku = raw.get('sku')
            sku = str(raw_sku).strip() if raw_sku not in (None, '') else ''
            if not sku:
                sku = f"NO_SKU_{title[:20].replace(' ', '_').upper()}"

            try:
                quantity = int(raw.get('quantity') or 1)
            except (TypeError, ValueError):
                quantity = 1
            if quantity < 1:
                quantity = 1

            product, _ = Product.objects.get_or_create(
                sku=sku,
                defaults={
                    'title': title,
                    'category': raw.get('category') or 'Kiosk Orders',
                    'subcategory': raw.get('subcategory') or '',
                    'vendor_name': raw.get('vendor_name') or '',
                    'image_url': raw.get('image_url') or None,
                },
            )

            # When out_of_stock=True (legacy "confirmed kiosk order" flow), the
            # line ships as a pre-shortage with a matching StockException so the
            # warehouse team can decide what to do. When out_of_stock=False
            # (staff cart flow) the line is a normal pickable item.
            OrderItem.objects.create(
                order=order,
                product=product,
                sku=product.sku,
                title=title,
                category=product.category,
                image_url=raw.get('image_url') or product.image_url,
                qty_ordered=quantity,
                qty_short=quantity if out_of_stock else 0,
            )
            created_items += 1

            if out_of_stock:
                StockException.objects.create(
                    sku=product.sku,
                    product_title=title,
                    category=product.category,
                    qty_short=quantity,
                    order_numbers=[order.number],
                    reported_by=None,
                    notes='Auto-marked out of stock: kiosk order import',
                )
                stock_exceptions_created += 1

    # Kiosk orders are placed with the customer standing there, so put them on
    # the floor now rather than leaving them until the next sync
    ProductionService.auto_open_jobs()
    BinService.admit_orders()

    logger.info(
        "Imported kiosk order %s as Order #%s (%d item%s, %d stock exception%s, out_of_stock=%s)",
        external_order_id, order.id,
        created_items, '' if created_items == 1 else 's',
        stock_exceptions_created, '' if stock_exceptions_created == 1 else 's',
        out_of_stock,
    )

    return Response({
        'status': 'created',
        'order_id': order.id,
        'external_order_id': external_order_id,
        'items_created': created_items,
        'stock_exceptions_created': stock_exceptions_created,
    }, status=201)


@api_view(['POST'])
@permission_classes([IsAdmin])
def sync_now_view(request):
    """Manually trigger order sync from external API"""
    service = OrderImportService(triggered_by=request.user)
    success, message, stats = service.sync_orders()
    
    if success:
        return Response({
            'message': message,
            'stats': stats
        })
    else:
        return Response(
            {'error': message, 'stats': stats},
            status=status.HTTP_400_BAD_REQUEST
        )


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def sync_status_view(request):
    """Get last sync status"""
    config = APIConfiguration.get_config()
    
    return Response({
        'last_sync_at': config.last_sync_at,
        'last_sync_status': config.last_sync_status,
        'last_sync_message': config.last_sync_message,
        'auto_sync_enabled': config.auto_sync_enabled,
        'sync_interval_minutes': config.sync_interval_minutes,
    })


@api_view(['GET', 'PUT'])
@permission_classes([IsSuperadmin])
def api_configuration_view(request):
    """Get or update API configuration (Superadmin only)"""
    config = APIConfiguration.get_config()
    
    if request.method == 'GET':
        serializer = APIConfigurationSerializer(config)
        return Response(serializer.data)
    
    elif request.method == 'PUT':
        serializer = APIConfigurationSerializer(config, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


@api_view(['GET', 'PUT'])
@permission_classes([IsSuperadmin])
def email_sms_settings_view(request):
    """Get or update email/SMS settings (Superadmin only)"""
    settings_obj = EmailSMSSettings.get_settings()
    
    if request.method == 'GET':
        serializer = EmailSMSSettingsSerializer(settings_obj)
        return Response(serializer.data)
    
    elif request.method == 'PUT':
        serializer = EmailSMSSettingsSerializer(settings_obj, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


@api_view(['POST'])
@permission_classes([IsSuperadmin])
def test_email_view(request):
    """Test email configuration (Superadmin only)"""
    success, message = NotificationService.test_email_settings()
    if success:
        return Response({'message': message})
    else:
        return Response({'error': message}, status=status.HTTP_400_BAD_REQUEST)


@api_view(['POST'])
@permission_classes([IsSuperadmin])
def test_sms_view(request):
    """Test SMS configuration (Superadmin only)"""
    success, message = NotificationService.test_sms_settings()
    if success:
        return Response({'message': message})
    else:
        return Response({'error': message}, status=status.HTTP_400_BAD_REQUEST)


# ============================================================================
# User Management Views (Admin only)
# ============================================================================

class UserViewSet(viewsets.ModelViewSet):
    """ViewSet for user management (Admin or Superadmin only)"""
    queryset = User.objects.all()
    permission_classes = [IsAdminOrSuperadmin]
    
    def get_serializer_class(self):
        if self.action == 'create':
            return UserCreateSerializer
        return UserSerializer
    
    def perform_create(self, serializer):
        serializer.save()
    
    @action(detail=True, methods=['post'], permission_classes=[IsAdminOrSuperadmin])
    def reset_password(self, request, pk=None):
        """Reset user password (Admin/Superadmin only)"""
        user = self.get_object()
        new_password = request.data.get('new_password')
        
        if not new_password:
            return Response(
                {'error': 'new_password is required'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        if len(new_password) < 8:
            return Response(
                {'error': 'Password must be at least 8 characters'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        user.set_password(new_password)
        user.save()
        
        return Response({
            'message': f'Password reset successfully for user {user.username}'
        })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def change_password_view(request):
    """Change own password (All authenticated users)"""
    current_password = request.data.get('current_password')
    new_password = request.data.get('new_password')
    
    if not current_password or not new_password:
        return Response(
            {'error': 'current_password and new_password are required'},
            status=status.HTTP_400_BAD_REQUEST
        )
    
    if not request.user.check_password(current_password):
        return Response(
            {'error': 'Current password is incorrect'},
            status=status.HTTP_400_BAD_REQUEST
        )
    
    if len(new_password) < 8:
        return Response(
            {'error': 'Password must be at least 8 characters'},
            status=status.HTTP_400_BAD_REQUEST
        )
    
    request.user.set_password(new_password)
    request.user.save()
    
    return Response({
        'message': 'Password changed successfully'
    })


@api_view(['POST'])
@permission_classes([IsAdminOrSuperadmin])
def revert_to_picking_view(request, order_id):
    """Revert order from ready-to-pack to picking (Admin/Superadmin only)"""
    try:
        order = Order.objects.prefetch_related('items').get(id=order_id)
        
        if order.status not in ['ready_to_pack', 'packed', 'shipped']:
            return Response(
                {'error': 'Order must be in ready-to-pack, packed or shipped status'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Reset order status
        order.status = 'open'
        order.ready_to_pack = False
        order.packed_at = None
        order.packed_by = None
        # Clear the shipping record too, otherwise a reverted order still looks
        # despatched and the next ShipStation poll has nothing to correct.
        order.shipped_at = None
        order.tracking_number = ''
        order.carrier = ''
        
        # Reset all items to unpicked state
        for item in order.items.all():
            item.qty_picked = 0
            item.save(update_fields=['qty_picked', 'updated_at'])
        
        order.save(update_fields=['status', 'ready_to_pack', 'packed_at', 'packed_by', 'updated_at'])

        # Back on the floor, so it needs somewhere to go again
        bin_obj, bin_message = BinService.assign(order, user=request.user)

        return Response({
            'message': f'Order {order.number} reverted to picking state',
            'bin': bin_obj.label if bin_obj else None,
            'bin_message': bin_message,
        })
        
    except Order.DoesNotExist:
        return Response(
            {'error': 'Order not found'},
            status=status.HTTP_404_NOT_FOUND
        )


@extend_schema(
    request={
        'application/json': {
            'type': 'object',
            'properties': {
                'qty': {'type': 'integer', 'description': 'Quantity to revert (optional, defaults to all picked)'},
            }
        }
    },
    responses={200: {'message': 'string'}}
)
@api_view(['POST'])
@permission_classes([IsAdminOrPicker])
def revert_picked_item_view(request, item_id):
    """
    Revert picked item back to pick list (undo pick action)
    Can revert all or partial quantity
    """
    try:
        item = OrderItem.objects.select_related('order').get(id=item_id)
        
        # Check if item has been picked
        if item.qty_picked == 0:
            return Response(
                {'error': 'Item has no picked quantity to revert'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Check if order is already packed or gone out the door
        if item.order.status in ('packed', 'shipped'):
            return Response(
                {'error': 'Cannot revert items from packed or shipped orders'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Check if order is ready to pack
        if item.order.ready_to_pack:
            return Response(
                {'error': 'Cannot revert items from orders that are ready to pack. Please revert the order first.'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Get quantity to revert (default to all picked)
        qty_to_revert = request.data.get('qty', item.qty_picked)
        
        if qty_to_revert <= 0:
            return Response(
                {'error': 'Quantity must be greater than 0'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        if qty_to_revert > item.qty_picked:
            return Response(
                {'error': f'Cannot revert {qty_to_revert} items. Only {item.qty_picked} have been picked.'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Revert the quantity
        item.qty_picked -= qty_to_revert
        item.save(update_fields=['qty_picked', 'updated_at'])
        
        # Delete or update pick events (for audit trail, we might want to keep them but mark as reverted)
        # For now, we'll keep the pick events as-is for audit purposes
        
        logger.info(
            f"Reverted {qty_to_revert}x {item.sku} from order {item.order.number} "
            f"by {request.user.username}"
        )
        
        message = f'Reverted {qty_to_revert}x {item.sku} back to pick list'
        if item.qty_picked > 0:
            message += f' ({item.qty_picked} still picked)'
        
        return Response({
            'message': message,
            'item_id': item.id,
            'sku': item.sku,
            'qty_picked': item.qty_picked,
            'qty_remaining': item.qty_remaining
        })
        
    except OrderItem.DoesNotExist:
        return Response(
            {'error': 'Item not found'},
            status=status.HTTP_404_NOT_FOUND
        )


@api_view(['POST'])
@permission_classes([IsAdminOrSuperadmin])
def change_order_state_view(request, order_id):
    """Change order state (Admin/Superadmin only)"""
    try:
        order = Order.objects.get(id=order_id)
        new_state = request.data.get('state')
        
        if not new_state:
            return Response(
                {'error': 'state parameter is required'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        if new_state not in ['open', 'ready_to_pack', 'packed']:
            return Response(
                {'error': 'Invalid state. Must be: open, ready_to_pack, or packed'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Update order state
        order.status = new_state
        
        if new_state == 'ready_to_pack':
            order.ready_to_pack = True
            order.packed_at = None
            order.packed_by = None
        elif new_state == 'packed':
            order.ready_to_pack = True
            if not order.packed_at:
                order.packed_at = timezone.now()
            if not order.packed_by:
                order.packed_by = request.user
        else:  # open
            order.ready_to_pack = False
            order.packed_at = None
            order.packed_by = None
        
        order.save(update_fields=['status', 'ready_to_pack', 'packed_at', 'packed_by', 'updated_at'])

        # Keep bin occupancy honest when state is changed by hand
        if new_state == 'packed':
            BinService.release(order, reason='state set to packed')
            BinService.admit_orders()
        elif not order.current_bin_id:
            BinService.assign(order, user=request.user)

        return Response({
            'message': f'Order {order.number} state changed to {new_state}'
        })
        
    except Order.DoesNotExist:
        return Response(
            {'error': 'Order not found'},
            status=status.HTTP_404_NOT_FOUND
        )


# ============================================================================
# Additional ViewSets
# ============================================================================

class SyncLogViewSet(viewsets.ReadOnlyModelViewSet):
    """ViewSet for viewing sync logs"""
    queryset = SyncLog.objects.all().order_by('-started_at')
    serializer_class = SyncLogSerializer
    permission_classes = [IsAuthenticated]


class PickEventViewSet(viewsets.ReadOnlyModelViewSet):
    """ViewSet for viewing pick events (audit log)"""
    queryset = PickEvent.objects.all().order_by('-timestamp')
    serializer_class = PickEventSerializer
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        queryset = super().get_queryset()
        
        # Filter by date range if provided
        from_date = self.request.query_params.get('from_date')
        to_date = self.request.query_params.get('to_date')
        
        if from_date:
            try:
                from_date_obj = datetime.strptime(from_date, '%Y-%m-%d')
                queryset = queryset.filter(timestamp__gte=from_date_obj)
            except ValueError:
                pass
        
        if to_date:
            try:
                to_date_obj = datetime.strptime(to_date, '%Y-%m-%d') + timedelta(days=1)
                queryset = queryset.filter(timestamp__lt=to_date_obj)
            except ValueError:
                pass
        
        return queryset


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def resolve_stock_exception_view(request, exception_id):
    """Mark a stock exception as resolved (back in stock)"""
    success, message = StockExceptionService.resolve_exception(exception_id, request.user)
    
    if success:
        return Response({'message': message}, status=status.HTTP_200_OK)
    else:
        return Response({'error': message}, status=status.HTTP_404_NOT_FOUND)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def toggle_ordered_from_company_view(request, exception_id):
    """Toggle the ordered_from_company status for a stock exception"""
    try:
        exception = StockException.objects.get(id=exception_id)
        exception.ordered_from_company = not exception.ordered_from_company
        exception.save(update_fields=['ordered_from_company'])
        
        status_text = "ordered from company" if exception.ordered_from_company else "not ordered yet"
        return Response({
            'message': f'{exception.sku} marked as {status_text}',
            'ordered_from_company': exception.ordered_from_company
        }, status=status.HTTP_200_OK)
    except StockException.DoesNotExist:
        return Response(
            {'error': 'Stock exception not found'},
            status=status.HTTP_404_NOT_FOUND
        )


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def toggle_na_cancel_view(request, exception_id):
    """Toggle the na_cancel status for a stock exception"""
    try:
        exception = StockException.objects.get(id=exception_id)
        exception.na_cancel = not exception.na_cancel
        exception.save(update_fields=['na_cancel'])
        
        status_text = "N/A - Cancel" if exception.na_cancel else "active"
        
        # If marking as cancelled, check if affected orders are now ready to pack
        orders_made_ready = []
        if exception.na_cancel:
            # Get all affected orders
            affected_orders = Order.objects.filter(
                number__in=exception.order_numbers,
                ready_to_pack=False,
                status__in=['open', 'picking']
            )
            
            for order in affected_orders:
                # Check if order is now ready to pack
                if order.check_ready_to_pack():
                    order.mark_as_ready()
                    orders_made_ready.append(order.number)
                    logger.info(f"Order {order.number} is now ready to pack after marking {exception.sku} as cancelled")
        
        message = f'{exception.sku} marked as {status_text}'
        if orders_made_ready:
            message += f'. Orders now ready to pack: {", ".join(orders_made_ready)}'
        
        return Response({
            'message': message,
            'na_cancel': exception.na_cancel,
            'orders_made_ready': orders_made_ready
        }, status=status.HTTP_200_OK)
    except StockException.DoesNotExist:
        return Response(
            {'error': 'Stock exception not found'},
            status=status.HTTP_404_NOT_FOUND
        )


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_orders_for_sku_view(request, sku):
    """Get all orders that need a specific SKU (for not-in-stock dialog)"""
    try:
        # Get all open/picking orders (not packed) that have this SKU
        order_items = OrderItem.objects.filter(
            sku=sku,
            order__status__in=['open', 'picking'],
            order__ready_to_pack=False
        ).select_related('order').order_by('order__created_at')
        
        if not order_items.exists():
            return Response({'error': f'No open orders found for SKU: {sku}'}, status=status.HTTP_404_NOT_FOUND)
        
        orders_data = []
        for item in order_items:
            if item.qty_remaining > 0:  # Only show orders with remaining qty
                orders_data.append({
                    'order_id': item.order.id,
                    'order_number': item.order.number,
                    'customer_name': item.order.customer_name,
                    'qty_ordered': item.qty_ordered,
                    'qty_picked': item.qty_picked,
                    'qty_short': item.qty_short,
                    'qty_remaining': item.qty_remaining,
                    'created_at': item.order.created_at
                })
        
        if not orders_data:
            return Response({'error': f'All orders for SKU {sku} are already picked or marked short'}, status=status.HTTP_404_NOT_FOUND)
        
        return Response({
            'sku': sku,
            'total_remaining': sum(o['qty_remaining'] for o in orders_data),
            'orders': orders_data
        }, status=status.HTTP_200_OK)
        
    except Exception as e:
        logger.error(f"Error getting orders for SKU {sku}: {str(e)}")
        return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


# ============================================================================
# Order Status Views
# ============================================================================

@extend_schema(
    parameters=[
        OpenApiParameter('status', str, description='Filter by status (open, picking, ready_to_pack, packed)'),
        OpenApiParameter('search', str, description='Search by order number or customer name'),
    ],
    responses={200: OrderSerializer(many=True)}
)
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def order_status_list_view(request):
    """
    Get detailed order status with picking progress
    By default shows orders before ready-to-pack (open, picking)
    """
    status_filter = request.query_params.get('status', 'in_progress')
    search = request.query_params.get('search', '').strip()
    
    # Filter orders based on status
    if status_filter == 'in_progress':
        # Default: show all orders not yet ready to pack
        orders = Order.objects.filter(
            status__in=['open', 'picking'],
            ready_to_pack=False
        )
    elif status_filter == 'all':
        orders = Order.objects.all()
    else:
        orders = Order.objects.filter(status=status_filter)
    
    # Apply search filter
    if search:
        orders = orders.filter(
            Q(number__icontains=search) |
            Q(customer_name__icontains=search)
        )
    
    # Get orders with related items and pick events
    orders = orders.select_related('current_bin').prefetch_related(
        'items__product',
        'items__pick_events__user'
    ).order_by('created_at')
    
    # Build detailed response
    result = []
    for order in orders:
        items_data = []
        for item in order.items.all():
            # Get latest pick event for this item
            latest_pick = item.pick_events.order_by('-timestamp').first()
            
            items_data.append({
                'id': item.id,
                'sku': item.sku,
                'title': item.title,
                'category': item.category,
                'subcategory': item.product.subcategory if item.product else '',
                'vendor_name': item.product.vendor_name if item.product else '',
                'variation_details': item.product.variation_details if item.product else '',
                'image_url': item.image_url,
                'qty_ordered': item.qty_ordered,
                'qty_picked': item.qty_picked,
                'qty_short': item.qty_short,
                'qty_remaining': item.qty_remaining,
                'shipment_batch': item.shipment_batch,
                'book_binding': item.book_binding,
                'book_binding_detail': item.book_binding_detail,
                'picked_by': latest_pick.user.username if latest_pick and latest_pick.user else None,
                'picked_at': latest_pick.timestamp if latest_pick else None,
            })
        
        # Calculate order progress
        total_items = order.items.count()
        items_with_picks = order.items.filter(qty_picked__gt=0).count()
        items_with_shorts = order.items.filter(qty_short__gt=0).count()
        fully_picked_items = order.items.filter(qty_picked=F('qty_ordered')).count()
        
        result.append({
            'id': order.id,
            'number': order.number,
            'customer_name': order.customer_name,
            'status': order.status,
            'ready_to_pack': order.ready_to_pack,
            'total_shipments': order.total_shipments,
            'current_shipment': order.current_shipment,
            'created_at': order.created_at,
            'updated_at': order.updated_at,
            'customer_message': order.customer_message,
            'email_sent': order.email_sent,
            'bin_label': order.current_bin.label if order.current_bin_id else None,
            'bin_kind': order.current_bin.kind if order.current_bin_id else None,
            'items': items_data,
            'progress': {
                'total_items': total_items,
                'items_with_picks': items_with_picks,
                'items_with_shorts': items_with_shorts,
                'fully_picked_items': fully_picked_items,
                'completion_percent': int((fully_picked_items / total_items * 100)) if total_items > 0 else 0,
            }
        })
    
    return Response(result)


@extend_schema(
    request={
        'application/json': {
            'type': 'object',
            'properties': {
                'customer_message': {'type': 'string'},
                'email_sent': {'type': 'boolean'},
            }
        }
    },
    responses={200: {'message': 'string'}}
)
@api_view(['PATCH'])
@permission_classes([IsAuthenticated])
def update_order_message_view(request, order_id):
    """Update customer message and email sent status for an order"""
    try:
        order = Order.objects.get(id=order_id)
        
        customer_message = request.data.get('customer_message')
        email_sent = request.data.get('email_sent')
        
        if customer_message is not None:
            order.customer_message = customer_message
        
        if email_sent is not None:
            order.email_sent = email_sent
        
        order.save(update_fields=['customer_message', 'email_sent', 'updated_at'])
        
        return Response({
            'message': 'Order updated successfully',
            'customer_message': order.customer_message,
            'email_sent': order.email_sent
        })
        
    except Order.DoesNotExist:
        return Response(
            {'error': 'Order not found'},
            status=status.HTTP_404_NOT_FOUND
        )


# ============================================================================
# Order Splitting Views
# ============================================================================

@extend_schema(
    request=SplitOrderSerializer,
    responses={200: {'message': 'string', 'total_shipments': 'integer'}}
)
@api_view(['POST'])
@permission_classes([IsAuthenticated])
def split_order_view(request, order_id):
    """
    Split order into multiple shipments by assigning items to batches
    """
    try:
        order = Order.objects.prefetch_related('items').get(id=order_id)
        
        # Validate order can be split
        if order.ready_to_pack or order.status in ('packed', 'shipped'):
            return Response(
                {'error': 'Cannot split order that is already ready to pack, packed or shipped'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        serializer = SplitOrderSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        
        item_batches = serializer.validated_data['item_batches']
        
        # Validate all items belong to this order
        item_ids = [ib['item_id'] for ib in item_batches]
        order_item_ids = list(order.items.values_list('id', flat=True))
        
        invalid_items = set(item_ids) - set(order_item_ids)
        if invalid_items:
            return Response(
                {'error': f'Invalid item IDs: {invalid_items}'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Update item batch assignments
        max_batch = 1
        for item_batch in item_batches:
            item = OrderItem.objects.get(id=item_batch['item_id'])
            item.shipment_batch = item_batch['batch']
            item.save(update_fields=['shipment_batch', 'updated_at'])
            max_batch = max(max_batch, item_batch['batch'])
        
        # Update order shipment info
        order.total_shipments = max_batch
        order.current_shipment = 1
        order.save(update_fields=['total_shipments', 'current_shipment', 'updated_at'])
        
        # The current shipment is a different size now, so the reservation is stale
        BinService.resync_slots(order)
        BinService.admit_orders(user=request.user)

        logger.info(
            f"Order {order.number} split into {max_batch} shipments by {request.user.username}"
        )
        
        return Response({
            'message': f'Order split into {max_batch} shipments',
            'total_shipments': max_batch,
            'current_shipment': 1
        })
        
    except Order.DoesNotExist:
        return Response(
            {'error': 'Order not found'},
            status=status.HTTP_404_NOT_FOUND
        )
    except Exception as e:
        logger.error(f"Error splitting order {order_id}: {str(e)}")
        return Response(
            {'error': str(e)},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def unsplit_order_view(request, order_id):
    """
    Revert order split - reset all items to batch 1
    """
    try:
        order = Order.objects.prefetch_related('items').get(id=order_id)
        
        # Validate order can be unsplit
        if order.ready_to_pack or order.status in ('packed', 'shipped'):
            return Response(
                {'error': 'Cannot unsplit order that is already ready to pack, packed or shipped'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Reset all items to batch 1
        order.items.all().update(shipment_batch=1)
        
        # Reset order shipment info
        order.total_shipments = 1
        order.current_shipment = 1
        order.save(update_fields=['total_shipments', 'current_shipment', 'updated_at'])
        
        # Everything is back in one shipment; the reservation has to grow to match
        BinService.resync_slots(order)
        BinService.admit_orders(user=request.user)

        logger.info(f"Order {order.number} unsplit by {request.user.username}")
        
        return Response({
            'message': 'Order split reverted - all items reset to single shipment'
        })
        
    except Order.DoesNotExist:
        return Response(
            {'error': 'Order not found'},
            status=status.HTTP_404_NOT_FOUND
        )


# ============================================================================
# Bin Views
# ============================================================================

@extend_schema(responses={200: BinOverviewSerializer(many=True)})
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def bins_overview_view(request):
    """Every active bin and the orders sitting in it — the packer's map."""
    return Response(BinService.get_bin_overview())


@extend_schema(responses={200: BinStatsSerializer})
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def bins_stats_view(request):
    """How full the floor is, and how many orders are queued behind it."""
    return Response(BinService.get_stats())


@extend_schema(responses={200: {'admitted': 'integer', 'skipped': 'integer'}})
@api_view(['POST'])
@permission_classes([IsAdminOrPicker])
def bins_admit_view(request):
    """
    Pull waiting orders onto the floor until the bins are full.

    Runs automatically after packing and after each order sync; this endpoint
    is for when someone adds bins or wants to refill on demand.
    """
    result = BinService.admit_orders(user=request.user)
    result.update(BinService.get_stats())
    return Response(result)


@extend_schema(responses={200: {'message': 'string', 'bin': 'string'}})
@api_view(['POST'])
@permission_classes([IsAdminOrPicker])
def assign_bin_view(request, order_id):
    """Put a specific order on the floor, jumping the queue."""
    try:
        order = Order.objects.select_related('current_bin').get(id=order_id)
    except Order.DoesNotExist:
        return Response({'error': 'Order not found'}, status=status.HTTP_404_NOT_FOUND)

    bin_obj, message = BinService.assign(order, user=request.user)
    if bin_obj is None:
        return Response({'error': message}, status=status.HTTP_400_BAD_REQUEST)

    return Response({'message': message, 'bin': bin_obj.label, 'bin_kind': bin_obj.kind})


@extend_schema(responses={200: {'message': 'string'}})
@api_view(['POST'])
@permission_classes([IsAdminOrPacker])
def release_bin_view(request, order_id):
    """
    Take an order off the floor without packing it — for an order pulled for
    a problem. Frees the space and admits whatever is next in line.
    """
    try:
        order = Order.objects.select_related('current_bin').get(id=order_id)
    except Order.DoesNotExist:
        return Response({'error': 'Order not found'}, status=status.HTTP_404_NOT_FOUND)

    released = BinService.release(order, reason='released manually')
    BinService.admit_orders(user=request.user)

    return Response({
        'message': (f'Order {order.number} released from its bin'
                    if released else f'Order {order.number} was not in a bin'),
    })


# ============================================================================
# Production (Special Items) Views
# ============================================================================

@extend_schema(
    parameters=[
        OpenApiParameter('stage', str, description='waiting | in_progress | ready | cancelled'),
        OpenApiParameter('kind', str, description='stamp | engraving | binding | other'),
    ],
    responses={200: ProductionJobSerializer(many=True)}
)
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def production_list_view(request):
    """Special items currently being made — stamps, engraving, binding."""
    return Response(ProductionService.get_production_list(
        stage=request.query_params.get('stage') or None,
        kind=request.query_params.get('kind') or None,
    ))


@extend_schema(responses={200: ProductionStatsSerializer})
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def production_stats_view(request):
    """Counts for the Special Items screen."""
    return Response(ProductionService.get_stats())


@extend_schema(
    request=SendToProductionSerializer,
    responses={200: {'message': 'string'}}
)
@api_view(['POST'])
@permission_classes([IsAdminOrPicker])
def send_to_production_view(request):
    """
    Move an order line into production instead of marking it out of stock.

    Mostly a safety net: items whose product is flagged are opened
    automatically at import, so a picker rarely sees one. This covers the
    stragglers the catalogue rules miss.
    """
    serializer = SendToProductionSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    data = serializer.validated_data
    try:
        item = OrderItem.objects.select_related('order', 'product').get(id=data['item_id'])
    except OrderItem.DoesNotExist:
        return Response({'error': 'Order item not found'}, status=status.HTTP_404_NOT_FOUND)

    job, message = ProductionService.send_to_production(
        order_item=item,
        qty=data.get('qty'),
        user=request.user,
        kind=data.get('kind'),
        instructions=data.get('instructions', ''),
        notes=data.get('notes', ''),
    )
    if job is None:
        return Response({'error': message}, status=status.HTTP_400_BAD_REQUEST)

    return Response({'message': message, 'job_id': job.id})


@extend_schema(responses={200: {'message': 'string'}})
@api_view(['POST'])
@permission_classes([IsStaffOrAbove])
def production_mark_ready_view(request, job_id):
    """Production finished — the units go back on the pick list."""
    try:
        job = ProductionJob.objects.select_related('order_item__order').get(id=job_id)
    except ProductionJob.DoesNotExist:
        return Response({'error': 'Production job not found'}, status=status.HTTP_404_NOT_FOUND)

    ok, message = ProductionService.mark_ready(job, user=request.user)
    if not ok:
        return Response({'error': message}, status=status.HTTP_400_BAD_REQUEST)
    return Response({'message': message})


@extend_schema(
    request=ProductionStageSerializer,
    responses={200: {'message': 'string'}}
)
@api_view(['POST'])
@permission_classes([IsStaffOrAbove])
def production_update_stage_view(request, job_id):
    """Move a job between waiting and in-progress, or cancel it."""
    serializer = ProductionStageSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    try:
        job = ProductionJob.objects.select_related('order_item__order').get(id=job_id)
    except ProductionJob.DoesNotExist:
        return Response({'error': 'Production job not found'}, status=status.HTTP_404_NOT_FOUND)

    stage = serializer.validated_data['stage']
    notes = serializer.validated_data.get('notes', '')

    if stage == ProductionJob.READY:
        ok, message = ProductionService.mark_ready(job, user=request.user)
    elif stage == ProductionJob.CANCELLED:
        ok, message = ProductionService.cancel_job(job, user=request.user, notes=notes)
    else:
        job.stage = stage
        if notes:
            job.notes = notes
        job.save(update_fields=['stage', 'notes', 'updated_at'])
        ok, message = True, f'Job moved to {job.get_stage_display()}'

    if not ok:
        return Response({'error': message}, status=status.HTTP_400_BAD_REQUEST)
    return Response({'message': message})


@extend_schema(responses={200: {'message': 'string'}})
@api_view(['POST'])
@permission_classes([IsStaffOrAbove])
def ship_without_production_view(request, order_id):
    """
    Send the rest of the order now and let the production item follow as a
    later shipment.
    """
    try:
        order = Order.objects.prefetch_related('items').get(id=order_id)
    except Order.DoesNotExist:
        return Response({'error': 'Order not found'}, status=status.HTTP_404_NOT_FOUND)

    ok, message = ProductionService.ship_without(order, user=request.user)
    if not ok:
        return Response({'error': message}, status=status.HTTP_400_BAD_REQUEST)
    return Response({'message': message})


# ============================================================================
# ShipStation
# ============================================================================

@extend_schema(exclude=True)
@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
def shipstation_webhook_view(request, token):
    """
    Receive a ShipStation webhook so shipments and cancellations land in
    seconds instead of waiting for the next ten-minute poll.

    Security. ShipStation's V1 webhooks carry no signature, so two measures
    stand in for one:

    * the callback URL contains an unguessable token, compared in constant
      time, so the path itself is the credential;
    * the request body is never trusted. A V1 payload carries no data anyway -
      only a resource_type and a URL - so the real statuses are re-fetched from
      ShipStation with our own API credentials. A forged request can therefore
      do nothing except name a URL, and that URL is rejected unless it points
      at ShipStation.

    The poll in the order sync remains the backstop: anything a webhook misses,
    because it was never delivered or arrived while this site was down, is
    picked up on the next pass. Both paths run the same code, so the two racing
    on one order is harmless.
    """
    expected = getattr(django_settings, 'SHIPSTATION_WEBHOOK_TOKEN', '')
    if not expected or not secrets.compare_digest(str(token), str(expected)):
        logger.warning("Rejected ShipStation webhook with a bad token")
        return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)

    payload = request.data if isinstance(request.data, dict) else {}
    resource_url = str(payload.get('resource_url') or '').strip()
    resource_type = str(payload.get('resource_type') or '').strip()

    if not resource_url:
        # Nothing to fetch. Still a 200: a non-2xx teaches ShipStation to
        # retry a delivery that can never succeed.
        logger.warning("ShipStation webhook had no resource_url (type=%s)", resource_type)
        return Response({'status': 'ignored', 'reason': 'no resource_url'})

    if not resource_url.startswith(ShipStationService.BASE_URL):
        logger.warning("ShipStation webhook named a foreign URL: %s", resource_url[:200])
        return Response({'status': 'ignored', 'reason': 'resource_url is not ShipStation'})

    # Hand off and answer immediately. ShipStation expects a prompt reply and
    # will retry if we sit on the connection while calling their API back.
    try:
        from .tasks import process_shipstation_webhook_task
        process_shipstation_webhook_task.delay(resource_url, resource_type)
        return Response({'status': 'queued', 'resource_type': resource_type})
    except Exception as exc:  # noqa: BLE001 - broker down must not lose the event
        logger.warning("Could not queue ShipStation webhook (%s); handling inline", exc)
        result = ShipStationService.apply_webhook(resource_url, resource_type)
        return Response({
            'status': 'processed',
            'marked_shipped': result['marked_shipped'],
            'marked_cancelled': result['marked_cancelled'],
        })


@extend_schema(
    parameters=[
        OpenApiParameter('restock', str, description='Set to "pending" for orders whose stock still needs returning'),
        OpenApiParameter('search', str, description='Search by order number or customer'),
    ],
    responses={200: OrderListSerializer(many=True)}
)
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def cancelled_orders_list_view(request):
    """
    Orders that were cancelled, newest first.

    Anything cancelled in ShipStation that still has stock picked for it is
    listed with the bin it is sitting in, so the goods can be put back rather
    than quietly going missing.
    """
    restock = request.query_params.get('restock', '').strip()
    search = request.query_params.get('search', '').strip()

    orders = Order.objects.filter(status='cancelled').select_related(
        'current_bin', 'restock_done_by'
    ).prefetch_related('items__product').order_by('-cancelled_at', '-updated_at')

    if restock == 'pending':
        orders = orders.filter(restock_required=True, restock_done_at__isnull=True)
    elif restock == 'done':
        orders = orders.filter(restock_done_at__isnull=False)

    if search:
        orders = orders.filter(
            Q(number__icontains=search) | Q(customer_name__icontains=search)
        )

    results = []
    for order in orders[:500]:
        picked = [
            {
                'id': item.id,
                'sku': item.sku,
                'title': item.title,
                'qty_picked': item.qty_picked,
                'image_url': item.image_url,
            }
            for item in order.items.all() if item.qty_picked > 0
        ]
        results.append({
            'id': order.id,
            'number': order.number,
            'customer_name': order.customer_name,
            'cancelled_at': order.cancelled_at,
            'cancellation_source': order.cancellation_source,
            'cancellation_source_label': order.get_cancellation_source_display() or 'Cancelled',
            'bin_label': order.current_bin.label if order.current_bin else None,
            'bin_kind': order.current_bin.kind if order.current_bin else None,
            'restock_required': order.restock_required,
            'restock_done_at': order.restock_done_at,
            'restock_done_by': order.restock_done_by.username if order.restock_done_by else None,
            'picked_units': sum(i['qty_picked'] for i in picked),
            'picked_items': picked,
        })

    return Response(results)


@extend_schema(responses={200: dict})
@api_view(['POST'])
@permission_classes([IsAuthenticated])
def confirm_restock_view(request, order_id):
    """
    Confirm that a cancelled order's picked stock went back on the shelf.

    Only now is the bin released: holding it until this point is what stops
    the next order's goods being tipped in on top of stock nobody has cleared.
    """
    try:
        order = Order.objects.get(id=order_id)
    except Order.DoesNotExist:
        return Response({'error': 'Order not found'}, status=status.HTTP_404_NOT_FOUND)

    if order.status != 'cancelled':
        return Response(
            {'error': 'Only cancelled orders can be restocked'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if order.restock_done_at:
        return Response({'message': f'Order {order.number} was already restocked'})

    order.restock_required = False
    order.restock_done_at = timezone.now()
    order.restock_done_by = request.user
    order.save(update_fields=[
        'restock_required', 'restock_done_at', 'restock_done_by', 'updated_at',
    ])

    freed = BinService.release(order, reason='stock returned after cancellation')
    admitted = BinService.admit_orders(user=request.user).get('admitted', 0) if freed else 0

    logger.info(
        "Order %s restocked by %s (bin freed: %s)",
        order.number, request.user.username, freed,
    )
    return Response({
        'message': f'Order {order.number} stock returned to shelf',
        'bin_freed': freed,
        'orders_admitted': admitted,
    })
