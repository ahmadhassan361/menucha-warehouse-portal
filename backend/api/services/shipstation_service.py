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

    @classmethod
    def sync_shipped(cls, days: Optional[int] = None, dry_run: bool = False) -> dict:
        """
        Move every order ShipStation reports as shipped out of the floor.

        Only orders still on the floor are touched. The bin is released, which
        is the point of the whole exercise: a shipped order holding a bin is a
        slot the queue cannot use.
        """
        result = {
            'enabled': cls.is_configured(),
            'checked': 0, 'marked_shipped': 0, 'bins_freed': 0,
            'with_tracking': 0, 'skipped_not_live': 0,
            'skipped_part_shipped': [], 'errors': [],
            'window_start': None, 'dry_run': dry_run,
        }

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
        except ShipStationError as exc:
            logger.error("ShipStation sync failed: %s", exc)
            result['errors'].append(str(exc))
            return result
        except Exception as exc:  # noqa: BLE001
            # A malformed payload or an unexpected library error must come back
            # as a reported failure, never as an exception: this runs inside the
            # order sync, and orders must keep importing whatever ShipStation does.
            logger.error("ShipStation sync failed unexpectedly: %s", exc, exc_info=True)
            result['errors'].append(f"Unexpected ShipStation failure: {exc}")
            return result

        result['checked'] = len(shipped)
        if not shipped:
            if not dry_run:
                config.shipstation_last_sync_at = now
                config.save(update_fields=['shipstation_last_sync_at', 'updated_at'])
            return result

        from .bin_service import BinService

        # Only orders still on the floor. Matching on external_order_id, which
        # this database has verified equal to `number` on every order.
        candidates = Order.objects.filter(
            external_order_id__in=list(shipped.keys()),
            status__in=cls.LIVE_STATUSES,
        )

        marked = []
        for order in candidates:
            record = shipped[order.external_order_id]

            # An order we split into several shipments still has batches to
            # pick. ShipStation calling it shipped contradicts that, and the
            # two cannot both be true. Silently marking it shipped would
            # abandon the unpicked batch, so the conflict is reported and the
            # order is left exactly as it is for somebody to look at.
            if order.total_shipments > 1 and order.current_shipment < order.total_shipments:
                result['skipped_part_shipped'].append(order.number)
                logger.warning(
                    "Order %s is shipped in ShipStation but is on shipment %d of %d here - "
                    "left untouched for review",
                    order.number, order.current_shipment, order.total_shipments,
                )
                continue

            if dry_run:
                marked.append((order, record))
                continue

            try:
                with transaction.atomic():
                    locked = Order.objects.select_for_update().get(pk=order.pk)
                    # Re-check under the lock: a packer may have marked it in
                    # the seconds since the queryset was built.
                    if locked.status not in cls.LIVE_STATUSES:
                        result['skipped_not_live'] += 1
                        continue

                    locked.status = 'shipped'
                    locked.ready_to_pack = False
                    locked.shipped_at = cls._parse_date(record['shipped_at']) or timezone.now()
                    locked.tracking_number = record['tracking']
                    locked.carrier = record['carrier']
                    # Shipped implies packed. Backfilling packed_at keeps the
                    # existing packed-orders history and its date filters whole.
                    if not locked.packed_at:
                        locked.packed_at = locked.shipped_at
                    locked.save(update_fields=[
                        'status', 'ready_to_pack', 'shipped_at', 'tracking_number',
                        'carrier', 'packed_at', 'updated_at',
                    ])

                    if BinService.release(locked, reason='shipped per ShipStation'):
                        result['bins_freed'] += 1

                result['marked_shipped'] += 1
                if record['tracking']:
                    result['with_tracking'] += 1
                logger.info(
                    "Order %s marked shipped from ShipStation (tracking=%s)",
                    locked.number, record['tracking'] or 'none',
                )
            except Exception as exc:  # noqa: BLE001 - one bad order must not stop the rest
                message = f"Order {order.number}: {exc}"
                logger.error("ShipStation sync error - %s", message, exc_info=True)
                result['errors'].append(message)

        if dry_run:
            result['marked_shipped'] = len(marked)
            result['with_tracking'] = sum(1 for _, r in marked if r['tracking'])
            result['preview'] = [
                {
                    'order': o.number, 'status': o.status,
                    'bin': o.current_bin.label if o.current_bin else None,
                    'shipped_at': r['shipped_at'], 'tracking': r['tracking'] or None,
                }
                for o, r in marked
            ]
            return result

        # Freed slots are no use to anyone until the queue is let in.
        if result['bins_freed']:
            admission = BinService.admit_orders()
            result['admitted'] = admission.get('admitted', 0)

        config.shipstation_last_sync_at = now
        config.save(update_fields=['shipstation_last_sync_at', 'updated_at'])

        if result['marked_shipped']:
            logger.info(
                "ShipStation sync: %d orders marked shipped, %d bins freed, %d admitted",
                result['marked_shipped'], result['bins_freed'], result.get('admitted', 0),
            )
        return result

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
