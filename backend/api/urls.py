from django.urls import path, include
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenRefreshView

from . import views

# Create router for ViewSets
router = DefaultRouter()
router.register(r'users', views.UserViewSet, basename='user')
router.register(r'sync-logs', views.SyncLogViewSet, basename='synclog')
router.register(r'pick-events', views.PickEventViewSet, basename='pickevent')

urlpatterns = [
    # ============================================================================
    # Authentication
    # ============================================================================
    path('auth/login', views.login_view, name='login'),
    path('auth/logout', views.logout_view, name='logout'),
    path('auth/refresh', TokenRefreshView.as_view(), name='token_refresh'),
    path('auth/me', views.current_user_view, name='current_user'),
    path('auth/change-password', views.change_password_view, name='change-password'),
    
    # ============================================================================
    # Pick List
    # ============================================================================
    path('picklist', views.pick_list_view, name='picklist'),
    path('picklist/stats', views.pick_list_stats_view, name='picklist-stats'),
    path('picklist/<path:sku>/orders', views.get_orders_for_sku_view, name='get-orders-for-sku'),
    path('picked-items', views.picked_items_view, name='picked-items'),
    path('picked-items/<int:item_id>/revert', views.revert_picked_item_view, name='revert-picked-item'),
    path('pick', views.pick_action_view, name='pick'),
    path('not-in-stock', views.not_in_stock_action_view, name='not-in-stock'),
    
    # ============================================================================
    # Ready to Pack / Orders
    # ============================================================================
    path('orders/ready-to-pack', views.ready_to_pack_list_view, name='ready-to-pack'),
    path('orders/packed', views.packed_orders_list_view, name='packed-orders'),
    path('orders/status', views.order_status_list_view, name='order-status'),
    path('orders/<int:order_id>', views.order_detail_view, name='order-detail'),
    path('orders/<int:order_id>/mark-packed', views.mark_packed_view, name='mark-packed'),
    path('orders/<int:order_id>/update-message', views.update_order_message_view, name='update-order-message'),
    path('orders/<int:order_id>/revert-to-picking', views.revert_to_picking_view, name='revert-to-picking'),
    path('orders/<int:order_id>/change-state', views.change_order_state_view, name='change-order-state'),
    path('orders/<int:order_id>/split', views.split_order_view, name='split-order'),
    path('orders/<int:order_id>/unsplit', views.unsplit_order_view, name='unsplit-order'),

    # ============================================================================
    # External integrations
    # ============================================================================
    path('orders/kiosk-import', views.kiosk_order_import_view, name='kiosk-import'),

    # Bins
    path('bins', views.bins_overview_view, name='bins'),
    path('bins/stats', views.bins_stats_view, name='bins-stats'),
    path('bins/admit', views.bins_admit_view, name='bins-admit'),
    path('orders/<int:order_id>/assign-bin', views.assign_bin_view, name='assign-bin'),
    path('orders/<int:order_id>/release-bin', views.release_bin_view, name='release-bin'),

    # Special items / production
    path('production', views.production_list_view, name='production'),
    path('production/stats', views.production_stats_view, name='production-stats'),
    path('production/send', views.send_to_production_view, name='send-to-production'),
    path('production/<int:job_id>/ready', views.production_mark_ready_view, name='production-ready'),
    path('production/<int:job_id>/stage', views.production_update_stage_view, name='production-stage'),
    path('production/<int:job_id>/update', views.production_update_job_view, name='production-update'),
    path('order-items/<int:item_id>/mark-special', views.mark_item_special_view, name='mark-item-special'),
    path('orders/<int:order_id>/ship-without-production',
         views.ship_without_production_view, name='ship-without-production'),
    
    # ============================================================================
    # Out of Stock
    # ============================================================================
    path('out-of-stock', views.stock_exceptions_list_view, name='out-of-stock'),
    path('out-of-stock/export', views.stock_exceptions_export_view, name='out-of-stock-export'),
    path('out-of-stock/send', views.send_notification_view, name='out-of-stock-send'),
    path('out-of-stock/<int:exception_id>/resolve', views.resolve_stock_exception_view, name='resolve-stock-exception'),
    path('out-of-stock/<int:exception_id>/toggle-ordered', views.toggle_ordered_from_company_view, name='toggle-ordered-from-company'),
    path('out-of-stock/<int:exception_id>/toggle-na-cancel', views.toggle_na_cancel_view, name='toggle-na-cancel'),
    path('out-of-stock/<int:exception_id>/dismiss', views.dismiss_stock_exception_view, name='dismiss-stock-exception'),
    path('out-of-stock/<int:exception_id>/reopen', views.reopen_stock_exception_view, name='reopen-stock-exception'),
    path('out-of-stock/<int:exception_id>/history', views.stock_exception_history_view, name='stock-exception-history'),
    
    # ============================================================================
    # Item Issues (inaccurate catalog data)
    # ============================================================================
    path('item-issues', views.item_issues_list_view, name='item-issues'),
    path('item-issues/fields', views.item_issue_fields_view, name='item-issue-fields'),
    path('item-issues/export', views.item_issues_export_view, name='item-issues-export'),
    path('item-issues/report', views.report_item_issue_view, name='report-item-issue'),
    path('item-issues/<int:issue_id>/status', views.update_item_issue_status_view, name='update-item-issue-status'),

    # ============================================================================
    # Admin
    # ============================================================================
    path('admin/sync', views.sync_now_view, name='sync-now'),
    path('admin/sync-status', views.sync_status_view, name='sync-status'),
    path('admin/settings', views.api_configuration_view, name='api-configuration'),
    path('admin/email-sms-settings', views.email_sms_settings_view, name='email-sms-settings'),
    path('admin/test-email', views.test_email_view, name='test-email'),
    path('admin/test-sms', views.test_sms_view, name='test-sms'),
    
    # ============================================================================
    # ShipStation
    # ============================================================================
    # Unauthenticated by design: the token in the path is the credential, and
    # the payload is never trusted - see shipstation_webhook_view.
    path('webhooks/shipstation/<str:token>', views.shipstation_webhook_view,
         name='shipstation-webhook'),
    path('orders/cancelled', views.cancelled_orders_list_view, name='cancelled-orders'),
    path('orders/<int:order_id>/mark-shipped', views.mark_order_shipped_view, name='mark-order-shipped'),
    path('orders/<int:order_id>/confirm-restock', views.confirm_restock_view,
         name='confirm-restock'),

    # ============================================================================
    # Router URLs (ViewSets)
    # ============================================================================
    path('', include(router.urls)),
]
