import hmac
import os
import re
from datetime import date, datetime, timedelta, timezone
from functools import wraps
from typing import Any, Callable, Dict, List, Optional

import pytz
from flask import (
    Blueprint,
    Response,
    current_app,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from app import db
from app.config import AU_TIMEZONES, DEFAULT_TIMEZONE
from app.providers import send_via_ntfy, send_whatsapp_message
from app.scheduler_service import dispatch_customer_reminder, process_due_reminders
from app.scheduling import (
    VALID_FREQUENCIES,
    build_wa_me_url,
    compute_next_run_utc,
    describe_schedule,
    format_amount,
    format_local_dt,
    normalize_phone,
    render_message,
)

bp = Blueprint("main", __name__)


def _db_path() -> Optional[str]:
    return current_app.config.get("DATABASE_PATH")


def _app_password() -> str:
    if "APP_PASSWORD" in current_app.config:
        return str(current_app.config.get("APP_PASSWORD") or "").strip()
    return (os.environ.get("APP_PASSWORD") or "").strip()


def _is_authenticated() -> bool:
    pw = _app_password()
    if not pw:
        return True
    return bool(session.get("authenticated"))


def require_auth(fn: Callable[..., Any]) -> Callable[..., Any]:
    @wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if _is_authenticated():
            return fn(*args, **kwargs)
        if request.path.startswith("/api/"):
            return jsonify({"error": "Authentication required."}), 401
        return redirect(url_for("main.login", next=request.path))

    return wrapper


def _enrich_customer(customer: Dict[str, Any], settings: Dict[str, Any]) -> Dict[str, Any]:
    enriched = dict(customer)
    tz_name = customer.get("timezone") or settings.get("timezone") or DEFAULT_TIMEZONE
    rendered = render_message(customer, settings)
    next_run = customer.get("next_run_at")

    due_soon = False
    if next_run and customer.get("status") == "active":
        try:
            dt = datetime.fromisoformat(next_run)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            due_soon = dt <= (datetime.now(timezone.utc) + timedelta(hours=24))
        except ValueError:
            pass

    enriched["amount_formatted"] = format_amount(
        customer.get("rent_amount", 0), customer.get("currency", "AUD")
    )
    enriched["next_run_local"] = format_local_dt(next_run, tz_name)
    enriched["last_sent_local"] = (
        format_local_dt(customer.get("last_sent_at"), tz_name)
        if customer.get("last_sent_at")
        else "Never"
    )
    enriched["last_paid_local"] = (
        format_local_dt(customer.get("last_paid_at"), tz_name)
        if customer.get("last_paid_at")
        else "—"
    )
    phone_val = customer.get("phone") or ""
    enriched["schedule_label"] = describe_schedule(customer)
    enriched["rendered_message"] = rendered
    enriched["wa_me_url"] = build_wa_me_url(phone_val, rendered) if phone_val else ""
    enriched["pending_manual_send"] = bool(customer.get("pending_manual_send"))
    enriched["is_due_soon"] = due_soon or enriched["pending_manual_send"]
    target = (customer.get("send_target") or "individual").lower()
    enriched["send_target"] = "group" if target == "group" else "individual"
    return enriched


def _validate_and_prepare_customer(
    payload: Dict[str, Any],
    settings: Dict[str, Any],
    existing: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    name = (payload.get("name") if "name" in payload else (existing or {}).get("name", "")).strip()
    if not name:
        raise ValueError("Customer name is required.")

    send_target = (
        payload.get("send_target")
        if "send_target" in payload
        else (existing or {}).get("send_target", "individual")
    ).strip().lower()
    if send_target not in ("individual", "group"):
        send_target = "individual"

    raw_phone = payload.get("phone") if "phone" in payload else (existing or {}).get("phone", "")
    if send_target == "group" and not str(raw_phone or "").strip():
        phone = ""
    else:
        phone = normalize_phone(raw_phone, default_country="AU")

    group_name = (
        payload.get("whatsapp_group_name")
        if "whatsapp_group_name" in payload
        else (existing or {}).get("whatsapp_group_name", "")
    ).strip()
    group_link = (
        payload.get("whatsapp_group_link")
        if "whatsapp_group_link" in payload
        else (existing or {}).get("whatsapp_group_link", "")
    ).strip()
    if send_target == "group" and not group_name and not group_link:
        raise ValueError("WhatsApp Group Name (or Group Link) is required for Group reminders.")

    frequency = (
        payload.get("frequency") if "frequency" in payload else (existing or {}).get("frequency", "weekly")
    ).strip().lower()
    if frequency not in VALID_FREQUENCIES:
        raise ValueError(f"Frequency must be one of: {', '.join(VALID_FREQUENCIES)}.")

    send_time = (
        payload.get("send_time") if "send_time" in payload else (existing or {}).get("send_time", "09:00")
    ).strip()
    day_of_week = int(
        (payload.get("day_of_week") if "day_of_week" in payload else (existing or {}).get("day_of_week", 4)) or 0
    )
    day_of_month = int(
        (payload.get("day_of_month") if "day_of_month" in payload else (existing or {}).get("day_of_month", 1)) or 1
    )
    interval_days = int(
        (payload.get("interval_days") if "interval_days" in payload else (existing or {}).get("interval_days", 7)) or 7
    )
    if interval_days < 1:
        raise ValueError("Custom interval days must be at least 1.")

    anchor_date = (
        payload.get("anchor_date") if "anchor_date" in payload else (existing or {}).get("anchor_date", "")
    ).strip()
    tz_name = (
        payload.get("timezone")
        if "timezone" in payload
        else (existing or {}).get("timezone", settings.get("timezone", DEFAULT_TIMEZONE))
    ).strip()

    rent_amount_raw = (
        payload.get("rent_amount") if "rent_amount" in payload else (existing or {}).get("rent_amount", 0)
    )
    try:
        rent_amount = round(float(rent_amount_raw or 0), 2)
    except (TypeError, ValueError) as exc:
        raise ValueError("Rent amount must be a valid number.") from exc
    if rent_amount < 0:
        raise ValueError("Rent amount cannot be negative.")

    status = (
        payload.get("status") if "status" in payload else (existing or {}).get("status", "active")
    ).strip().lower()
    if status not in ("active", "paused", "completed"):
        status = "active"

    next_run_at = None
    if status == "active":
        next_run_at = compute_next_run_utc(
            frequency=frequency,
            send_time=send_time,
            day_of_week=day_of_week,
            day_of_month=day_of_month,
            interval_days=interval_days,
            anchor_date=anchor_date,
            timezone_name=tz_name,
        )

    return {
        "name": name,
        "phone": phone,
        "driver_licence": (
            payload.get("driver_licence")
            if "driver_licence" in payload
            else (existing or {}).get("driver_licence", "")
        ).strip().upper(),
        "licence_expiry": (
            payload.get("licence_expiry")
            if "licence_expiry" in payload
            else (existing or {}).get("licence_expiry", "")
        ).strip(),
        "car_model": (
            payload.get("car_model") if "car_model" in payload else (existing or {}).get("car_model", "")
        ).strip(),
        "rego": (
            payload.get("rego") if "rego" in payload else (existing or {}).get("rego", "")
        ).strip().upper(),
        "rent_amount": rent_amount,
        "currency": "AUD",
        "send_target": send_target,
        "whatsapp_group_name": group_name,
        "whatsapp_group_link": group_link,
        "frequency": frequency,
        "send_time": send_time,
        "day_of_week": day_of_week,
        "day_of_month": day_of_month,
        "interval_days": interval_days,
        "anchor_date": anchor_date,
        "timezone": tz_name,
        "custom_message": (
            payload.get("custom_message")
            if "custom_message" in payload
            else (existing or {}).get("custom_message", "")
        ).strip(),
        "notes": (
            payload.get("notes") if "notes" in payload else (existing or {}).get("notes", "")
        ).strip(),
        "status": status,
        "next_run_at": next_run_at,
    }


@bp.route("/api/health", methods=["GET"])
def health() -> Any:
    return jsonify({"status": "ok", "service": "rental-whatsapp-reminders"})


@bp.route("/login", methods=["GET", "POST"])
def login() -> Any:
    pw = _app_password()
    if not pw or _is_authenticated():
        return redirect(url_for("main.index"))
    error = ""
    if request.method == "POST":
        submitted = (request.form.get("password") or "").strip()
        if hmac.compare_digest(submitted, pw):
            session.permanent = True
            session["authenticated"] = True
            next_url = (request.args.get("next") or "").strip()
            if not (next_url.startswith("/") and not next_url.startswith("//")):
                next_url = url_for("main.index")
            return redirect(next_url)
        error = "Incorrect PIN / password."
    resp = make_response(render_template("login.html", error=error))
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp.headers["Pragma"] = "no-cache"
    return resp


@bp.route("/logout", methods=["GET"])
def logout() -> Any:
    session.clear()
    return redirect(url_for("main.login"))


@bp.route("/manifest.webmanifest", methods=["GET"])
def pwa_manifest() -> Any:
    return jsonify(
        {
            "name": "AU Car Rent Reminders",
            "short_name": "RentReminders",
            "start_url": "/",
            "display": "standalone",
            "background_color": "#0b1120",
            "theme_color": "#10b981",
            "icons": [
                {
                    "src": "/static/icon.svg",
                    "sizes": "any",
                    "type": "image/svg+xml",
                    "purpose": "any maskable",
                }
            ],
        }
    )


@bp.route("/sw.js", methods=["GET"])
def service_worker() -> Response:
    js = """
self.addEventListener('install', (event) => {
  self.skipWaiting();
});
self.addEventListener('activate', (event) => {
  event.waitUntil(self.clients.claim());
});
"""
    return Response(js, mimetype="application/javascript")


@bp.route("/", methods=["GET"])
@require_auth
def index() -> Any:
    settings = db.get_all_settings(db_path=_db_path(), mask_secrets=True)
    return render_template(
        "index.html",
        timezones=AU_TIMEZONES,
        settings=settings,
        password_protected=bool(_app_password()),
    )


@bp.route("/api/dashboard", methods=["GET"])
@require_auth
def api_dashboard() -> Any:
    db_path = _db_path()
    settings = db.get_all_settings(db_path=db_path, mask_secrets=False)
    customers = [_enrich_customer(c, settings) for c in db.list_customers(db_path=db_path)]
    logs = db.list_message_logs(limit=40, db_path=db_path)

    tz_name = settings.get("timezone") or DEFAULT_TIMEZONE
    for log in logs:
        log["created_local"] = format_local_dt(log.get("created_at"), tz_name)

    active_count = sum(1 for c in customers if c["status"] == "active")
    due_soon_count = sum(1 for c in customers if c["is_due_soon"])
    ready_to_send_count = sum(1 for c in customers if c["pending_manual_send"])
    weekly_total = sum(
        float(c.get("rent_amount") or 0)
        for c in customers
        if c["status"] == "active" and c.get("frequency") == "weekly"
    )
    sent_count = sum(1 for l in logs if l["status"] in ("sent", "simulated", "notified"))
    failed_count = sum(1 for l in logs if l["status"] == "failed")

    masked_settings = db.get_all_settings(db_path=db_path, mask_secrets=True)
    return jsonify(
        {
            "stats": {
                "total_customers": len(customers),
                "active_customers": active_count,
                "due_soon": due_soon_count,
                "ready_to_send": ready_to_send_count,
                "weekly_rent_total": format_amount(weekly_total, "AUD"),
                "recent_sent": sent_count,
                "recent_failed": failed_count,
            },
            "database_backend": "postgres" if db.is_postgres(db_path) else "sqlite",
            "ephemeral_storage": bool(os.environ.get("VERCEL") and not db.is_postgres(db_path)),
            "customers": customers,
            "logs": logs,
            "settings": masked_settings,
            "password_protected": bool(_app_password()),
        }
    )


@bp.route("/api/customers", methods=["GET", "POST"])
@require_auth
def api_customers() -> Any:
    db_path = _db_path()
    settings = db.get_all_settings(db_path=db_path, mask_secrets=False)
    if request.method == "GET":
        customers = [_enrich_customer(c, settings) for c in db.list_customers(db_path=db_path)]
        return jsonify({"customers": customers})

    payload = request.get_json(silent=True) or {}
    try:
        prepared = _validate_and_prepare_customer(payload, settings)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    created = db.create_customer(prepared, db_path=db_path)
    return jsonify({"customer": _enrich_customer(created, settings)}), 201


@bp.route("/api/customers/<int:customer_id>", methods=["PUT", "DELETE"])
@require_auth
def api_customer_detail(customer_id: int) -> Any:
    db_path = _db_path()
    existing = db.get_customer(customer_id, db_path=db_path)
    if not existing:
        return jsonify({"error": "Customer not found."}), 404

    if request.method == "DELETE":
        db.delete_customer(customer_id, db_path=db_path)
        return jsonify({"deleted": True, "id": customer_id})

    settings = db.get_all_settings(db_path=db_path, mask_secrets=False)
    payload = request.get_json(silent=True) or {}
    try:
        prepared = _validate_and_prepare_customer(payload, settings, existing=existing)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    updated = db.update_customer(customer_id, prepared, db_path=db_path)
    assert updated is not None
    return jsonify({"customer": _enrich_customer(updated, settings)})


@bp.route("/api/customers/<int:customer_id>/toggle", methods=["POST"])
@require_auth
def api_customer_toggle(customer_id: int) -> Any:
    db_path = _db_path()
    existing = db.get_customer(customer_id, db_path=db_path)
    if not existing:
        return jsonify({"error": "Customer not found."}), 404

    settings = db.get_all_settings(db_path=db_path, mask_secrets=False)
    new_status = "paused" if existing["status"] == "active" else "active"
    updates: Dict[str, Any] = {"status": new_status}
    if new_status == "active":
        updates["next_run_at"] = compute_next_run_utc(
            frequency=existing["frequency"],
            send_time=existing["send_time"],
            day_of_week=int(existing["day_of_week"]),
            day_of_month=int(existing["day_of_month"]),
            interval_days=int(existing["interval_days"]),
            anchor_date=existing.get("anchor_date") or "",
            timezone_name=existing.get("timezone") or settings.get("timezone", DEFAULT_TIMEZONE),
        )
    updated = db.update_customer(customer_id, updates, db_path=db_path)
    assert updated is not None
    return jsonify({"customer": _enrich_customer(updated, settings)})


@bp.route("/api/customers/<int:customer_id>/mark-paid", methods=["POST"])
@require_auth
def api_customer_mark_paid(customer_id: int) -> Any:
    db_path = _db_path()
    existing = db.get_customer(customer_id, db_path=db_path)
    if not existing:
        return jsonify({"error": "Customer not found."}), 404

    settings = db.get_all_settings(db_path=db_path, mask_secrets=False)
    now_utc = datetime.now(timezone.utc).replace(microsecond=0)
    updates: Dict[str, Any] = {
        "last_paid_at": now_utc.isoformat(),
        "last_status": "paid (next cycle scheduled)",
        "pending_manual_send": 0,
    }

    freq = (existing.get("frequency") or "weekly").lower()
    if freq == "once":
        updates["status"] = "completed"
        updates["next_run_at"] = None
    else:
        ref_dt = now_utc
        if existing.get("next_run_at"):
            try:
                sched_dt = datetime.fromisoformat(existing["next_run_at"])
                if sched_dt.tzinfo is None:
                    sched_dt = sched_dt.replace(tzinfo=timezone.utc)
                # Always advance past the currently scheduled cycle when marked paid early
                if sched_dt > ref_dt:
                    ref_dt = sched_dt
            except ValueError:
                pass
        updates["next_run_at"] = compute_next_run_utc(
            frequency=freq,
            send_time=existing.get("send_time") or "09:00",
            day_of_week=int(existing.get("day_of_week", 4)),
            day_of_month=int(existing.get("day_of_month", 1)),
            interval_days=int(existing.get("interval_days", 7)),
            anchor_date=existing.get("anchor_date") or "",
            timezone_name=existing.get("timezone") or settings.get("timezone", DEFAULT_TIMEZONE),
            after_utc=ref_dt,
        )

    updated = db.update_customer(customer_id, updates, db_path=db_path)
    assert updated is not None
    payload = request.get_json(silent=True) or {}
    raw_amt = payload.get("amount")
    try:
        paid_amount = float(raw_amt if raw_amt not in (None, "") else existing["rent_amount"])
    except (TypeError, ValueError):
        return jsonify({"error": "Payment amount must be a valid number."}), 400
    if paid_amount < 0:
        return jsonify({"error": "Payment amount cannot be negative."}), 400
    tz_name = existing.get("timezone") or settings.get("timezone") or DEFAULT_TIMEZONE
    local_today = datetime.now(pytz.timezone(tz_name)).date().isoformat()
    payment_date = (payload.get("payment_date") or local_today).strip()

    contact_label = existing["phone"] or existing.get("whatsapp_group_name") or "WhatsApp Group"
    db.add_rent_payment(
        {
            "customer_id": customer_id,
            "customer_name": existing["name"],
            "rego": existing.get("rego") or "",
            "car_model": existing.get("car_model") or "",
            "amount": paid_amount,
            "payment_date": payment_date,
            "notes": payload.get("notes") or "Marked paid via dashboard",
        },
        db_path=db_path,
    )
    db.add_message_log(
        customer_id=customer_id,
        customer_name=existing["name"],
        phone=contact_label,
        provider="manual_payment",
        trigger_type="mark_paid",
        message_body=f"Marked {format_amount(paid_amount, existing['currency'])} paid; advanced next reminder.",
        status="paid",
        db_path=db_path,
    )
    return jsonify({"customer": _enrich_customer(updated, settings)})


@bp.route("/api/customers/<int:customer_id>/mark-sent", methods=["POST"])
@require_auth
def api_customer_mark_sent(customer_id: int) -> Any:
    db_path = _db_path()
    existing = db.get_customer(customer_id, db_path=db_path)
    if not existing:
        return jsonify({"error": "Customer not found."}), 404

    settings = db.get_all_settings(db_path=db_path, mask_secrets=False)
    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    updated = db.update_customer(
        customer_id,
        {
            "pending_manual_send": 0,
            "last_sent_at": now_iso,
            "last_status": "sent manually via WhatsApp",
        },
        db_path=db_path,
    )
    assert updated is not None
    contact_label = existing["phone"] or existing.get("whatsapp_group_name") or "WhatsApp Group"
    db.add_message_log(
        customer_id=customer_id,
        customer_name=existing["name"],
        phone=contact_label,
        provider="whatsapp_app",
        trigger_type="manual_1tap",
        message_body=render_message(existing, settings),
        status="sent",
        db_path=db_path,
    )
    return jsonify({"customer": _enrich_customer(updated, settings)})


@bp.route("/api/customers/<int:customer_id>/send-now", methods=["POST"])
@require_auth
def api_customer_send_now(customer_id: int) -> Any:
    db_path = _db_path()
    existing = db.get_customer(customer_id, db_path=db_path)
    if not existing:
        return jsonify({"error": "Customer not found."}), 404

    payload = request.get_json(silent=True) or {}
    force_provider = payload.get("provider")
    advance = bool(payload.get("advance_schedule", False))

    result = dispatch_customer_reminder(
        customer=existing,
        trigger_type="manual_test",
        advance_schedule=advance,
        force_provider=force_provider,
        db_path=db_path,
    )
    settings = db.get_all_settings(db_path=db_path, mask_secrets=False)
    if result.get("customer"):
        result["customer"] = _enrich_customer(result["customer"], settings)
    status_code = 200 if result["success"] else 502
    return jsonify(result), status_code


@bp.route("/api/preview-message", methods=["POST"])
@require_auth
def api_preview_message() -> Any:
    db_path = _db_path()
    settings = db.get_all_settings(db_path=db_path, mask_secrets=False)
    payload = request.get_json(silent=True) or {}
    tz_name = payload.get("timezone") or settings.get("timezone") or DEFAULT_TIMEZONE

    next_run = None
    try:
        next_run = compute_next_run_utc(
            frequency=payload.get("frequency") or "weekly",
            send_time=payload.get("send_time") or "09:00",
            day_of_week=int(payload.get("day_of_week") if payload.get("day_of_week") not in (None, "") else 4),
            day_of_month=int(payload.get("day_of_month") or 1),
            interval_days=int(payload.get("interval_days") or 7),
            anchor_date=payload.get("anchor_date") or "",
            timezone_name=tz_name,
        )
    except Exception:
        next_run = None

    sample_customer = {
        "name": payload.get("name") or "Liam Taylor",
        "car_model": payload.get("car_model") or "Toyota Camry",
        "rego": (payload.get("rego") or "ABC123").upper(),
        "rent_amount": payload.get("rent_amount") or 280,
        "currency": "AUD",
        "timezone": tz_name,
        "next_run_at": next_run,
        "custom_message": payload.get("custom_message") or "",
    }
    if payload.get("default_template"):
        settings["default_template"] = payload["default_template"]
    if payload.get("business_name"):
        settings["business_name"] = payload["business_name"]
    if "pay_details" in payload:
        settings["pay_details"] = payload["pay_details"]

    rendered = render_message(sample_customer, settings)
    return jsonify(
        {
            "rendered_message": rendered,
            "next_run_local": format_local_dt(next_run, tz_name),
        }
    )


@bp.route("/api/scheduler/run-now", methods=["POST"])
@require_auth
def api_scheduler_run_now() -> Any:
    results = process_due_reminders(db_path=_db_path())
    return jsonify({"processed": len(results), "results": results})


@bp.route("/api/cron/tick", methods=["GET", "POST"])
def api_cron_tick() -> Any:
    cron_secret = (os.environ.get("CRON_SECRET") or "").strip()
    if cron_secret:
        auth_header = (request.headers.get("Authorization") or "").strip()
        bearer = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
        provided = (
            request.args.get("token")
            or request.headers.get("X-Cron-Secret")
            or bearer
            or ""
        ).strip()
        if not hmac.compare_digest(provided, cron_secret):
            return jsonify({"error": "Invalid cron token."}), 401
    elif not _is_authenticated():
        return jsonify({"error": "Authentication required."}), 401

    results = process_due_reminders(db_path=_db_path())
    return jsonify(
        {
            "ok": True,
            "processed": len(results),
            "sent_or_notified": sum(1 for r in results if r.get("success")),
            "failed": sum(1 for r in results if not r.get("success")),
        }
    )


@bp.route("/api/settings/test-ntfy", methods=["POST"])
@require_auth
def api_settings_test_ntfy() -> Any:
    db_path = _db_path()
    payload = request.get_json(silent=True) or {}
    settings = db.get_all_settings(db_path=db_path, mask_secrets=False)
    for k in ("ntfy_server", "ntfy_topic", "ntfy_app_url"):
        if k in payload and payload[k] is not None:
            settings[k] = str(payload[k]).strip()
    if payload.get("ntfy_token") and not str(payload["ntfy_token"]).startswith("••••"):
        settings["ntfy_token"] = str(payload["ntfy_token"]).strip()

    biz = settings.get("business_name") or "AU Car Rentals"
    res = send_via_ntfy(
        phone="+61400000000",
        message=f"Push alerts are connected for {biz}! You will receive alerts here when rent is due.",
        settings=settings,
        customer=None,
    )
    if not res.success:
        return jsonify({"success": False, "error": res.error}), 502
    return jsonify({"success": True, "external_id": res.external_id})


def _period_start_date(period: str, tz_name: str) -> Optional[str]:
    today = datetime.now(pytz.timezone(tz_name or DEFAULT_TIMEZONE)).date()
    p = (period or "all").lower()
    if p == "month":
        return today.replace(day=1).isoformat()
    if p == "30d":
        return (today - timedelta(days=30)).isoformat()
    if p == "year":
        return date(today.year, 1, 1).isoformat()
    return None


@bp.route("/api/finance", methods=["GET"])
@require_auth
def api_finance() -> Any:
    db_path = _db_path()
    settings = db.get_all_settings(db_path=db_path, mask_secrets=False)
    tz_name = settings.get("timezone") or DEFAULT_TIMEZONE
    period = request.args.get("period", "all")
    start_date = _period_start_date(period, tz_name)

    customers = db.list_customers(db_path=db_path)
    all_expenses = db.list_car_expenses(limit=500, db_path=db_path)
    all_payments = db.list_rent_payments(limit=500, db_path=db_path)

    expenses = [e for e in all_expenses if not start_date or (e.get("expense_date") or "") >= start_date]
    payments = [p for p in all_payments if not start_date or (p.get("payment_date") or "") >= start_date]

    cars: Dict[str, Dict[str, Any]] = {}

    def ensure_car(rego: str, car_model: str) -> Dict[str, Any]:
        norm_rego = (rego or "").strip().upper()
        norm_model = (car_model or "").strip()
        rego_key = re.sub(r"\s+", "", norm_rego)
        key = rego_key or norm_model.upper() or "UNASSIGNED"
        if key not in cars:
            cars[key] = {
                "key": key,
                "rego": norm_rego,
                "car_model": norm_model or (norm_rego if norm_rego else "Unassigned Vehicle"),
                "active_drivers": [],
                "revenue": 0.0,
                "expenses": 0.0,
                "payment_count": 0,
                "expense_count": 0,
            }
        else:
            if norm_rego and not cars[key]["rego"]:
                cars[key]["rego"] = norm_rego
            if norm_model and cars[key]["car_model"] in ("Unassigned Vehicle", norm_rego):
                cars[key]["car_model"] = norm_model
        return cars[key]

    for c in customers:
        if c.get("rego") or c.get("car_model"):
            bucket = ensure_car(c.get("rego", ""), c.get("car_model", ""))
            if c.get("status") == "active" and c.get("name"):
                bucket["active_drivers"].append(c["name"])

    for p in payments:
        bucket = ensure_car(p.get("rego", ""), p.get("car_model", ""))
        bucket["revenue"] += float(p.get("amount") or 0)
        bucket["payment_count"] += 1

    for e in expenses:
        bucket = ensure_car(e.get("rego", ""), e.get("car_model", ""))
        bucket["expenses"] += float(e.get("amount") or 0)
        bucket["expense_count"] += 1

    car_rows: List[Dict[str, Any]] = []
    for bucket in cars.values():
        rev = round(bucket["revenue"], 2)
        exp = round(bucket["expenses"], 2)
        net = round(rev - exp, 2)
        bucket["revenue"] = rev
        bucket["expenses"] = exp
        bucket["net_profit"] = net
        bucket["revenue_formatted"] = format_amount(rev, "AUD")
        bucket["expenses_formatted"] = format_amount(exp, "AUD")
        bucket["net_profit_formatted"] = (
            f"-{format_amount(abs(net), 'AUD')}" if net < 0 else format_amount(net, "AUD")
        )
        car_rows.append(bucket)

    car_rows.sort(key=lambda r: (-(r["revenue"] + r["expenses"]), r["rego"] or r["car_model"]))

    total_rev = round(sum(r["revenue"] for r in car_rows), 2)
    total_exp = round(sum(r["expenses"] for r in car_rows), 2)
    total_net = round(total_rev - total_exp, 2)

    for e in expenses:
        e["amount_formatted"] = format_amount(e.get("amount", 0), "AUD")
    for p in payments:
        p["amount_formatted"] = format_amount(p.get("amount", 0), "AUD")

    return jsonify(
        {
            "period": period,
            "summary": {
                "total_revenue": total_rev,
                "total_expenses": total_exp,
                "net_profit": total_net,
                "total_revenue_formatted": format_amount(total_rev, "AUD"),
                "total_expenses_formatted": format_amount(total_exp, "AUD"),
                "net_profit_formatted": (
                    f"-{format_amount(abs(total_net), 'AUD')}"
                    if total_net < 0
                    else format_amount(total_net, "AUD")
                ),
            },
            "cars": car_rows,
            "expenses": expenses[:60],
            "payments": payments[:60],
        }
    )


@bp.route("/api/expenses", methods=["POST"])
@require_auth
def api_add_expense() -> Any:
    db_path = _db_path()
    settings = db.get_all_settings(db_path=db_path, mask_secrets=False)
    tz_name = settings.get("timezone") or DEFAULT_TIMEZONE
    payload = request.get_json(silent=True) or {}

    try:
        amount = round(float(payload.get("amount") or 0), 2)
    except (TypeError, ValueError) as exc:
        return jsonify({"error": "Expense amount must be a valid number."}), 400
    if amount <= 0:
        return jsonify({"error": "Expense amount must be greater than 0."}), 400

    rego = (payload.get("rego") or "").strip().upper()
    car_model = (payload.get("car_model") or "").strip()
    if not rego and not car_model:
        return jsonify({"error": "Please enter a car rego or model."}), 400

    local_today = datetime.now(pytz.timezone(tz_name)).date().isoformat()
    expense = db.add_car_expense(
        {
            "rego": rego,
            "car_model": car_model,
            "category": (payload.get("category") or "Servicing").strip(),
            "amount": amount,
            "expense_date": (payload.get("expense_date") or local_today).strip(),
            "description": (payload.get("description") or "").strip(),
        },
        db_path=db_path,
    )
    return jsonify({"expense": expense}), 201


@bp.route("/api/expenses/<int:expense_id>", methods=["DELETE"])
@require_auth
def api_delete_expense(expense_id: int) -> Any:
    deleted = db.delete_car_expense(expense_id, db_path=_db_path())
    if not deleted:
        return jsonify({"error": "Expense not found."}), 404
    return jsonify({"deleted": True, "id": expense_id})


@bp.route("/api/payments", methods=["POST"])
@require_auth
def api_add_payment() -> Any:
    db_path = _db_path()
    settings = db.get_all_settings(db_path=db_path, mask_secrets=False)
    tz_name = settings.get("timezone") or DEFAULT_TIMEZONE
    payload = request.get_json(silent=True) or {}

    try:
        amount = round(float(payload.get("amount") or 0), 2)
    except (TypeError, ValueError) as exc:
        return jsonify({"error": "Payment amount must be a valid number."}), 400
    if amount <= 0:
        return jsonify({"error": "Payment amount must be greater than 0."}), 400

    customer_id = payload.get("customer_id")
    customer_name = (payload.get("customer_name") or "").strip()
    rego = (payload.get("rego") or "").strip().upper()
    car_model = (payload.get("car_model") or "").strip()
    if customer_id:
        cust = db.get_customer(int(customer_id), db_path=db_path)
        if cust:
            customer_name = customer_name or cust["name"]
            rego = rego or cust.get("rego", "")
            car_model = car_model or cust.get("car_model", "")

    local_today = datetime.now(pytz.timezone(tz_name)).date().isoformat()
    payment = db.add_rent_payment(
        {
            "customer_id": int(customer_id) if customer_id else None,
            "customer_name": customer_name or "Manual Rent Entry",
            "rego": rego,
            "car_model": car_model,
            "amount": amount,
            "payment_date": (payload.get("payment_date") or local_today).strip(),
            "notes": (payload.get("notes") or "").strip(),
        },
        db_path=db_path,
    )
    return jsonify({"payment": payment}), 201


@bp.route("/api/payments/<int:payment_id>", methods=["DELETE"])
@require_auth
def api_delete_payment(payment_id: int) -> Any:
    deleted = db.delete_rent_payment(payment_id, db_path=_db_path())
    if not deleted:
        return jsonify({"error": "Payment not found."}), 404
    return jsonify({"deleted": True, "id": payment_id})


@bp.route("/api/logs", methods=["GET"])
@require_auth
def api_logs() -> Any:
    db_path = _db_path()
    settings = db.get_all_settings(db_path=db_path, mask_secrets=False)
    tz_name = settings.get("timezone") or DEFAULT_TIMEZONE
    try:
        limit = min(200, max(1, int(request.args.get("limit", 50))))
    except (TypeError, ValueError):
        limit = 50
    status_filter = request.args.get("status") or None
    logs = db.list_message_logs(limit=limit, status_filter=status_filter, db_path=db_path)
    for log in logs:
        log["created_local"] = format_local_dt(log.get("created_at"), tz_name)
    return jsonify({"logs": logs})


@bp.route("/api/settings", methods=["GET", "PUT"])
@require_auth
def api_settings() -> Any:
    db_path = _db_path()
    if request.method == "GET":
        return jsonify({"settings": db.get_all_settings(db_path=db_path, mask_secrets=True)})
    payload = request.get_json(silent=True) or {}
    updated = db.update_settings(payload, db_path=db_path)
    return jsonify({"settings": updated})


@bp.route("/api/settings/test-send", methods=["POST"])
@require_auth
def api_settings_test_send() -> Any:
    db_path = _db_path()
    payload = request.get_json(silent=True) or {}
    raw_phone = payload.get("phone", "")
    try:
        phone = normalize_phone(raw_phone, default_country="AU")
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    settings = db.get_all_settings(db_path=db_path, mask_secrets=False)
    biz = settings.get("business_name") or "AU Car Rentals"
    msg = (
        f"Test message from {biz} Rent Reminders.\n"
        f"Your WhatsApp provider ({settings.get('provider', 'dry_run')}) is working!"
    )
    result = send_whatsapp_message(phone=phone, message=msg, settings=settings)
    db.add_message_log(
        customer_id=None,
        customer_name="Settings Test",
        phone=phone,
        provider=result.provider,
        trigger_type="settings_test",
        message_body=msg,
        status="simulated" if (result.success and result.simulated) else ("sent" if result.success else "failed"),
        external_id=result.external_id,
        error_message=result.error,
        db_path=db_path,
    )
    if not result.success:
        return jsonify({"success": False, "error": result.error}), 502
    return jsonify({"success": True, "provider": result.provider, "external_id": result.external_id})
