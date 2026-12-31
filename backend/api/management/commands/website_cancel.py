"""
Tell the website about orders cancelled in ShipStation.

The client asked for a specific order of events:

  1. One test order, approved by her and Shaul, before anything else runs.
  2. Old cancellations go with "notify": false - no emails about old orders.
  3. New ones leave "notify" out, so the customer gets the usual email.

So this command does nothing in bulk unless asked, and --test does exactly one
order and prints the whole exchange.

    python manage.py website_cancel --list
    python manage.py website_cancel --test 555783 --dry-run
    python manage.py website_cancel --test 555783
    python manage.py website_cancel --dry-run
    python manage.py website_cancel --limit 25
"""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from api.models import Order
from api.services.website_cancel_service import WebsiteCancelService


class Command(BaseCommand):
    help = "Cancel orders on the website that were cancelled in ShipStation"

    def add_arguments(self, parser):
        parser.add_argument('--test', metavar='ORDER_NUMBER',
                            help='Send exactly one order and show the full exchange')
        parser.add_argument('--list', action='store_true',
                            help='Show what is waiting, send nothing')
        parser.add_argument('--dry-run', action='store_true',
                            help='Show what would be sent, send nothing')
        parser.add_argument('--limit', type=int, default=None)
        parser.add_argument('--notify', choices=['true', 'false', 'omit'],
                            help='Override the backlog rule for this run')

    def handle(self, *args, **opts):
        self._show_config()

        if opts['list']:
            return self._list()
        if opts['test']:
            return self._test(opts)
        return self._bulk(opts)

    # ── config ───────────────────────────────────────────────────────────────

    def _show_config(self):
        on = WebsiteCancelService.is_configured()
        cutoff = getattr(settings, 'WEBSITE_CANCEL_BACKLOG_BEFORE', '') or '(not set)'
        self.stdout.write(self.style.MIGRATE_HEADING("Website cancel"))
        self.stdout.write(
            f"  enabled : {'YES' if on else 'NO'}"
            f"{'' if on else '  <- nothing will be sent'}"
        )
        self.stdout.write(f"  url     : {getattr(settings, 'WEBSITE_CANCEL_URL', '')}")
        key = WebsiteCancelService.api_key()
        explicit = bool((getattr(settings, 'WEBSITE_CANCEL_API_KEY', '') or '').strip())
        if not key:
            where = 'MISSING'
        elif explicit:
            where = 'set explicitly'
        else:
            where = 'from the picking address'
        # Never the key itself - it can refund cards now.
        self.stdout.write(f"  key     : {where}{f' (ends ...{key[-4:]})' if key else ''}")
        self.stdout.write(f"  backlog : cancelled before {cutoff} -> notify=false")
        if cutoff == '(not set)':
            self.stdout.write(self.style.WARNING(
                "            no cutoff set, so EVERY order is treated as backlog "
                "(notify=false). That is the safe default."
            ))
        self.stdout.write("")

    # ── listing ──────────────────────────────────────────────────────────────

    def _list(self):
        pending = WebsiteCancelService.pending_queryset()
        refused = Order.objects.filter(website_cancel_state=Order.WEBSITE_CANCEL_REFUSED)
        sent = Order.objects.filter(website_cancel_state=Order.WEBSITE_CANCEL_SENT)

        self.stdout.write(f"waiting to send : {pending.count()}")
        self.stdout.write(f"already sent    : {sent.count()}")
        self.stdout.write(f"needs a person  : {refused.count()}")

        if pending.exists():
            self.stdout.write("\nNext up:")
            for o in pending[:15]:
                notify = WebsiteCancelService.should_notify(o)
                label = 'notify=false' if notify is False else 'normal email'
                when = o.cancelled_at.strftime('%Y-%m-%d') if o.cancelled_at else '?'
                self.stdout.write(f"  {o.number:<12} cancelled {when}  {label}")

        if refused.exists():
            self.stdout.write(self.style.WARNING("\nRefused by the website - need staff:"))
            for o in refused[:20]:
                self.stdout.write(f"  {o.number:<12} {o.website_cancel_detail}")

    # ── one order ────────────────────────────────────────────────────────────

    def _test(self, opts):
        number = opts['test'].strip()
        order = Order.objects.filter(number=number).first()
        if order is None:
            raise CommandError(f"No order {number} here")

        if order.status != 'cancelled':
            self.stdout.write(self.style.WARNING(
                f"Order {number} is '{order.status}', not cancelled. "
                f"The test is meant for an order already cancelled in ShipStation."
            ))

        notify = self._notify_override(opts)
        if notify == '__auto__':
            notify = WebsiteCancelService.should_notify(order)

        self.stdout.write(self.style.MIGRATE_HEADING(f"Test order {number}"))
        self.stdout.write(f"  status here   : {order.status}")
        self.stdout.write(f"  cancelled at  : {order.cancelled_at}")
        self.stdout.write(f"  notify        : {'omitted (normal email)' if notify is None else notify}")
        self.stdout.write(f"  url           : {WebsiteCancelService.url_for(number)}")

        if not opts['dry_run'] and not WebsiteCancelService.is_configured():
            # The switch being off stops the automatic sweep. It does not stop
            # this, and the operator should know that before pressing enter.
            self.stdout.write(self.style.WARNING(
                "\n  The sweep is still switched OFF - only this one order will be sent."
            ))
        self.stdout.write("")

        result = WebsiteCancelService.cancel_order(
            order, notify=notify, dry_run=opts['dry_run'],
        )

        self.stdout.write(f"  http    : {result.http_status}")
        self.stdout.write(f"  state   : {result.state or 'not needed'}")
        self.stdout.write(f"  detail  : {result.detail or '-'}")
        self.stdout.write(f"  payload : {result.payload}")

        if opts['dry_run']:
            import json as _json
            self.stdout.write("\n  This is exactly what would be sent:\n")
            self.stdout.write(f"    POST {WebsiteCancelService.url_for(number)}")
            self.stdout.write("    Authorization: Bearer <the picking code>")
            self.stdout.write("    Content-Type: application/json\n")
            for line in _json.dumps(result.payload, indent=2).splitlines():
                self.stdout.write(f"    {line}")

        if opts['dry_run']:
            self.stdout.write(self.style.WARNING("\nDRY RUN - nothing was sent"))
        elif result.ok:
            self.stdout.write(self.style.SUCCESS(
                f"\nDone. Send order {number} to Mindy and Shaul and wait for their OK "
                f"before setting WEBSITE_CANCEL_ENABLED for everything."
            ))
        else:
            self.stdout.write(self.style.ERROR("\nNot cancelled. See above."))

    # ── everything waiting ───────────────────────────────────────────────────

    def _bulk(self, opts):
        if opts['notify']:
            raise CommandError("--notify is only for --test; a bulk run follows the backlog rule")

        out = WebsiteCancelService.sync_pending(
            limit=opts['limit'], dry_run=opts['dry_run'],
        )
        for key in ('considered', 'sent', 'already', 'refused', 'failed', 'skipped'):
            self.stdout.write(f"  {key:<11}: {out[key]}")
        if out.get('remaining'):
            self.stdout.write(f"  remaining  : {out['remaining']} (next run)")

        for row in out['needs_attention']:
            self.stdout.write(self.style.WARNING(
                f"  NEEDS A PERSON  {row['number']}: {row['reason']}"
            ))
        for err in out['errors']:
            self.stdout.write(self.style.ERROR(f"  ERROR {err}"))

        if out['dry_run']:
            self.stdout.write(self.style.WARNING("\nDRY RUN - nothing was sent"))

    @staticmethod
    def _notify_override(opts):
        if not opts['notify']:
            return '__auto__'
        return {'true': True, 'false': False, 'omit': None}[opts['notify']]
