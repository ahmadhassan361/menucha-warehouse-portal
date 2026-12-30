import logging
from celery import shared_task
from django.utils import timezone
from .services import OrderImportService
from .models import APIConfiguration

logger = logging.getLogger(__name__)


@shared_task(name='api.tasks.sync_orders_task')
def sync_orders_task():
    """
    Periodic task to sync orders from external API
    Runs based on configured interval in APIConfiguration
    """
    try:
        # Check if auto-sync is enabled
        config = APIConfiguration.get_config()
        
        if not config.auto_sync_enabled:
            logger.info("Auto-sync is disabled. Skipping sync.")
            return {
                'status': 'skipped',
                'message': 'Auto-sync is disabled'
            }
        
        logger.info("Starting scheduled order sync...")
        
        # Run sync
        service = OrderImportService(triggered_by=None)
        success, message, stats = service.sync_orders()
        
        if success:
            logger.info(f"Scheduled sync completed successfully: {message}")

            # New orders just landed. Open production jobs first so made-to-order
            # lines never reach the pick list, then fill any bin space.
            from .services import (
                BinService, ProductionService, ShipStationService, StockExceptionService,
                WebsiteCancelService,
            )
            production = ProductionService.auto_open_jobs()

            # Orders that have physically shipped must leave the floor before
            # bins are reconciled and refilled, or their slots stay reserved
            # for another ten minutes. ShipStation is the only source that
            # knows this - the website feed carries no status at all.
            # Ring-fenced: importing orders is the job that matters, and it must
            # not fail because a third party is having a bad day.
            try:
                shipstation = ShipStationService.sync_shipped()
                if shipstation.get('marked_shipped'):
                    logger.info(
                        f"ShipStation: {shipstation['marked_shipped']} order(s) marked shipped, "
                        f"{shipstation['bins_freed']} bin(s) freed"
                    )
                for problem in shipstation.get('errors', []):
                    logger.warning(f"ShipStation sync problem: {problem}")
            except Exception as e:
                logger.error(f"ShipStation step failed, order sync continuing: {e}", exc_info=True)
                shipstation = {'error': str(e)}

            # Pass the cancellations on to the website, so a customer is not
            # left with an open order - and a live charge - for goods that
            # will never be sent. Does nothing until WEBSITE_CANCEL_ENABLED is
            # set, which waits on the client approving a test order.
            try:
                website_cancels = WebsiteCancelService.sync_pending()
                if website_cancels['sent'] or website_cancels['refused']:
                    logger.info(
                        f"Website cancels: {website_cancels['sent']} sent, "
                        f"{website_cancels['already']} already done, "
                        f"{website_cancels['refused']} refused, "
                        f"{website_cancels['failed']} to retry"
                    )
                for row in website_cancels['needs_attention']:
                    logger.warning(
                        f"Website refused to cancel {row['number']}: {row['reason']}"
                    )
            except Exception as e:
                # Same rule as ShipStation above: this must never cost us the
                # order sync.
                logger.error(f"Website cancel step failed, continuing: {e}", exc_info=True)

            # The sync rewrites quantities on existing orders, so reservations
            # have to be corrected before any new order is placed against them
            reconciled = BinService.reconcile()
            admission = BinService.admit_orders()

            # Orders that just shipped or were cancelled must stop holding
            # shortages open, or the Out of Stock list keeps asking staff to
            # reorder items nobody is waiting for any more.
            try:
                shortages = StockExceptionService.close_finished_orders()
                if shortages['refs_removed'] or shortages['exceptions_closed']:
                    logger.info(
                        f"Shortage cleanup: {shortages['refs_removed']} stale order ref(s) "
                        f"removed, {shortages['exceptions_closed']} shortage(s) closed"
                    )
            except Exception as e:
                logger.error(f"Shortage cleanup failed, sync continuing: {e}", exc_info=True)
                shortages = {'error': str(e)}
            if reconciled['corrected'] or reconciled['orphans_cleared']:
                logger.info(
                    f"Bin reconcile after sync: {reconciled['corrected']} corrected, "
                    f"{reconciled['orphans_cleared']} orphans cleared"
                )
            if production['opened']:
                logger.info(f"Opened {production['opened']} production jobs after sync")
            if admission['admitted']:
                logger.info(f"Admitted {admission['admitted']} orders to the floor after sync")

            return {
                'status': 'success',
                'message': message,
                'stats': stats,
                'bins': admission,
                'bin_reconcile': reconciled,
                'production': production,
                'shipstation': shipstation,
                'shortage_cleanup': shortages,
            }
        else:
            logger.error(f"Scheduled sync failed: {message}")
            return {
                'status': 'error',
                'message': message,
                'stats': stats
            }
    
    except Exception as e:
        error_msg = f"Scheduled sync task failed: {str(e)}"
        logger.error(error_msg, exc_info=True)
        return {
            'status': 'error',
            'message': error_msg
        }


@shared_task(name='api.tasks.cleanup_old_logs')
def cleanup_old_logs_task(days=30):
    """
    Task to cleanup old pick events and sync logs
    Keeps only last N days of logs
    """
    from datetime import timedelta
    from .models import PickEvent, SyncLog
    
    try:
        cutoff_date = timezone.now() - timedelta(days=days)
        
        # Delete old pick events
        pick_events_deleted = PickEvent.objects.filter(timestamp__lt=cutoff_date).delete()[0]
        
        # Delete old sync logs (keep all for now, can be adjusted)
        # sync_logs_deleted = SyncLog.objects.filter(started_at__lt=cutoff_date).delete()[0]
        
        logger.info(f"Cleanup completed: Deleted {pick_events_deleted} old pick events")
        
        return {
            'status': 'success',
            'pick_events_deleted': pick_events_deleted,
        }
    
    except Exception as e:
        error_msg = f"Cleanup task failed: {str(e)}"
        logger.error(error_msg, exc_info=True)
        return {
            'status': 'error',
            'message': error_msg
        }


@shared_task(name='api.tasks.send_daily_summary')
def send_daily_summary_task():
    """
    Task to send daily summary email (optional feature)
    Can include: orders picked, orders ready to pack, out of stock items
    """
    try:
        from .models import Order, StockException
        from .services import NotificationService
        
        # Get statistics
        orders_ready = Order.objects.filter(ready_to_pack=True, status='ready_to_pack').count()
        unresolved_exceptions = StockException.objects.filter(resolved=False).count()
        
        # Build message
        message = f"""
Daily Order Picking Summary

Orders Ready to Pack: {orders_ready}
Unresolved Stock Exceptions: {unresolved_exceptions}

Generated: {timezone.now().strftime('%Y-%m-%d %H:%M')}
        """.strip()
        
        # Send email
        success, result = NotificationService.send_email_notification(
            subject="Daily Order Picking Summary",
            message=message
        )
        
        if success:
            logger.info("Daily summary sent successfully")
            return {
                'status': 'success',
                'message': 'Daily summary sent'
            }
        else:
            logger.warning(f"Failed to send daily summary: {result}")
            return {
                'status': 'error',
                'message': result
            }
    
    except Exception as e:
        error_msg = f"Daily summary task failed: {str(e)}"
        logger.error(error_msg, exc_info=True)
        return {
            'status': 'error',
            'message': error_msg
        }


@shared_task(name='api.tasks.sync_shipstation_task')
def sync_shipstation_task(days=None):
    """
    Poll ShipStation on its own schedule.

    The order sync already calls this after every run, so this task only earns
    its keep if ShipStation should be checked more often than orders are
    imported, or to catch up after an outage. Safe to run at any time: marking
    an order shipped is idempotent.
    """
    from .services import ShipStationService

    if not ShipStationService.is_configured():
        return {'status': 'skipped', 'message': 'ShipStation is not configured'}

    try:
        result = ShipStationService.sync_shipped(days=days)
        logger.info(
            f"ShipStation task: {result['marked_shipped']} marked shipped, "
            f"{result['bins_freed']} bins freed"
        )
        return {'status': 'error' if result['errors'] else 'success', **result}
    except Exception as e:
        error_msg = f"ShipStation task failed: {str(e)}"
        logger.error(error_msg, exc_info=True)
        return {'status': 'error', 'message': error_msg}


@shared_task(
    name='api.tasks.process_shipstation_webhook_task',
    bind=True, max_retries=3, default_retry_delay=30,
)
def process_shipstation_webhook_task(self, resource_url, resource_type=''):
    """
    Process one ShipStation webhook off the request thread.

    ShipStation expects a prompt reply, and answering it means calling their
    API back, so the work is queued rather than done inline.

    Retries are safe: applying a status is idempotent, and the ten-minute poll
    is the backstop if every retry fails.
    """
    from .services import ShipStationService

    try:
        result = ShipStationService.apply_webhook(resource_url, resource_type)
        if result['errors']:
            logger.warning(f"ShipStation webhook finished with problems: {result['errors']}")
        return {'status': 'error' if result['errors'] else 'success', **result}
    except Exception as e:
        logger.error(f"ShipStation webhook task failed: {e}", exc_info=True)
        raise self.retry(exc=e)
