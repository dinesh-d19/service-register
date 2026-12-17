"""Print a new VAPID key pair for browser push notifications, ready to paste into .env.

    python manage.py vapid_keys

Make one pair per server and keep it: changing it means every device must turn
notifications on again.
"""

from django.core.management.base import BaseCommand

from core.push import generate_keys


class Command(BaseCommand):
    help = "Print a VAPID key pair (VAPID_PUBLIC_KEY / VAPID_PRIVATE_KEY) for .env."

    def handle(self, *args, **options):
        public, private = generate_keys()
        self.stdout.write(f"VAPID_PUBLIC_KEY={public}\nVAPID_PRIVATE_KEY={private}")
