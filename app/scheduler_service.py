import logging
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from apscheduler.schedulers.background import BackgroundScheduler

from app import db
from app.providers import SendResult, send_whatsapp_message
from app.scheduling import compute_next_run_utc, render_message

logger = logging.getLogger(__name__)

_process_lock = threading.Lock()
_scheduler: Optional[BackgroundScheduler] = None


def _compute_following_run(customer: Dict[str, Any], from_utc: datetime) -> Optional[str]:
    freq = (customer.get("frequency") or "weekly").lower()
    if freq == "once":
        return None
    return compute_next_run_utc(
        frequency=freq,
        send_time=customer.get("send_time") or "09:00",
        day_of_week=int(customer.get("day_of_week", 4)),
        day_of_month=int(customer.get("day_of_month", 1)),
        interval_days=int(customer.get("interval_days", 7)),
        anchor_date=customer.get("anchor_date") or "",
        timezone_name=customer.get("timezone") or "Australia/Sydney",
        after_utc=from_utc,
    )


def dispatch_customer_reminder(
    customer: Dict[str, Any],
    trigger_type: str = "scheduled",
    advance_schedule: bool = True,
    force_provider: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Render, send, log, and optionally advance the next scheduled run for a customer."""
    settings = db.get_all_settings(db_path=db_path, mask_secrets=False)
    message_body = render_message(customer, settings)
    result: SendResult = send_whatsapp_message(
        phone=customer["phone"],
        message=message_body,
        settings=settings,
        customer=customer,
        force_provider=force_provider,
    )

    if result.success:
        if result.simulated:
            log_status = "simulated"
        elif result.provider == "ntfy":
            log_status = "notified"
        else:
            log_status = "sent"
    else:
        log_status = "failed"

    log_entry = db.add_message_log(
        customer_id=customer["id"],
        customer_name=customer["name"],
        phone=customer["phone"],
        provider=result.provider,
        trigger_type=trigger_type,
        message_body=message_body,
        status=log_status,
        external_id=result.external_id,
        error_message=result.error,
        db_path=db_path,
    )

    now_utc = datetime.now(timezone.utc).replace(microsecond=0)
    updates: Dict[str, Any] = {
        "last_sent_at": now_utc.isoformat(),
        "last_status": log_status if result.success else f"failed: {result.error[:120]}",
    }

    if result.success and trigger_type == "scheduled" and result.provider in ("ntfy", "dry_run"):
        updates["pending_manual_send"] = 1
    elif result.success and result.provider in ("meta_cloud", "twilio"):
        updates["pending_manual_send"] = 0

    if advance_schedule:
        freq = (customer.get("frequency") or "weekly").lower()
        if freq == "once":
            updates["next_run_at"] = None
            updates["status"] = "completed"
        else:
            # Advance from max(now_utc, scheduled_dt) so schedule stays anchored cleanly
            ref_dt = now_utc
            if customer.get("next_run_at"):
                try:
                    sched_dt = datetime.fromisoformat(customer["next_run_at"])
                    if sched_dt.tzinfo is None:
                        sched_dt = sched_dt.replace(tzinfo=timezone.utc)
                    if sched_dt > ref_dt:
                        ref_dt = sched_dt
                except ValueError:
                    pass
            updates["next_run_at"] = _compute_following_run(customer, ref_dt)

    updated_customer = db.update_customer(customer["id"], updates, db_path=db_path)
    return {
        "success": result.success,
        "status": log_status,
        "provider": result.provider,
        "error": result.error,
        "log": log_entry,
        "customer": updated_customer,
    }


def process_due_reminders(db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Find and dispatch all due active reminders."""
    if not _process_lock.acquire(blocking=False):
        return []
    results: List[Dict[str, Any]] = []
    try:
        due_customers = db.get_due_customers(db_path=db_path)
        for customer in due_customers:
            try:
                res = dispatch_customer_reminder(
                    customer=customer,
                    trigger_type="scheduled",
                    advance_schedule=True,
                    db_path=db_path,
                )
                results.append(res)
            except Exception as exc:
                logger.exception("Error processing reminder for customer %s", customer.get("id"))
                db.add_message_log(
                    customer_id=customer.get("id"),
                    customer_name=customer.get("name", ""),
                    phone=customer.get("phone", ""),
                    provider="system",
                    trigger_type="scheduled",
                    message_body="",
                    status="failed",
                    error_message=str(exc),
                    db_path=db_path,
                )
    finally:
        _process_lock.release()
    return results


def start_scheduler(db_path: Optional[str] = None, interval_seconds: int = 30) -> BackgroundScheduler:
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        return _scheduler
    scheduler = BackgroundScheduler(timezone="UTC", daemon=True)
    scheduler.add_job(
        process_due_reminders,
        trigger="interval",
        seconds=interval_seconds,
        kwargs={"db_path": db_path},
        id="due_rent_reminders",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.start()
    _scheduler = scheduler
    logger.info("Rent reminder scheduler started (interval=%ss)", interval_seconds)
    return scheduler


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        try:
            _scheduler.shutdown(wait=False)
        except Exception:
            pass
        _scheduler = None
