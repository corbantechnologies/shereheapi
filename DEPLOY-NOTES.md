# Sherehe P0/P1 fixes: deploy notes (13 Nov 2026)

These changes were merged on 24 Dec 2026 (shereheapi #21, shereheticketskenya #24).

- API: `shereheapi`. 62 files, 38 automated tests (`python manage.py test`), all passing.
- Frontend: `shereheticketskenya`. 8 files. `tsc` and `next build` pass.
- The same changes are saved as patches next to this file: `shereheapi-p0-p1.patch` and `shereheticketskenya-p0-p1.patch`.

## 1. New and changed environment variables (API)

See `shereheapi/.env.example` for the full list. These ones matter:

| Variable | What it does |
| --- | --- |
| `DEBUG` | Now defaults to **False**. Set `DEBUG=True` only on a dev machine. |
| `SECRET_KEY` | **Required** when DEBUG is False. The app won't start without it. |
| `ALLOWED_HOSTS` | Defaults to localhost. Set it to the API domain. |
| `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS` | The frontend domain(s). "Allow all origins" is off now. |
| `MPESA_CALLBACK_SECRET` | **Required for payments.** A long random string. Callbacks go to `{BASE_URL}/api/v1/mpesa/callback/<secret>/`. The old `MPESA_CALLBACK_URL` variable is no longer used. |
| `BASE_URL` | Must be the public API URL, because it builds the callback URL and the QR image URLs. |
| `MPESA_VERIFY_WITH_QUERY` | Default True. Each success callback is checked with Daraja STK Query before tickets are issued. |
| `MPESA_ALLOWED_CALLBACK_IPS` | Optional. Safaricom's callback IPs, comma separated. |
| `PAYMENT_TIMEOUT_MINUTES` | Default 15. How long an unpaid booking holds its seats. |
| `REQUIRE_ORGANIZER_APPROVAL` | Default True. New organizers can't publish events or request payouts until an admin ticks **Is verified organizer** in Django admin (Users). |
| `MARKETING_AGENCY_API_URL`, `MARKETING_AGENCY_API_KEY` | The LJK developer API and a Sherehe API key created in the LJK portal (`ljk_live_...`). The Sherehe business on LJK needs API access and credits. |
| `LJK_TICKET_TEMPLATE_NAME`, `LJK_TICKET_TEMPLATE_LANGUAGE` | The approved WhatsApp template for tickets (see section 3). If empty, tickets go by email only. |
| `LJK_OTP_TEMPLATE_NAME`, `LJK_OTP_TEMPLATE_LANGUAGE` | The approved WhatsApp Authentication template for payout-number codes (see section 3). Without it organizers can't confirm a payout number. |
| `LJK_REMINDER_TEMPLATE_NAME`, `LJK_WAITLIST_TEMPLATE_NAME`, `LJK_EXTRA_TEMPLATE_LANGUAGE` | Optional templates for the day-before reminder and the "tickets are back" waitlist alert (see section 3). If empty, those go by email only. |
| `AUTO_PAYOUTS_ENABLED`, `AUTO_PAYOUT_THRESHOLD` | Automatic payout requests (default off; turn on with True. Threshold KES 100,000). See section 6. |
| `REDIS_URL` | Optional but recommended. The Railway Redis service's URL (reference it from Redis in **both** web and worker). Rate limits, the gate wrong-PIN lock and the public events list are then shared by every process. Without it each process keeps its own memory cache. |
| `PUBLIC_EVENTS_CACHE_SECONDS` | Default 60. How long the public events list and category/town counts can be served from cache. Editing an event or ticket type clears it at once; `0` turns it off. |
| `WEB_CONCURRENCY`, `GUNICORN_THREADS` | Defaults 3 and 4: 3 gunicorn workers with 4 threads each, so one slow request no longer blocks everyone. Lower `WEB_CONCURRENCY` to 2 if the service runs short of memory. |
| `BUCKET`, `ENDPOINT`, `REGION`, `ACCESS_KEY_ID`, `SECRET_ACCESS_KEY` | The Railway bucket for uploaded images (event posters, logos, banners). Reference them from the bucket in **both** web and worker. Without a bucket images go to the server's disk and are lost on each deploy. Images are shown at `{BASE_URL}/media/...`, which redirects to a one-hour signed link (Railway buckets are private). `BUCKET_ADDRESSING_STYLE` (default `virtual`): set `path` only if the bucket's Credentials tab says so. |
| `CLOUDINARY_NAME` | Keep it only until old images are moved: the worker copies images still on Cloudinary into the bucket, 20 at a time. When its log stops showing `media: moved ...`, delete `CLOUDINARY_NAME`, `CLOUDINARY_API_KEY` and `CLOUDINARY_API_SECRET`. |
| `DB_CONN_MAX_AGE` | Default 60 seconds. Database connections are reused between requests. |

Sherehe sends no SMS. Tickets go by WhatsApp, with the buyer's email (Resend) as the backup.

## 2. Processes (Railway)

Migrations run every time the web service starts (`web:` line in the `Procfile`: `migrate`, then gunicorn), so a deploy never goes live on an old database. Nothing to set up in Railway. The worker doesn't migrate; it starts after web on the same database.

Sherehe needs two Railway services, both deployed from this repo and sharing the same variables:

- **web**: no start command needed. Railway uses the `web:` line in the `Procfile` (gunicorn).
- **worker**: a second service from the same repo. In Settings > Deploy > Custom Start Command, enter `python manage.py run_worker --loop --interval 30`. Give it the same variables as web (use shared variables or reference them). **Run this.** It:
  - retries ticket deliveries that failed;
  - confirms M-Pesa payments that never got a callback (STK Query);
  - marks unpaid bookings EXPIRED.

  Without the worker, the first delivery attempt still happens straight after payment, but nothing is retried and missed payments are not reconciled.

**Bucket (required for images):** in the Railway project click **New > Bucket**. In the web and worker services add `BUCKET=${{Bucket.BUCKET}}`, `ENDPOINT=${{Bucket.ENDPOINT}}`, `REGION=${{Bucket.REGION}}`, `ACCESS_KEY_ID=${{Bucket.ACCESS_KEY_ID}}`, `SECRET_ACCESS_KEY=${{Bucket.SECRET_ACCESS_KEY}}` (use the bucket's name if it isn't "Bucket").

**Redis (recommended):** in the Railway project click **New > Database > Redis**. Then in the web and worker services add a variable `REDIS_URL` with the value `${{Redis.REDIS_URL}}` and redeploy. Nothing else to set up.

After the first deploy, create an admin account from the Railway shell (`railway ssh` on the web service): `python manage.py createsuperuser`.

## 3. WhatsApp template on LJK

Create and get approval for a **Utility** template in the Sherehe business on LJK, for example `sherehe_ticket_confirmed`, with exactly 6 body variables:

```
Hi {{1}}, your {{2}} ticket(s) for {{3}} on {{4}} at {{5}} are confirmed.
Your QR pass: {{6}}
Show it at the gate. Enjoy the event!
```

Sherehe sends: name, "2 x Regular", event name, date, venue, ticket link. Meta refuses a body that starts or ends with a variable, so keep text after `{{6}}`. Add the footer "Sherehe Tickets" if you like.

If the buyer gave an email address, the ticket email (with the QR codes) always goes too. That is the backup when the WhatsApp fails, including when Meta fails it minutes later (for example a number that isn't on WhatsApp), which Sherehe doesn't hear about. A buyer with no email whose WhatsApp fails can still open their tickets on the booking page after payment.

Also create an **Authentication** template, for example `sherehe_payout_code`, for payout-number codes. Meta writes the body itself ("{{1}} is your verification code..."); add the "Copy code" button. Payout codes go by WhatsApp only, never by email, because the code has to prove the organizer holds that phone number.

Two more optional **Utility** templates:

- `sherehe_event_reminder`, 5 variables: name, event name, date and time, venue, ticket link. For example: `Hi {{1}}, {{2}} is tomorrow, {{3}} at {{4}}. Your tickets: {{5}} See you there!`
- `sherehe_tickets_back`, 3 variables: name, event name, event link. For example: `Hi {{1}}, tickets for {{2}} are back on sale: {{3}} First come, first served.`

## 4. What the migrations do to existing data

- **Gate PINs:** every event gets a new 8-character PIN (`SH-XXXXXXXX`). Old 5-digit PINs stop working. Organizers can issue a new PIN with the **New** button next to the PIN.
- **Organizer approval:** superusers, and organizers who already have a published event, are auto-approved. Everyone else must be approved in Django admin.
- **Receipts:** `mpesa_receipt_number` is now unique. Blank values are cleared first.
- **QR codes:** old Cloudinary QR images are ignored (they were all the same broken `/tickets/None/` image). QR codes are now generated by the API at `/api/v1/tickets/<reference>/qr.png`, and contain a signed ticket code. Existing tickets get working QR codes automatically.
- **Not changed automatically:** before this fix, `quantity_available` on ticket types was reduced after every sale. If any test ticket types were sold that way, reset their quantity in admin to the real capacity.

## 5. Behaviour changes to know about

- **Prices:** a booking's price is fixed when it is made. FIXED coupons now take the amount off **each ticket** (as the coupon check already showed buyers). A price can't go below 0. A 0-shilling booking is confirmed without M-Pesa.
- **Payment retries:** a failed or cancelled STK push can be retried from the same booking page while the 15-minute hold lasts.
- **Late or unusual payments:** if a payment arrives after the hold expired and the event sold out, or the amount paid is lower than charged, the booking is flagged **requires review** (filter in Django admin; the count shows on the admin dashboard). No tickets are issued, and the buyer needs a refund or a manual decision.
- **Payouts:** organizers must confirm their M-Pesa payout number with a code sent to it by WhatsApp (through LJK), so the number must be on WhatsApp. Payouts always go to that number. Allowed status changes are PENDING to APPROVED or REJECTED, then APPROVED to DISBURSED (which needs the M-Pesa code).
- **Gate:** the PIN is sent in the `X-Gate-Passcode` header. `?pin=` links no longer unlock the gate. 10 wrong PINs from one IP lock it out for 15 minutes. Gate staff no longer see the PIN or M-Pesa receipts.
- **Coupons** are private to the organizer. Buyers only check a code through `/api/v1/coupons/validate/`.
- **Marketing leads** are only saved when the buyer ticks the new opt-in box.
- **Admin UI:** `/admin` pages in the frontend now need a staff account.

## 6. Cleanup and remaining work

- `tickets/dispatch.py` is now a small shim and can be deleted.
- Not done in this round (P2 or later):
  - move the API token out of the browser session;
  - SEO and Open Graph for event pages;
  - sanitize organizer rich text;
  - remove the committed `static/` folder;
  - Redis cache;
  - Sentry;
  - CI;
  - M-Pesa B2C payouts;
  - refunds flow.

## 7. Trying it locally

```
cd shereheapi
pip install -r requirements.txt
set DEBUG=True
python manage.py migrate
python manage.py test
```

To review or commit on your machine:

```
git status
git diff
```

## 6. Features added December 2026

- **Categories and towns** are fixed lists (`events/catalog.py`). Migration `events 0015` moves old categories onto the list and guesses each event's town from its venue.
- **Free events:** a 0-shilling ticket is confirmed when booked (no M-Pesa), at most 10 per booking.
- **Group tickets:** a ticket type with group size 10 issues 10 QR tickets per purchase.
- **Waitlist, day-before reminders, automatic payouts** run in the worker (`run_worker --loop`), so the worker service must be running.
- **Payouts happen both ways:** organizers can ask any time (WhatsApp code), and the worker makes a request by itself every Friday from 12:00 (Nairobi) and whenever an event's balance reaches `AUTO_PAYOUT_THRESHOLD`. Automatic requests need a verified organizer with a confirmed payout number and still need a Sherehe admin to approve and send them.
- **Refunds:** buyers ask on their booking page before the event; the organizer approves or declines; approved tickets stop working at once and the amount leaves the organizer's balance; a Sherehe admin sends the money back by M-Pesa and marks it refunded with the M-Pesa code.
- **Ticket transfer:** the old QR code and link stop working; the new holder gets a new ticket by WhatsApp/email.
- **Gate staff:** each person gets their own 6-character PIN per event; check-ins record who let each person in. The event PIN still works.

