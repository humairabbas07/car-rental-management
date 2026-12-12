# AU Car Rental — Automated WhatsApp Rent Reminders

A mobile-friendly web dashboard + background scheduler built for an Australian car rental business to automate recurring rent reminders via WhatsApp.

## What It Does

- **Flexible Rent Schedules**: Weekly (pick any day of week + time), Fortnightly, Monthly (day 1–31), Every N Days (e.g. every 3 or 10 days), or One-Time.
- **Australian Defaults**: Normalizes `0412 345 678` automatically to `+61412345678`, formats rent in **AUD ($)**, and supports all Australian timezones (`Australia/Sydney`, `Melbourne`, `Brisbane`, `Perth`, `Adelaide`, etc.).
- **3 Ways to Send**:
  1. **1-Tap Mobile WhatsApp (`Open in WhatsApp`)** — Works immediately with **no API keys**. On your friend's phone, tapping the green button opens WhatsApp with the personalized rent reminder pre-filled.
  2. **Meta WhatsApp Cloud API** — Official 24/7 automatic sending (supports both text and approved Meta templates like `rent_reminder`).
  3. **Twilio WhatsApp API** — Alternative official automatic sending.
- **One-Tap "Mark Paid"**: When a customer transfers rent, tapping **Mark Paid** logs the payment and advances the next reminder to the next cycle.
- **Mobile-Ready PWA**: Add the site to iPhone/Android Home Screen so it feels like a native mobile app.

---

## Quick Start (Windows)

1. Double-click `run.bat` (or run in PowerShell):
   ```powershell
   .\.venv\Scripts\python.exe run.py
   ```
2. Open [http://localhost:5050](http://localhost:5050).

### Using It From a Mobile Phone for \$0/Month

- **Same Wi-Fi (local testing)**: Find your PC's local IP (`ipconfig`), then open `http://<YOUR-PC-IP>:5050` on the phone's browser.
- **24/7 Free Cloud Setup (Recommended for your friend — \$0/month)**:
  1. **Free Database**: Create a free PostgreSQL database on [Neon](https://neon.tech/) or [Supabase](https://supabase.com/) and copy the `DATABASE_URL`.
  2. **Free Web Hosting**: Deploy this repo as a Web Service on [Render](https://render.com/) (uses `Dockerfile` or `Procfile`) with environment variables:
     - `DATABASE_URL` = your Neon/Supabase Postgres URL
     - `APP_PASSWORD` = a PIN/password so only your friend can unlock the app
     - `CRON_SECRET` = a random secret string
     - `FLASK_SECRET_KEY` = a random secret string
  3. **Free Phone Push Alerts (`ntfy`)**:
     - Install the free **ntfy** app on your friend's iPhone or Android.
     - Open the dashboard **Settings** tab, select **Free Mobile Push Alert (ntfy.sh) + 1-Tap WhatsApp**, click **Generate** for a secret topic, subscribe to that topic in the ntfy app, and click **Save Settings** → **Send Test Push to Phone**.
  4. **Free Wake-Up Schedule**: Create a free cron job on [cron-job.org](https://cron-job.org/) every 15 minutes calling:
     `https://<your-app>.onrender.com/api/cron/tick?token=<YOUR_CRON_SECRET>`
     (This wakes the free server on schedule so push notifications fire reliably even when the free Render container sleeps.)
  5. **Install on Phone**: Open the dashboard URL in Safari/Chrome and tap **Share → Add to Home Screen** (iOS) or **Install App** (Android).

---

## Setting Up 24/7 Automatic WhatsApp Sending

Out of the box, the app starts in **Dry-Run Mode** (it safely simulates scheduled sends and logs them without charging or texting real customers).

### Option A: Meta WhatsApp Cloud API (Recommended for AU Business)
1. Create an app in [Meta for Developers](https://developers.facebook.com/) and add the **WhatsApp** product.
2. Add your business phone number and generate a permanent System User Access Token.
3. For weekly reminders sent *outside* a 24-hour customer reply window, create an approved Utility template (e.g. `rent_reminder` in `en_AU`) with 4 body variables: `{{1}}` (first name), `{{2}}` (amount), `{{3}}` (car), `{{4}}` (due date).
4. In the dashboard **Settings** tab, switch Provider to **Meta WhatsApp Cloud API**, enter your Phone Number ID & Access Token, enable Template mode, and click **Save Settings**.

### Option B: Twilio WhatsApp
1. Sign up at [Twilio](https://www.twilio.com/) and activate WhatsApp (or the Twilio WhatsApp Sandbox for testing).
2. In **Settings**, choose **Twilio WhatsApp API** and enter your Account SID, Auth Token, and `whatsapp:+...` From number.

---

## Running Tests

```powershell
.\.venv\Scripts\pytest.exe -v
```
