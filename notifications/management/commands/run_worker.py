import logging
import time

from django.core.management.base import BaseCommand

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = (
        "Background worker: sends and retries ticket deliveries (WhatsApp via LJK, "
        "email via Resend), confirms M-Pesa payments that missed their callback (STK Query), "
        "expires unpaid seat holds, tells waitlists when tickets come back, sends day-before "
        "reminders, creates the automatic Friday / KES 100,000 payout requests and moves old Cloudinary images into storage. Run once from cron, or with --loop as a worker process."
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
        from events.payout_runs import create_automatic_payouts
        from notifications.extra import notify_waitlists, send_day_before_reminders
        from notifications.service import process_due_deliveries
        from shereheapi.media import move_cloudinary_images, recover_missing_images

        for name, job in (
            ("reconcile", reconcile_pending_payments),
            ("deliveries", process_due_deliveries),
            ("expire", expire_unpaid_bookings),
            ("waitlist", notify_waitlists),
            ("reminders", send_day_before_reminders),
            ("payouts", create_automatic_payouts),
            ("media", move_cloudinary_images),
            ("media-recover", recover_missing_images),
        ):
            try:
                result = job()
                if result:
                    self.stdout.write(f"{name}: {result}")
            except Exception:
                logger.exception("[WORKER] %s job failed", name)
