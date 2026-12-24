from django.core.management.base import BaseCommand

from bookings.reconcile import expire_unpaid_bookings


class Command(BaseCommand):
    help = (
        "Marks unpaid PENDING bookings past their seat hold as EXPIRED. "
        "Bookings are never deleted, so a late M-Pesa payment still finds its booking. "
        "`run_worker` does this automatically."
    )

    def handle(self, *args, **options):
        count = expire_unpaid_bookings()
        self.stdout.write(self.style.SUCCESS(f"Expired {count} unpaid booking(s)"))
