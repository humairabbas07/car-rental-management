import calendar
import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, Optional
from urllib.parse import quote

import pytz

from app.config import DEFAULT_MESSAGE_TEMPLATE, DEFAULT_TIMEZONE

VALID_FREQUENCIES = ("weekly", "fortnightly", "monthly", "every_n_days", "once")
WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def normalize_phone(raw_phone: str, default_country: str = "AU") -> str:
    """Normalize Australian and international phone numbers to E.164 format (+614...)."""
    if not raw_phone or not str(raw_phone).strip():
        raise ValueError("Phone number is required.")

    cleaned = re.sub(r"[\s\-\(\)\.]+", "", str(raw_phone).strip())
    if cleaned.startswith("00"):
        cleaned = "+" + cleaned[2:]

    if cleaned.startswith("+"):
        digits = re.sub(r"\D", "", cleaned[1:])
        if not (8 <= len(digits) <= 15):
            raise ValueError("Phone number must contain between 8 and 15 digits.")
        return "+" + digits

    digits = re.sub(r"\D", "", cleaned)
    if default_country.upper() == "AU":
        # Australian mobile/landline starting with 0 (e.g., 0412 345 678 -> +61412345678)
        if digits.startswith("0") and len(digits) == 10:
            return "+61" + digits[1:]
        # Australian mobile entered without leading 0 (e.g., 412345678 -> +61412345678)
        if digits.startswith("4") and len(digits) == 9:
            return "+61" + digits
        # Australian number entered with country code without '+' (e.g., 61412345678)
        if digits.startswith("61") and len(digits) == 11:
            return "+" + digits

    if 8 <= len(digits) <= 15:
        return "+" + digits

    raise ValueError("Invalid phone number. Try e.g. 0412 345 678 or +61412345678.")


def parse_send_time(send_time: str) -> time:
    match = re.match(r"^(\d{1,2}):(\d{2})$", (send_time or "09:00").strip())
    if not match:
        raise ValueError("Send time must be in HH:MM format (e.g. 09:00).")
    hour, minute = int(match.group(1)), int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError("Send time hour must be 0-23 and minute 0-59.")
    return time(hour=hour, minute=minute)


def _localize(tz: pytz.BaseTzInfo, dt_naive: datetime) -> datetime:
    try:
        return tz.localize(dt_naive, is_dst=None)
    except pytz.AmbiguousTimeError:
        return tz.localize(dt_naive, is_dst=False)
    except pytz.NonExistentTimeError:
        return tz.localize(dt_naive + timedelta(hours=1), is_dst=True)


def _safe_month_day(year: int, month: int, day_of_month: int) -> date:
    max_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(max(1, day_of_month), max_day))


def compute_next_run_utc(
    frequency: str,
    send_time: str = "09:00",
    day_of_week: int = 4,
    day_of_month: int = 1,
    interval_days: int = 7,
    anchor_date: str = "",
    timezone_name: str = DEFAULT_TIMEZONE,
    after_utc: Optional[datetime] = None,
) -> Optional[str]:
    """Compute the next scheduled UTC ISO timestamp strictly after `after_utc`."""
    freq = (frequency or "weekly").strip().lower()
    if freq not in VALID_FREQUENCIES:
        raise ValueError(f"Unsupported frequency: {frequency}")

    tz_name = timezone_name or DEFAULT_TIMEZONE
    try:
        tz = pytz.timezone(tz_name)
    except pytz.UnknownTimeZoneError as exc:
        raise ValueError(f"Unknown timezone: {tz_name}") from exc

    t = parse_send_time(send_time)
    ref_utc = after_utc or datetime.now(timezone.utc)
    if ref_utc.tzinfo is None:
        ref_utc = ref_utc.replace(tzinfo=timezone.utc)
    ref_local = ref_utc.astimezone(tz)

    if freq == "once":
        if anchor_date:
            target_date = date.fromisoformat(anchor_date)
        else:
            target_date = ref_local.date()
        candidate = _localize(tz, datetime.combine(target_date, t))
        if candidate.astimezone(timezone.utc) <= ref_utc:
            # If user sets 'once' with today's date and no explicit anchor_date and time already passed, move to tomorrow
            if not anchor_date:
                candidate = _localize(tz, datetime.combine(target_date + timedelta(days=1), t))
            else:
                return None
        return candidate.astimezone(timezone.utc).replace(microsecond=0).isoformat()

    if freq == "weekly":
        dow = int(day_of_week) % 7
        days_ahead = (dow - ref_local.weekday()) % 7
        target_date = ref_local.date() + timedelta(days=days_ahead)
        candidate = _localize(tz, datetime.combine(target_date, t))
        if candidate.astimezone(timezone.utc) <= ref_utc:
            target_date += timedelta(days=7)
            candidate = _localize(tz, datetime.combine(target_date, t))
        return candidate.astimezone(timezone.utc).replace(microsecond=0).isoformat()

    if freq in ("fortnightly", "every_n_days"):
        step = 14 if freq == "fortnightly" else max(1, int(interval_days or 7))
        if anchor_date:
            base_date = date.fromisoformat(anchor_date)
        else:
            base_date = ref_local.date()
        candidate = _localize(tz, datetime.combine(base_date, t))
        if candidate.astimezone(timezone.utc) <= ref_utc:
            # Jump efficiently past ref_local
            delta_days = (ref_local.date() - base_date).days
            jumps = max(0, delta_days // step)
            target_date = base_date + timedelta(days=jumps * step)
            candidate = _localize(tz, datetime.combine(target_date, t))
            while candidate.astimezone(timezone.utc) <= ref_utc:
                target_date += timedelta(days=step)
                candidate = _localize(tz, datetime.combine(target_date, t))
        return candidate.astimezone(timezone.utc).replace(microsecond=0).isoformat()

    if freq == "monthly":
        dom = max(1, min(31, int(day_of_month or 1)))
        year, month = ref_local.year, ref_local.month
        target_date = _safe_month_day(year, month, dom)
        candidate = _localize(tz, datetime.combine(target_date, t))
        if candidate.astimezone(timezone.utc) <= ref_utc:
            if month == 12:
                year += 1
                month = 1
            else:
                month += 1
            target_date = _safe_month_day(year, month, dom)
            candidate = _localize(tz, datetime.combine(target_date, t))
        return candidate.astimezone(timezone.utc).replace(microsecond=0).isoformat()

    return None


def format_amount(amount: Any, currency: str = "AUD") -> str:
    try:
        val = float(amount)
    except (TypeError, ValueError):
        val = 0.0
    if val.is_integer():
        num_str = f"{int(val):,}"
    else:
        num_str = f"{val:,.2f}"
    prefix = "$" if (currency or "AUD").upper() == "AUD" else f"{currency} "
    return f"{prefix}{num_str}"


def format_local_dt(iso_utc: Optional[str], timezone_name: str = DEFAULT_TIMEZONE) -> str:
    if not iso_utc:
        return "Not scheduled"
    try:
        dt = datetime.fromisoformat(iso_utc)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        tz = pytz.timezone(timezone_name or DEFAULT_TIMEZONE)
        local_dt = dt.astimezone(tz)
        return local_dt.strftime("%a %d %b, %I:%M %p")
    except Exception:
        return str(iso_utc)


def describe_schedule(customer: Dict[str, Any]) -> str:
    freq = (customer.get("frequency") or "weekly").lower()
    send_time = customer.get("send_time") or "09:00"
    if freq == "weekly":
        dow = int(customer.get("day_of_week", 4)) % 7
        return f"Every {WEEKDAY_NAMES[dow]} at {send_time}"
    if freq == "fortnightly":
        return f"Fortnightly at {send_time}"
    if freq == "monthly":
        dom = int(customer.get("day_of_month", 1))
        return f"Monthly on day {dom} at {send_time}"
    if freq == "every_n_days":
        n = int(customer.get("interval_days", 7))
        return f"Every {n} day{'s' if n != 1 else ''} at {send_time}"
    if freq == "once":
        anchor = customer.get("anchor_date") or "scheduled date"
        return f"Once on {anchor} at {send_time}"
    return f"{freq} at {send_time}"


def render_message(customer: Dict[str, Any], settings: Dict[str, Any]) -> str:
    template = (customer.get("custom_message") or "").strip() or (
        settings.get("default_template") or DEFAULT_MESSAGE_TEMPLATE
    )
    full_name = (customer.get("name") or "Customer").strip()
    first_name = full_name.split()[0] if full_name else "there"

    car_model = (customer.get("car_model") or "").strip()
    rego = (customer.get("rego") or "").strip()
    if car_model and rego:
        car_label = f"{car_model} ({rego})"
    else:
        car_label = car_model or rego or "your rental vehicle"

    tz_name = customer.get("timezone") or settings.get("timezone") or DEFAULT_TIMEZONE
    due_str = format_local_dt(customer.get("next_run_at"), tz_name)
    if due_str == "Not scheduled":
        due_str = "today"

    replacements = {
        "name": full_name,
        "first_name": first_name,
        "car": car_label,
        "rego": rego or "N/A",
        "amount": format_amount(customer.get("rent_amount", 0), customer.get("currency", "AUD")),
        "due_date": due_str,
        "business_name": (settings.get("business_name") or "AU Car Rentals").strip(),
        "pay_details": (settings.get("pay_details") or "").strip(),
    }

    rendered = template
    for key, val in replacements.items():
        rendered = rendered.replace("{" + key + "}", val)
    # Clean up excessive blank lines if pay_details is empty
    rendered = re.sub(r"\n{3,}", "\n\n", rendered).strip()
    return rendered


def build_wa_me_url(phone_e164: str, message: str) -> str:
    digits = re.sub(r"\D", "", phone_e164 or "")
    return f"https://wa.me/{digits}?text={quote(message)}"
