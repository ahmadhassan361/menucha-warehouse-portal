"""
Register, list or remove the ShipStation webhooks that point at this server.

    python manage.py shipstation_webhooks --list
    python manage.py shipstation_webhooks --register
    python manage.py shipstation_webhooks --delete <id>

The webhook is only the fast path. The ten-minute poll in the order sync stays
on as the backstop, so a delivery that never arrives costs at most one cycle.
"""
from django.core.management.base import BaseCommand

from api.services import ShipStationError, ShipStationService


class Command(BaseCommand):
    help = "Manage ShipStation webhook subscriptions for this server"

    def add_arguments(self, parser):
        parser.add_argument('--list', action='store_true', help='Show current subscriptions')
        parser.add_argument('--register', action='store_true',
                            help='Point ShipStation at this server (skips anything already set up)')
        parser.add_argument('--delete', type=int, metavar='ID',
                            help='Remove one subscription by its ShipStation id')

    def handle(self, *args, **options):
        if not ShipStationService.is_configured():
            self.stdout.write(self.style.ERROR(
                'ShipStation is not configured. Set SHIPSTATION_ENABLED, '
                'SHIPSTATION_API_KEY and SHIPSTATION_API_SECRET.'
            ))
            return

        try:
            if options['delete']:
                ShipStationService._get(f"/webhooks/{options['delete']}")  # 404s early if absent
                import requests
                requests.delete(
                    f"{ShipStationService.BASE_URL}/webhooks/{options['delete']}",
                    headers=ShipStationService._headers(), timeout=30,
                )
                self.stdout.write(self.style.SUCCESS(f"Deleted webhook {options['delete']}"))
                return

            if options['register']:
                result = ShipStationService.register_webhooks()
                if not result['ok']:
                    self.stdout.write(self.style.ERROR(result['error']))
                    return
                self.stdout.write(self.style.SUCCESS('Webhooks registered.'))
                self.stdout.write(f"  target  : {result['target_url']}")
                self.stdout.write(f"  created : {', '.join(result['created']) or 'none'}")
                self.stdout.write(f"  already set up: {', '.join(result['skipped']) or 'none'}")
                return

            # default: list
            target = ShipStationService.webhook_url()
            self.stdout.write(f"This server's callback URL: {target or '(not configured)'}")
            hooks = ShipStationService.list_webhooks()
            if not hooks:
                self.stdout.write('No webhooks registered in ShipStation.')
                return
            for hook in hooks:
                url = hook.get('targetUrl') or hook.get('target_url') or ''
                mine = ' <- this server' if target and url == target else ''
                self.stdout.write(
                    f"  id={hook.get('WebHookID') or hook.get('webHookID') or hook.get('id')}  "
                    f"{hook.get('event')}  {url}{mine}"
                )
        except ShipStationError as exc:
            self.stdout.write(self.style.ERROR(str(exc)))
