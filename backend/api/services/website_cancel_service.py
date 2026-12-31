"""
Tell the website that an order was cancelled in ShipStation.

Cancelling happens in ShipStation. Until the website is told, the customer's
order stays open there and they can still be charged for goods that will never
be sent. This closes that gap.

The endpoint is the website's own cancel: it releases or refunds the card,
restores gift card balances, puts the stock back and tells the POS. That makes
every call here a real financial action, which drives three rules:

1. It is off unless WEBSITE_CANCEL_ENABLED is set. The client asked for one
   approved test order before it runs for everything.
2. A refusal (404/409) is final. We never retry it; a person is shown the
   reason instead.
3. Only a transport failure (429/5xx/timeout) is retried, and the endpoint is
   idempotent, so a retry cannot refund twice.

Written against Capital C's spec, `picker-cancel-api.md` in the repo root.
"""
import logging
from typing import Optional, Tuple

import requests
from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from ..models import Order
from .picking_key import extract as extract_picking_key

logger = logging.getLogger(__name__)


class WebsiteCancelResult:
    """Outcome of one call, in the terms the caller cares about."""

    def __init__(self, state: str, detail: str = '', already: bool = False,
                 http_status: Optional[int] = None, payload: Optional[dict] = None):
        self.state = state
        self.detail = detail
        self.already = already
        self.http_status = http_status
        self.payload = payload or {}

    @property
    def ok(self) -> bool:
        return self.state == Order.WEBSITE_CANCEL_SENT

    def __repr__(self):
        return f"<WebsiteCancel {self.state} http={self.http_status} {self.detail!r}>"


class WebsiteCancelService:

    # 409 and 404 mean the website will never accept this order. Retrying
    # cannot change the answer and only burns the endpoint.
    FINAL_STATUSES = (404, 409)

    # Not every refusal needs a human. The website declines both for "this is
    # already finished" reasons and for "somebody must do this by hand in
    # admin" reasons, and treating them alike would bury the handful that
    # matter under a pile that nobody should touch.
    #
    # Phrases that mean the order is already settled - no money is owed, no
    # action is needed, we just stop asking.
    SETTLED_PHRASES = (
        'returned',
        'already shipped',
        'already has a refund',
        'refund or a return',
        'picked up',
        'accepted',
        'intransit',
        'in transit',
    )
    # 401 is a configuration fault, not an order fault. It is not the order's
    # problem, so the order is left pending rather than blamed.
    AUTH_STATUSES = (401, 403)

    @staticmethod
    def api_key() -> str:
        """
        The key to send.

        Capital C dropped the idea of a separate key: the picking feed's own
        code now also authorises cancelling. So this falls back to the code at
        the end of the picking address, which is already configured and in use.

        An explicit WEBSITE_CANCEL_API_KEY still wins, so the two can be split
        again later without a code change.
        """
        explicit = (getattr(settings, 'WEBSITE_CANCEL_API_KEY', '') or '').strip()
        if explicit:
            return explicit

        # The live address is the one in the database; settings is the
        # fallback the importer itself uses.
        try:
            from ..models import APIConfiguration
            url = APIConfiguration.get_config().api_base_url
        except Exception:  # noqa: BLE001 - config row may not exist yet
            url = ''
        return extract_picking_key(url) or extract_picking_key(
            getattr(settings, 'EXTERNAL_API_URL', '')
        )

    @classmethod
    def has_credentials(cls) -> bool:
        """
        Enough to make a call: a key and somewhere to send it.

        Deliberately separate from the on/off switch. The switch exists to
        stop the SYNC firing cancellations on its own; it is not meant to stop
        an operator who has deliberately typed `--test 556697`, which is the
        one approved manual test the client asked for.
        """
        return bool(cls.api_key() and getattr(settings, 'WEBSITE_CANCEL_URL', ''))

    @classmethod
    def is_configured(cls) -> bool:
        """Ready AND switched on - what the automatic sweep requires."""
        return bool(
            getattr(settings, 'WEBSITE_CANCEL_ENABLED', False)
            and cls.has_credentials()
        )

    @staticmethod
    def url_for(order_number: str) -> str:
        template = getattr(settings, 'WEBSITE_CANCEL_URL', '')
        return template.replace('{order_number}', str(order_number))

    @classmethod
    def should_notify(cls, order: Order) -> Optional[bool]:
        """
        Whether the customer should get the website's cancellation email.

        Returns False for the historic backlog and None - meaning "leave the
        field out, let the website do its normal thing" - for new ones. The
        client was explicit: no emails about orders cancelled weeks ago.

        With no cutoff configured everything counts as backlog. That is the
        safe way round; the harm named was emailing people about old orders.
        """
        raw = (getattr(settings, 'WEBSITE_CANCEL_BACKLOG_BEFORE', '') or '').strip()
        if not raw:
            return False

        cutoff = parse_datetime(raw)
        if cutoff is None:
            logger.warning(
                "WEBSITE_CANCEL_BACKLOG_BEFORE=%r is not a datetime - "
                "treating every order as backlog", raw,
            )
            return False
        if timezone.is_naive(cutoff):
            cutoff = timezone.make_aware(cutoff)

        cancelled_at = order.cancelled_at
        if cancelled_at is None:
            # No timestamp means we cannot prove it is recent, so treat it as
            # old and stay quiet.
            return False
        return False if cancelled_at < cutoff else None

    @classmethod
    def pending_queryset(cls):
        """
        Cancelled orders the website has not been told about yet.

        Refused ones are excluded: they need a person, not another attempt.
        """
        return Order.objects.filter(
            status='cancelled',
            website_cancel_state__in=[
                Order.WEBSITE_CANCEL_NOT_NEEDED,
                Order.WEBSITE_CANCEL_PENDING,
                Order.WEBSITE_CANCEL_FAILED,
            ],
        ).order_by('cancelled_at')

    # ── one order ────────────────────────────────────────────────────────────

    @classmethod
    def cancel_order(cls, order: Order, notify: Optional[bool] = '__auto__',
                     dry_run: bool = False) -> WebsiteCancelResult:
        """
        Tell the website about one cancelled order.

        `notify` defaults to the backlog rule. Pass True or False to override,
        or None to leave the field out entirely.
        """
        # Only credentials are required here, not the switch: a single order
        # sent by hand is the client's approved test, and it has to be
        # possible before the switch is turned on for everything.
        if not cls.has_credentials():
            return WebsiteCancelResult(
                Order.WEBSITE_CANCEL_PENDING,
                'No cancel key or URL configured',
            )

        if notify == '__auto__':
            notify = cls.should_notify(order)

        body = {
            'reason': 'Cancelled in ShipStation',
            'source': 'warehouse_picker',
        }
        if order.cancelled_at:
            body['cancelled_at'] = order.cancelled_at.isoformat()
        # Left out entirely when None - the spec treats absent and true the
        # same, and absent is what the client asked for on new cancellations.
        if notify is not None:
            body['notify'] = notify

        url = cls.url_for(order.number)

        if dry_run:
            return WebsiteCancelResult(
                Order.WEBSITE_CANCEL_PENDING,
                f"DRY RUN would POST {url} {body}",
                payload=body,
            )

        try:
            response = requests.post(
                url,
                json=body,
                headers={
                    'Authorization': f"Bearer {cls.api_key()}",
                    'Content-Type': 'application/json',
                    'Accept': 'application/json',
                },
                timeout=getattr(settings, 'WEBSITE_CANCEL_TIMEOUT', 30),
            )
        except requests.RequestException as exc:
            # No answer at all. The order may or may not have been cancelled
            # on the far side, which is exactly why the endpoint is idempotent.
            return cls._record(
                order,
                WebsiteCancelResult(Order.WEBSITE_CANCEL_FAILED, f"No answer: {exc}"),
            )

        return cls._record(order, cls._interpret(response))

    @classmethod
    def _interpret(cls, response) -> WebsiteCancelResult:
        try:
            payload = response.json()
        except ValueError:
            payload = {}

        status = response.status_code
        detail = str(payload.get('detail') or payload.get('error') or '')[:500]

        if status == 200 and payload.get('ok'):
            return WebsiteCancelResult(
                Order.WEBSITE_CANCEL_SENT,
                'Already cancelled on the website' if payload.get('already') else '',
                already=bool(payload.get('already')),
                http_status=status, payload=payload,
            )

        if status in cls.AUTH_STATUSES:
            # A bad key is our fault, not the order's. Reported loudly and the
            # order left alone so it is picked up once the key is fixed.
            logger.error("Website cancel rejected the API key (HTTP %s)", status)
            return WebsiteCancelResult(
                Order.WEBSITE_CANCEL_PENDING,
                f"Website rejected the API key (HTTP {status})",
                http_status=status, payload=payload,
            )

        if status in cls.FINAL_STATUSES:
            text = detail or ('Order not found on the website' if status == 404
                              else 'Website will not cancel this order')
            lowered = text.lower()
            if any(phrase in lowered for phrase in cls.SETTLED_PHRASES):
                # Already finished on the website. Nothing is owed and nobody
                # needs to act, so this counts as done rather than as a job.
                return WebsiteCancelResult(
                    Order.WEBSITE_CANCEL_SENT,
                    f"Already settled on the website: {text}",
                    already=True, http_status=status, payload=payload,
                )
            return WebsiteCancelResult(
                Order.WEBSITE_CANCEL_REFUSED, text,
                http_status=status, payload=payload,
            )

        # 429, 5xx, and a 200 that did not say ok
        return WebsiteCancelResult(
            Order.WEBSITE_CANCEL_FAILED,
            detail or f"HTTP {status}",
            http_status=status, payload=payload,
        )

    @staticmethod
    def _record(order: Order, result: WebsiteCancelResult) -> WebsiteCancelResult:
        order.website_cancel_state = result.state
        order.website_cancel_attempts = (order.website_cancel_attempts or 0) + 1
        order.website_cancel_detail = result.detail[:500]
        if result.ok:
            order.website_cancel_at = timezone.now()
        order.save(update_fields=[
            'website_cancel_state', 'website_cancel_attempts',
            'website_cancel_detail', 'website_cancel_at', 'updated_at',
        ])

        if result.state == Order.WEBSITE_CANCEL_REFUSED:
            logger.warning(
                "Website refused to cancel order %s: %s", order.number, result.detail,
            )
        elif result.state == Order.WEBSITE_CANCEL_FAILED:
            logger.warning(
                "Website cancel failed for order %s (attempt %d): %s",
                order.number, order.website_cancel_attempts, result.detail,
            )
        return result

    # ── the sweep ────────────────────────────────────────────────────────────

    @classmethod
    def sync_pending(cls, limit: Optional[int] = None, dry_run: bool = False) -> dict:
        """
        Work through cancelled orders the website has not been told about.

        Capped per run so a first live pass cannot fire hundreds of refunds in
        one burst. Anything left over goes on the next sync.
        """
        out = {
            'enabled': cls.is_configured(), 'considered': 0, 'sent': 0,
            'already': 0, 'refused': 0, 'failed': 0, 'skipped': 0,
            'dry_run': dry_run, 'errors': [], 'needs_attention': [],
        }
        if not cls.is_configured():
            out['skipped'] = cls.pending_queryset().count()
            return out

        if limit is None:
            limit = getattr(settings, 'WEBSITE_CANCEL_BATCH_LIMIT', 25)

        for order in cls.pending_queryset()[:limit]:
            out['considered'] += 1
            try:
                result = cls.cancel_order(order, dry_run=dry_run)
            except Exception as exc:  # noqa: BLE001 - one bad order must not stop the rest
                logger.error("Website cancel crashed on %s", order.number, exc_info=True)
                out['errors'].append(f"{order.number}: {exc}")
                continue

            if result.ok:
                out['already' if result.already else 'sent'] += 1
            elif result.state == Order.WEBSITE_CANCEL_REFUSED:
                out['refused'] += 1
                out['needs_attention'].append({
                    'number': order.number, 'reason': result.detail,
                })
            else:
                out['failed'] += 1

        remaining = cls.pending_queryset().count()
        if remaining:
            out['remaining'] = remaining
        return out
