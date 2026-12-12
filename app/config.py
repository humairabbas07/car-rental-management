import os
from pathlib import Path
from typing import List, Tuple

BASE_DIR = Path(__file__).resolve().parent.parent
_DEFAULT_DATA_DIR = "/tmp/rental_data" if os.environ.get("VERCEL") else str(BASE_DIR / "data")
DATA_DIR = Path(os.environ.get("DATA_DIR", _DEFAULT_DATA_DIR))
DEFAULT_DB_PATH = str(DATA_DIR / "rental_reminders.db")

DEFAULT_TIMEZONE = os.environ.get("DEFAULT_TIMEZONE", "Australia/Sydney")

AU_TIMEZONES: List[Tuple[str, str]] = [
    ("Australia/Sydney", "Sydney / Canberra (AEST/AEDT)"),
    ("Australia/Melbourne", "Melbourne (AEST/AEDT)"),
    ("Australia/Brisbane", "Brisbane (AEST)"),
    ("Australia/Perth", "Perth (AWST)"),
    ("Australia/Adelaide", "Adelaide (ACST/ACDT)"),
    ("Australia/Hobart", "Hobart (AEST/AEDT)"),
    ("Australia/Darwin", "Darwin (ACST)"),
    ("UTC", "UTC"),
]

DEFAULT_MESSAGE_TEMPLATE = (
    "Hi {first_name}, friendly reminder from {business_name} that your car rental "
    "payment of {amount} for {car} is due ({due_date}).\n\n"
    "{pay_details}\n\n"
    "Thanks! Please reply once sent."
)

DEFAULT_SETTINGS = {
    "business_name": os.environ.get("BUSINESS_NAME", "AU Car Rentals"),
    "pay_details": os.environ.get(
        "PAY_DETAILS",
        "PayID: rentals@example.com.au (Please include your name or rego as reference)",
    ),
    "timezone": DEFAULT_TIMEZONE,
    "default_template": DEFAULT_MESSAGE_TEMPLATE,
    "provider": os.environ.get("WHATSAPP_PROVIDER", "dry_run"),
    "ntfy_server": os.environ.get("NTFY_SERVER", "https://ntfy.sh"),
    "ntfy_topic": os.environ.get("NTFY_TOPIC", ""),
    "ntfy_token": os.environ.get("NTFY_TOKEN", ""),
    "ntfy_app_url": os.environ.get("NTFY_APP_URL", ""),
    "group_webhook_url": os.environ.get("GROUP_WEBHOOK_URL", ""),
    "meta_phone_number_id": os.environ.get("WHATSAPP_PHONE_NUMBER_ID", ""),
    "meta_access_token": os.environ.get("WHATSAPP_ACCESS_TOKEN", ""),
    "meta_api_version": os.environ.get("WHATSAPP_API_VERSION", "v21.0"),
    "meta_use_template": os.environ.get("WHATSAPP_USE_TEMPLATE", "false"),
    "meta_template_name": os.environ.get("WHATSAPP_TEMPLATE_NAME", "rent_reminder"),
    "meta_template_lang": os.environ.get("WHATSAPP_TEMPLATE_LANG", "en_AU"),
    "twilio_account_sid": os.environ.get("TWILIO_ACCOUNT_SID", ""),
    "twilio_auth_token": os.environ.get("TWILIO_AUTH_TOKEN", ""),
    "twilio_whatsapp_from": os.environ.get("TWILIO_WHATSAPP_FROM", "whatsapp:+14155238886"),
}

SECRET_SETTING_KEYS = {"meta_access_token", "twilio_auth_token", "ntfy_token"}
