"""
Export the cancelled orders waiting to be sent to the website, as CSV.

Capital C asked for this list: they have found orders cancelled in ShipStation
that are still open on the website, and want to compare against ours.

    python manage.py export_cancelled
    python manage.py export_cancelled --out /tmp/cancelled.csv
    python manage.py export_cancelled --all

By default only the ones still waiting are listed. --all adds the ones already
sent or refused, so the whole picture can be compared in one go.
"""
import csv
import sys

from django.core.management.base import BaseCommand
from django.db.models import Sum

from api.models import Order


class Command(BaseCommand):
    help = "Export cancelled orders as CSV for comparison with the website"

    def add_arguments(self, parser):
        parser.add_argument('--out', help='Write to this file instead of the screen')
        parser.add_argument('--all', action='store_true',
                            help='Include orders already sent or refused')

    def handle(self, *args, **opts):
        qs = Order.objects.filter(status='cancelled')
        if not opts['all']:
            qs = qs.filter(website_cancel_state__in=[
                Order.WEBSITE_CANCEL_NOT_NEEDED,
                Order.WEBSITE_CANCEL_PENDING,
                Order.WEBSITE_CANCEL_FAILED,
            ])
        qs = qs.annotate(picked=Sum('items__qty_picked')).order_by('cancelled_at', 'number')

        handle = open(opts['out'], 'w', newline='') if opts['out'] else sys.stdout
        try:
            writer = csv.writer(handle)
            writer.writerow([
                'order_number',
                'detected_cancelled_at',   # when OUR sync saw it, not the real time
                'customer_name',
                'items',
                'units_picked_here',
                'website_cancel_state',
                'website_cancel_detail',
            ])
            count = 0
            for o in qs:
                writer.writerow([
                    o.number,
                    o.cancelled_at.strftime('%Y-%m-%d %H:%M') if o.cancelled_at else '',
                    o.customer_name,
                    o.items.count(),
                    o.picked or 0,
                    o.website_cancel_state or 'waiting',
                    o.website_cancel_detail or '',
                ])
                count += 1
        finally:
            if opts['out']:
                handle.close()

        if opts['out']:
            self.stdout.write(self.style.SUCCESS(f"{count} order(s) written to {opts['out']}"))
            self.stdout.write(
                "Note for Capital C: detected_cancelled_at is when our sync first saw "
                "the cancellation, not when it happened in ShipStation."
            )
