"""
Poll ShipStation and move shipped orders off the floor.

    python manage.py sync_shipstation --test        # credentials only
    python manage.py sync_shipstation --dry-run     # show, change nothing
    python manage.py sync_shipstation --days 30     # widen the window
    python manage.py sync_shipstation               # normal run
"""
from django.core.management.base import BaseCommand

from api.services import ShipStationService


class Command(BaseCommand):
    help = "Mark orders shipped using ShipStation as the source of truth"

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true',
                            help='Report what would change without touching anything')
        parser.add_argument('--days', type=int, default=None,
                            help='Look back this many days instead of since the last run')
        parser.add_argument('--test', action='store_true',
                            help='Check credentials and list the connected stores, then stop')

    def handle(self, *args, **options):
        if not ShipStationService.is_configured():
            self.stdout.write(self.style.ERROR(
                'ShipStation is not configured. Set SHIPSTATION_ENABLED=True, '
                'SHIPSTATION_API_KEY and SHIPSTATION_API_SECRET in the environment.'
            ))
            return

        if options['test']:
            probe = ShipStationService.test_connection()
            if not probe['ok']:
                self.stdout.write(self.style.ERROR(f"Connection failed: {probe['error']}"))
                return
            self.stdout.write(self.style.SUCCESS('Connected to ShipStation.'))
            for store in probe['stores']:
                flag = 'active' if store['active'] else 'inactive'
                self.stdout.write(f"  store {store['id']}  {store['name']}  ({flag})")
            return

        result = ShipStationService.sync_shipped(
            days=options['days'], dry_run=options['dry_run']
        )

        for error in result['errors']:
            self.stdout.write(self.style.ERROR(f"  ! {error}"))

        if result['dry_run']:
            self.stdout.write(self.style.WARNING('DRY RUN - nothing was changed'))
        else:
            self.stdout.write(self.style.SUCCESS('ShipStation sync complete'))

        self.stdout.write(f"  window from        : {result['window_start']}")
        self.stdout.write(f"  shipped in window  : {result['checked_shipped']}")
        self.stdout.write(f"  cancelled in window: {result['checked_cancelled']}")

        verb = 'to mark' if result['dry_run'] else 'marked'
        self.stdout.write(f"  orders {verb} shipped  : {result['marked_shipped']}")
        self.stdout.write(f"  orders {verb} cancelled: {result['marked_cancelled']}")
        self.stdout.write(f"  with tracking      : {result['with_tracking']}")
        self.stdout.write(f"  awaiting restock   : {result['awaiting_restock']}")

        if result['dry_run']:
            for row in result.get('preview', []):
                stock = f"  picked={row['picked_units']}" if row['picked_units'] else ''
                self.stdout.write(
                    f"    {row['action'].upper():<7} {row['order']:<12} "
                    f"bin={str(row['bin'] or '-'):<6} tracking={row['tracking'] or '-'}{stock}"
                )
        else:
            self.stdout.write(f"  bins freed         : {result['bins_freed']}")
            self.stdout.write(f"  orders admitted    : {result['admitted']}")
            if result['skipped_not_live']:
                self.stdout.write(f"  skipped (changed under us): {result['skipped_not_live']}")

        if result['awaiting_restock']:
            self.stdout.write(self.style.WARNING(
                f"  {result['awaiting_restock']} cancelled order(s) still hold a bin until "
                "their picked stock is put back - see the Cancelled page"
            ))

        part = result.get('skipped_part_shipped') or []
        if part:
            self.stdout.write(self.style.WARNING(
                f"  NEEDS REVIEW - shipped in ShipStation but part-shipped here: {len(part)}"
            ))
            for number in part:
                self.stdout.write(f"    order {number}")
