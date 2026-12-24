import logging
import time

from django.core.management.base import BaseCommand

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = (
        "Background worker: sends and retries ticket deliveries (WhatsApp/SMS via LJK, "
        "email via Resend), confirms M-Pesa payments that missed their callback (STK Query), "
        "and expires unpaid seat holds. Run once from cron, or with --loop as a worker process."
    )

    def add_arguments(self, parser):
        parser.add_argument("--loop", action="store_true", help="Keep running.")
        parser.add_argument("--interval", type=int, default=30, help="Seconds between runs.")

    def handle(self, *args, **options):
        while True:
            self.run_once()
            if not options["loop"]:
                break
            time.sleep(options["interval"])

    def run_once(self):
        from bookings.reconcile import expire_unpaid_bookings, reconcile_pending_payments
        from notifications.service import process_due_deliveries

        for name, job in (
            ("reconcile", reconcile_pending_payments),
            ("deliveries", process_due_deliveries),
            ("expire", expire_unpaid_bookings),
        ):
            try:
                result = job()
                if result:
                    self.stdout.write(f"{name}: {result}")
            except Exception:
                logger.exception("[WORKER] %s job failed", name)
