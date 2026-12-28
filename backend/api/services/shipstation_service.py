"""
ShipStation integration — the authoritative "has it shipped?" signal.

Why this exists
---------------
The website's orders feed (EXTERNAL_API_URL) returns only unfulfilled lines and
carries no status field whatsoever. Our only way to tell an order had shipped
was that it stopped appearing in that feed, which in turn depends on somebody
completing the fulfilment step on the website. When that step is missed the
order sits on Ready to Pack for ever, holding a bin the floor needs.

ShipStation knows the moment a shipping label is printed, and a label is the
shipment. Polling it removes the dependency on the website entirely.

One detail that shapes the design: an order can be `shipped` in ShipStation
with no shipment record attached, because staff can mark an order shipped by
hand instead of printing a label. Order 554672 was exactly that case. So the
order status is read from /orders, and /shipments is consulted only to decorate
the result with a tracking number. Polling /shipments alone would miss them.
"""
import base64
import logging
import time
from datetime import timedelta
from typing import Dict, Optional

import requests
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from ..models import APIConfiguration, Order

logger = logging.getLogger(__name__)


class ShipStationError(Exception):
    """Raised when ShipStation cannot be reached or rejects our credentials."""


class ShipStationService:
    BASE_URL = 'https://ssapi.shipstation.com'
    PAGE_SIZE = 500
    TIMEOUT = 90
    # ShipStation allows 40 requests a minute and reports what is left on every
    # response. We pause before hitting zero rather than after being refused.
    RATE_FLOOR = 3

    # Orders that are still on the warehouse floor. An order already packed or
    # cancelled is finished with, and history is not rewritten.
    LIVE_STATUSES = ('open', 'picking', 'ready_to_pack')

    # Statuses ShipStation is allowed to close out. 'packed' is included
    # deliberately: the website feed drops an order the moment it is shipped,
    # delivered, picked up, cancelled or refunded, and the import sweep then
    # marks every one of those 'packed'. Without 'packed' here, an order that
    # left the feed could never be corrected to shipped or cancelled, and sat
    # on the Packed tab for ever - which is how twelve thousand of them piled
    # up, cancelled orders among them.
    CLOSEABLE_STATUSES = LIVE_STATUSES + ('packed',)

    # ── Configuration ────────────────────────────────────────────────────────

    @classmethod
    def is_configured(cls) -> bool:
        return bool(
            getattr(settings, 'SHIPSTATION_ENABLED', False)
            and getattr(settings, 'SHIPSTATION_API_KEY', '')
            and getattr(settings, 'SHIPSTATION_API_SECRET', '')
        )

    @classmethod
    def _headers(cls) -> Dict[str, str]:
        token = base64.b64encode(
            f"{settings.SHIPSTATION_API_KEY}:{settings.SHIPSTATION_API_SECRET}".encode()
        ).decode()
        return {'Authorization': f'Basic {token}', 'Accept': 'application/json'}

    # ── HTTP ─────────────────────────────────────────────────────────────────

    @classmethod
    def _get(cls, path: str, **params) -> dict:
        """One GET, retrying only on rate limiting and transient server errors."""
        url = f"{cls.BASE_URL}{path}"
        last_error = None

        for attempt in range(4):
            try:
                response = requests.get(
                    url, headers=cls._headers(), params=params, timeout=cls.TIMEOUT
                )
            except requests.RequestException as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                time.sleep(2 ** attempt)
                continue

            if response.status_code == 429:
                wait = int(response.headers.get('X-Rate-Limit-Reset', 20)) + 1
                logger.warning("ShipStation rate limited, waiting %ss", wait)
                time.sleep(wait)
                continue

            if response.status_code in (401, 403):
                raise ShipStationError(
                    f"ShipStation rejected our credentials ({response.status_code}). "
                    "Check SHIPSTATION_API_KEY and SHIPSTATION_API_SECRET."
                )

            if response.status_code >= 500:
                last_error = f"HTTP {response.status_code}"
                time.sleep(2 ** attempt)
                continue

            if response.status_code != 200:
                raise ShipStationError(
                    f"ShipStation {path} returned {response.status_code}: {response.text[:300]}"
                )

            # Breathe before the window closes rather than after being refused.
            try:
                remaining = int(response.headers.get('X-Rate-Limit-Remaining', 40))
                if remaining <= cls.RATE_FLOOR:
                    time.sleep(int(response.headers.get('X-Rate-Limit-Reset', 20)) + 1)
            except (TypeError, ValueError):
                pass

            return response.json()

        raise ShipStationError(f"ShipStation {path} unreachable after retries: {last_error}")

    @classmethod
    def _paginate(cls, path: str, key: str, **params):
        """Walk every page of a list endpoint, yielding records."""
        page, pages = 1, 1
        while page <= pages:
            data = cls._get(path, page=page, pageSize=cls.PAGE_SIZE, **params)
            pages = data.get('pages') or 1
            records = data.get(key) or []
            for record in records:
                yield record
            if not records:
                break
            page += 1

    # ── Reads ────────────────────────────────────────────────────────────────

    @classmethod
    def test_connection(cls) -> dict:
        """Cheap credential check — used by the management command and admins."""
        if not cls.is_configured():
            return {'ok': False, 'error': 'ShipStation is not configured'}
        try:
            stores = cls._get('/stores')
        except ShipStationError as exc:
            return {'ok': False, 'error': str(exc)}
        return {
            'ok': True,
            'stores': [
                {'id': s.get('storeId'), 'name': s.get('storeName'), 'active': s.get('active')}
                for s in stores
            ],
        }

    @classmethod
    def fetch_cancelled(cls, since) -> Dict[str, dict]:
        """
        Every order ShipStation considers cancelled, modified since `since`.

        Cancellations never reached the warehouse before. The website feed just
        stops listing the order's lines, which is indistinguishable from it
        having been fulfilled, so pickers kept pulling stock for orders that no
        longer existed.
        """
        stamp = since.strftime('%Y-%m-%d %H:%M:%S')
        cancelled: Dict[str, dict] = {}
        for order in cls._paginate(
            '/orders', 'orders',
            orderStatus='cancelled', modifyDateStart=stamp,
            sortBy='ModifyDate', sortDir='ASC',
        ):
            number = str(order.get('orderNumber') or '').strip()
            if number:
                cancelled[number] = {'modified': order.get('modifyDate')}
        return cancelled

    @classmethod
    def fetch_by_resource_url(cls, resource_url: str) -> Dict[str, Dict[str, dict]]:
        """
        Resolve the resource_url a webhook handed us.

        A V1 webhook body carries no data - only a resource_type and a URL
        saying "something changed, come and look". We therefore never trust the
        body: we fetch the named page from ShipStation with our own credentials
        and read the real statuses off it. The caller must already have checked
        that the URL points at ShipStation.
        """
        path = resource_url[len(cls.BASE_URL):] if resource_url.startswith(cls.BASE_URL) else resource_url
        shipped: Dict[str, dict] = {}
        cancelled: Dict[str, dict] = {}

        data = cls._get(path)
        for order in (data.get('orders') or []):
            number = str(order.get('orderNumber') or '').strip()
            if not number:
                continue
            state = order.get('orderStatus')
            if state == 'shipped':
                shipped[number] = {
                    'shipped_at': order.get('shipDate'), 'tracking': '', 'carrier': '',
                }
            elif state == 'cancelled':
                cancelled[number] = {'modified': order.get('modifyDate')}

        # A SHIP_NOTIFY resource is a page of shipments, not orders.
        for shipment in (data.get('shipments') or []):
            if shipment.get('voided'):
                continue
            number = str(shipment.get('orderNumber') or '').strip()
            if not number:
                continue
            shipped[number] = {
                'shipped_at': shipment.get('shipDate'),
                'tracking': (shipment.get('trackingNumber') or '')[:100],
                'carrier': (shipment.get('carrierCode') or '')[:50],
            }

        return {'shipped': shipped, 'cancelled': cancelled}

    @classmethod
    def fetch_shipped(cls, since) -> Dict[str, dict]:
        """
        Every order ShipStation considers shipped, modified since `since`.

        Returns {order_number: {'shipped_at': date str, 'tracking': str,
                                'carrier': str}}.

        Tracking is merged in from /shipments where a label exists. Orders
        marked shipped by hand have no shipment record and simply carry no
        tracking number — they are still shipped and must still be returned.
        """
        stamp = since.strftime('%Y-%m-%d %H:%M:%S')

        shipped: Dict[str, dict] = {}
        for order in cls._paginate(
            '/orders', 'orders',
            orderStatus='shipped', modifyDateStart=stamp,
            sortBy='ModifyDate', sortDir='ASC',
        ):
            number = str(order.get('orderNumber') or '').strip()
            if not number:
                continue
            shipped[number] = {
                'shipped_at': order.get('shipDate'),
                'tracking': '',
                'carrier': '',
            }

        if not shipped:
            return shipped

        # Decorate with tracking. A voided label means that shipment never went
        # anywhere, so it must not supply the tracking number.
        for shipment in cls._paginate(
            '/shipments', 'shipments',
            shipDateStart=since.strftime('%Y-%m-%d'),
        ):
            if shipment.get('voided'):
                continue
            number = str(shipment.get('orderNumber') or '').strip()
            record = shipped.get(number)
            if record is None or record['tracking']:
                continue
            record['tracking'] = (shipment.get('trackingNumber') or '')[:100]
            record['carrier'] = (shipment.get('carrierCode') or '')[:50]
            record['shipped_at'] = shipment.get('shipDate') or record['shipped_at']

        return shipped

    # ── Write ────────────────────────────────────────────────────────────────

    @staticmethod
    def _blank_result(dry_run: bool = False) -> dict:
        return {
            'checked_shipped': 0, 'checked_cancelled': 0,
            'marked_shipped': 0, 'marked_cancelled': 0,
            'with_tracking': 0, 'bins_freed': 0, 'awaiting_restock': 0,
            'skipped_not_live': 0, 'skipped_part_shipped': [],
            'admitted': 0, 'errors': [], 'dry_run': dry_run,
            'tags_updated': 0, 'express_now': 0,
        }

    @classmethod
    def _apply(cls, shipped: Dict[str, dict], cancelled: Dict[str, dict],
               result: dict, dry_run: bool = False) -> dict:
        """
        Apply ShipStation statuses to orders still on the floor.

        This is the single place where ShipStation changes anything, used by
        both the webhook and the scheduled poll. Keeping one implementation is
        what makes the two safe to run together: whichever arrives first does
        the work, the other finds nothing left to do.

        Orders already packed or cancelled are left alone - history is not
        rewritten.
        """
        result['checked_shipped'] += len(shipped)
        result['checked_cancelled'] += len(cancelled)
        if not shipped and not cancelled:
            return result

        preview = result.setdefault('preview', [])
        numbers = list(shipped.keys()) + list(cancelled.keys())
        candidates = Order.objects.filter(
            external_order_id__in=numbers, status__in=cls.CLOSEABLE_STATUSES,
        ).select_related('current_bin')

        for order in candidates:
            is_shipped = order.external_order_id in shipped

            # An order we split into several shipments still has batches to
            # pick. ShipStation calling it shipped contradicts that, and both
            # cannot be true. Marking it shipped would abandon the unpicked
            # batch, so the conflict is reported and the order left as it is.
            if (is_shipped and order.total_shipments > 1
                    and order.current_shipment < order.total_shipments):
                result['skipped_part_shipped'].append(order.number)
                logger.warning(
                    "Order %s is shipped in ShipStation but is on shipment %d of %d here - "
                    "left untouched for review",
                    order.number, order.current_shipment, order.total_shipments,
                )
                continue

            picked_units = sum(i.qty_picked for i in order.items.all())

            if dry_run:
                preview.append({
                    'order': order.number,
                    'action': 'ship' if is_shipped else 'cancel',
                    'status': order.status,
                    'bin': order.current_bin.label if order.current_bin else None,
                    'picked_units': picked_units,
                    'tracking': shipped[order.external_order_id]['tracking'] if is_shipped else None,
                })
                if is_shipped:
                    result['marked_shipped'] += 1
                else:
                    result['marked_cancelled'] += 1
                    if picked_units:
                        result['awaiting_restock'] += 1
                continue

            try:
                with transaction.atomic():
                    locked = Order.objects.select_for_update().get(pk=order.pk)
                    # Re-check under the lock: a packer may have acted in the
                    # seconds since the queryset was built.
                    if locked.status not in cls.CLOSEABLE_STATUSES:
                        result['skipped_not_live'] += 1
                        continue

                    if is_shipped:
                        cls._mark_shipped(locked, shipped[locked.external_order_id], result)
                    else:
                        cls._mark_cancelled(locked, picked_units, result)
                result['marked_shipped' if is_shipped else 'marked_cancelled'] += 1
            except Exception as exc:  # noqa: BLE001 - one bad order must not stop the rest
                message = f"Order {order.number}: {exc}"
                logger.error("ShipStation apply error - %s", message, exc_info=True)
                result['errors'].append(message)

        if not dry_run:
            cls._backfill_tracking(shipped, result)
        return result

    @classmethod
    def _backfill_tracking(cls, shipped: Dict[str, dict], result: dict) -> None:
        """
        Attach tracking to orders that were already marked shipped.

        With webhooks on, ORDER_NOTIFY usually arrives first and says only that
        the order shipped - no tracking number, because an order record has
        none. The tracking comes later on SHIP_NOTIFY, by which time the order
        has left LIVE_STATUSES and the main loop above skips it. Without this
        pass the tracking number would be dropped on the floor every time.
        """
        carrying = {n: r for n, r in shipped.items() if r.get('tracking')}
        if not carrying:
            return

        stale = Order.objects.filter(
            external_order_id__in=list(carrying.keys()),
            status='shipped', tracking_number='',
        )
        for order in stale:
            record = carrying[order.external_order_id]
            order.tracking_number = record['tracking']
            order.carrier = record['carrier']
            if not order.shipped_at:
                order.shipped_at = cls._parse_date(record['shipped_at']) or timezone.now()
            order.save(update_fields=[
                'tracking_number', 'carrier', 'shipped_at', 'updated_at',
            ])
            result['with_tracking'] += 1
            logger.info(
                "Backfilled tracking %s onto already-shipped order %s",
                record['tracking'], order.number,
            )

    @classmethod
    def _mark_shipped(cls, order: Order, record: dict, result: dict) -> None:
        from .bin_service import BinService

        order.status = 'shipped'
        order.ready_to_pack = False
        order.shipped_at = cls._parse_date(record['shipped_at']) or timezone.now()
        order.tracking_number = record['tracking']
        order.carrier = record['carrier']
        # Shipped implies packed. Backfilling packed_at keeps the existing
        # packed-orders history and its date filters whole.
        if not order.packed_at:
            order.packed_at = order.shipped_at
        order.save(update_fields=[
            'status', 'ready_to_pack', 'shipped_at', 'tracking_number',
            'carrier', 'packed_at', 'updated_at',
        ])

        if BinService.release(order, reason='shipped per ShipStation'):
            result['bins_freed'] += 1
        if record['tracking']:
            result['with_tracking'] += 1
        logger.info(
            "Order %s marked shipped from ShipStation (tracking=%s)",
            order.number, record['tracking'] or 'none',
        )

    @classmethod
    def _mark_cancelled(cls, order: Order, picked_units: int, result: dict) -> None:
        from .bin_service import BinService

        order.status = 'cancelled'
        order.ready_to_pack = False
        order.cancelled_at = timezone.now()
        order.cancellation_source = Order.CANCELLED_SHIPSTATION
        # Goods already pulled for this order are sitting in its bin. The bin
        # stays reserved until someone confirms they went back on the shelf,
        # because releasing it now would mix two orders' stock together.
        order.restock_required = picked_units > 0
        order.save(update_fields=[
            'status', 'ready_to_pack', 'cancelled_at', 'cancellation_source',
            'restock_required', 'updated_at',
        ])

        if order.restock_required:
            result['awaiting_restock'] += 1
            logger.info(
                "Order %s cancelled in ShipStation with %d unit(s) already picked - "
                "bin %s held until stock is returned",
                order.number, picked_units,
                order.current_bin.label if order.current_bin else '?',
            )
        else:
            if BinService.release(order, reason='cancelled in ShipStation'):
                result['bins_freed'] += 1
            logger.info("Order %s cancelled in ShipStation (nothing picked)", order.number)

    @classmethod
    def fetch_tag_names(cls) -> Dict[int, dict]:
        """
        The tag id -> {name, color} lookup for the account.

        Orders carry only tagIds, so this has to be fetched to turn 118742 into
        "EXPRESS". It is one small call and the list changes rarely.
        """
        rows = cls._get('/accounts/listtags')
        if not isinstance(rows, list):
            return {}
        return {
            int(row['tagId']): {
                'id': int(row['tagId']),
                'name': (row.get('name') or '').strip(),
                'color': row.get('color') or '',
            }
            for row in rows
            if row.get('tagId') is not None
        }

    @classmethod
    def _is_express(cls, tags) -> bool:
        """True when any tag on the order is one of the configured express tags."""
        wanted = {
            t.strip().lower()
            for t in getattr(settings, 'SHIPSTATION_EXPRESS_TAGS', ['express'])
        }
        return any((tag.get('name') or '').strip().lower() in wanted for tag in tags)

    @classmethod
    def sync_tags(cls, result: Optional[dict] = None, dry_run: bool = False) -> dict:
        """
        Copy ShipStation tags onto the orders that are still on the floor.

        Only live orders are touched: a tag on an order that already shipped
        changes nothing in the warehouse, and reading every order would burn
        the rate limit for no gain.

        Tags are what the office already uses to mark an order as urgent, so
        this is what drives the express flag on the pick list.
        """
        if result is None:
            result = cls._blank_result(dry_run)

        live = {
            order.number: order
            for order in Order.objects.filter(status__in=cls.LIVE_STATUSES)
        }
        if not live:
            return result

        try:
            lookup = cls.fetch_tag_names()
        except Exception as exc:  # noqa: BLE001
            # Tags are a nicety. Losing them must never cost us the shipped and
            # cancelled updates that run in the same sync.
            logger.warning("ShipStation tag sync skipped: %s", exc)
            result['errors'].append(f"Tag sync skipped: {exc}")
            return result

        seen: Dict[str, list] = {}
        try:
            for state in ('awaiting_shipment', 'on_hold'):
                for order in cls._paginate('/orders', 'orders', orderStatus=state):
                    number = str(order.get('orderNumber') or '').strip()
                    if not number or number not in live:
                        continue
                    seen[number] = [
                        lookup[int(tid)]
                        for tid in (order.get('tagIds') or [])
                        if int(tid) in lookup
                    ]
        except Exception as exc:  # noqa: BLE001
            logger.warning("ShipStation tag sync failed: %s", exc)
            result['errors'].append(f"Tag sync failed: {exc}")
            return result

        changed = 0
        express = 0
        for number, order in live.items():
            # An order ShipStation did not return has no tags there any more,
            # so clearing it is correct - that is how a tag gets removed.
            tags = seen.get(number, [])
            flag = cls._is_express(tags)
            if flag:
                express += 1
            if order.shipstation_tags == tags and order.is_express == flag:
                continue
            changed += 1
            if dry_run:
                continue
            order.shipstation_tags = tags
            order.is_express = flag
            order.save(update_fields=['shipstation_tags', 'is_express', 'updated_at'])

        result['tags_updated'] = changed
        result['express_now'] = express
        if changed:
            logger.info("ShipStation tags: %d orders updated, %d express", changed, express)
        return result

    @classmethod
    def sync_shipped(cls, days: Optional[int] = None, dry_run: bool = False) -> dict:
        """
        Poll ShipStation and bring every order on the floor up to date.

        Covers both shipped and cancelled orders. Runs after each order sync
        and is the backstop behind the webhook: anything a webhook missed -
        because it was never delivered, or arrived while the site was down -
        is picked up on the next pass.
        """
        result = cls._blank_result(dry_run)
        result['enabled'] = cls.is_configured()
        result['window_start'] = None

        if not cls.is_configured():
            logger.info("ShipStation sync skipped - not configured")
            return result

        config = APIConfiguration.get_config()
        now = timezone.now()

        if days is not None:
            since = now - timedelta(days=days)
        elif config.shipstation_last_sync_at:
            # Re-read an overlapping window: ShipStation stamps dates in the
            # account's local timezone, so a strict high-water mark can skip
            # orders either side of the boundary.
            since = config.shipstation_last_sync_at - timedelta(
                hours=getattr(settings, 'SHIPSTATION_OVERLAP_HOURS', 24)
            )
        else:
            since = now - timedelta(
                days=getattr(settings, 'SHIPSTATION_LOOKBACK_DAYS', 14)
            )
        result['window_start'] = since.isoformat()

        try:
            shipped = cls.fetch_shipped(since)
            cancelled = cls.fetch_cancelled(since) if cls.cancellation_enabled() else {}
        except ShipStationError as exc:
            logger.error("ShipStation sync failed: %s", exc)
            result['errors'].append(str(exc))
            return result
        except Exception as exc:  # noqa: BLE001
            # A malformed payload or unexpected library error must come back as
            # a reported failure, never as an exception: this runs inside the
            # order sync, and orders must keep importing whatever ShipStation does.
            logger.error("ShipStation sync failed unexpectedly: %s", exc, exc_info=True)
            result['errors'].append(f"Unexpected ShipStation failure: {exc}")
            return result

        cls._apply(shipped, cancelled, result, dry_run=dry_run)

        # After statuses, so an order that just shipped is out of LIVE_STATUSES
        # and is not pointlessly re-tagged.
        cls.sync_tags(result, dry_run=dry_run)

        if dry_run:
            return result

        cls._admit_if_freed(result)

        config.shipstation_last_sync_at = now
        config.save(update_fields=['shipstation_last_sync_at', 'updated_at'])

        if result['marked_shipped'] or result['marked_cancelled']:
            logger.info(
                "ShipStation sync: %d shipped, %d cancelled, %d bins freed, "
                "%d awaiting restock, %d admitted",
                result['marked_shipped'], result['marked_cancelled'],
                result['bins_freed'], result['awaiting_restock'], result['admitted'],
            )
        return result

    @classmethod
    def apply_webhook(cls, resource_url: str, resource_type: str = '') -> dict:
        """
        Handle one webhook delivery.

        The body told us only that something changed and where to look, so the
        page is fetched with our own credentials and the real statuses read off
        it. Everything then goes through the same _apply as the scheduled poll,
        so a webhook and a poll racing on the same order is harmless.
        """
        result = cls._blank_result()
        result['enabled'] = cls.is_configured()
        result['resource_type'] = resource_type

        if not cls.is_configured():
            result['errors'].append('ShipStation is not configured')
            return result

        try:
            found = cls.fetch_by_resource_url(resource_url)
        except ShipStationError as exc:
            logger.error("ShipStation webhook fetch failed: %s", exc)
            result['errors'].append(str(exc))
            return result
        except Exception as exc:  # noqa: BLE001
            logger.error("ShipStation webhook fetch failed unexpectedly: %s", exc, exc_info=True)
            result['errors'].append(f"Unexpected ShipStation failure: {exc}")
            return result

        cancelled = found['cancelled'] if cls.cancellation_enabled() else {}
        cls._apply(found['shipped'], cancelled, result)
        cls._admit_if_freed(result)

        if result['marked_shipped'] or result['marked_cancelled']:
            logger.info(
                "ShipStation webhook (%s): %d shipped, %d cancelled, %d bins freed",
                resource_type or 'unknown', result['marked_shipped'],
                result['marked_cancelled'], result['bins_freed'],
            )
        return result

    @classmethod
    def _admit_if_freed(cls, result: dict) -> None:
        """Freed slots are no use to anyone until the queue is let in."""
        if result['bins_freed']:
            from .bin_service import BinService
            result['admitted'] = BinService.admit_orders().get('admitted', 0)

    @classmethod
    def cancellation_enabled(cls) -> bool:
        return bool(getattr(settings, 'SHIPSTATION_SYNC_CANCELLATIONS', True))

    # ── Webhook registration ─────────────────────────────────────────────────

    # ORDER_NOTIFY covers both shipping and cancellation, since both are just
    # an order whose status changed. SHIP_NOTIFY is subscribed as well because
    # it is the one that carries tracking numbers.
    WEBHOOK_EVENTS = ('ORDER_NOTIFY', 'SHIP_NOTIFY')

    @classmethod
    def webhook_url(cls) -> str:
        base = (getattr(settings, 'SHIPSTATION_WEBHOOK_BASE_URL', '') or '').rstrip('/')
        token = getattr(settings, 'SHIPSTATION_WEBHOOK_TOKEN', '')
        if not base or not token:
            return ''
        return f"{base}/api/webhooks/shipstation/{token}"

    @classmethod
    def list_webhooks(cls) -> list:
        data = cls._get('/webhooks')
        if isinstance(data, dict):
            return data.get('webhooks') or []
        return data or []

    @staticmethod
    def describe_webhook(hook: dict) -> dict:
        """Flatten one ShipStation webhook record to the fields we care about."""
        return {
            'id': hook.get('WebHookID'),
            'event': hook.get('HookType') or '',
            'url': hook.get('Url') or '',
            'name': hook.get('Name') or '',
            'store_id': hook.get('StoreID'),
            'active': hook.get('Active'),
        }

    @classmethod
    def delete_webhook(cls, webhook_id: int) -> None:
        response = requests.delete(
            f"{cls.BASE_URL}/webhooks/{webhook_id}",
            headers=cls._headers(), timeout=cls.TIMEOUT,
        )
        if response.status_code >= 300:
            raise ShipStationError(
                f"Could not delete webhook {webhook_id}: "
                f"{response.status_code} {response.text[:200]}"
            )

    @classmethod
    def register_webhooks(cls) -> dict:
        """
        Point ShipStation at this server, skipping any event already wired up.

        Safe to re-run: existing subscriptions for our URL are left alone
        rather than duplicated.
        """
        target = cls.webhook_url()
        if not target:
            return {'ok': False, 'error':
                    'Set SHIPSTATION_WEBHOOK_BASE_URL and SHIPSTATION_WEBHOOK_TOKEN first'}
        if not target.startswith('https://'):
            return {'ok': False, 'error':
                    f'Webhook URL must be HTTPS, got {target.split("://")[0]}://...'}

        # ShipStation returns PascalCase keys here (HookType / Url / WebHookID),
        # not the snake_case names the subscribe call accepts. Reading the wrong
        # ones makes every existing hook look absent and re-registering then
        # stacks up duplicates.
        existing = {
            (w.get('HookType'), w.get('Url')) for w in cls.list_webhooks()
        }

        created, skipped = [], []
        for event in cls.WEBHOOK_EVENTS:
            if (event, target) in existing:
                skipped.append(event)
                continue
            cls._post('/webhooks/subscribe', {
                'target_url': target,
                'event': event,
                'store_id': None,
                'friendly_name': f'Warehouse portal - {event}',
            })
            created.append(event)

        return {'ok': True, 'target_url': target, 'created': created, 'skipped': skipped}

    @classmethod
    def _post(cls, path: str, payload: dict) -> dict:
        response = requests.post(
            f"{cls.BASE_URL}{path}", headers={
                **cls._headers(), 'Content-Type': 'application/json',
            }, json=payload, timeout=cls.TIMEOUT,
        )
        if response.status_code in (401, 403):
            raise ShipStationError(
                f"ShipStation rejected our credentials ({response.status_code})."
            )
        if response.status_code >= 300:
            raise ShipStationError(
                f"ShipStation {path} returned {response.status_code}: {response.text[:300]}"
            )
        return response.json() if response.content else {}

    # ── Helpers ──────────────────────────────────────────────────────────────

    @staticmethod
    def _parse_date(value) -> Optional[object]:
        """
        Turn a ShipStation date into an aware datetime.

        ShipStation sends two shapes: a full local timestamp
        ("2026-12-08T14:03:22.0000000") and a bare day ("2026-12-08"), the
        latter on orders marked shipped by hand.

        A bare day is anchored to midday, not midnight. We store UTC, and
        midnight UTC is the previous evening everywhere west of Greenwich, so
        a midnight anchor would show a 8 December shipment as 7 December to
        anyone reading the screen in New York. Midday keeps the calendar date
        intact either side of UTC.
        """
        if not value:
            return None
        from datetime import datetime, time as dtime

        from django.utils.dateparse import parse_date, parse_datetime

        text = str(value).strip()
        has_time = 'T' in text or ' ' in text

        parsed = parse_datetime(text) if has_time else None
        if parsed is None:
            day = parse_date(text[:10])
            if day is None:
                return None
            parsed = datetime.combine(day, dtime(12, 0))

        if timezone.is_naive(parsed):
            parsed = timezone.make_aware(parsed, timezone.get_current_timezone())
        return parsed
