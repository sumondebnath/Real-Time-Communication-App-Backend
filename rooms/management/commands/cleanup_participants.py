from django.core.management.base import BaseCommand
from django.utils import timezone

from rooms.models import Participant


class Command(BaseCommand):
    """Close open participant rows.

    For single-instance restarts only: on a multi-instance deployment this would
    also close rows belonging to sockets still connected to other workers.
    """

    help = "Close all participant rows with left_at IS NULL (single-instance restarts only)."

    def handle(self, *args, **options):
        count = Participant.objects.filter(left_at__isnull=True).update(left_at=timezone.now())
        self.stdout.write(f"Closed {count} participant row(s).")
