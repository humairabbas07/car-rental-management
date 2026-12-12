from dataclasses import dataclass
from typing import Any, Dict, Optional

import requests

from app.scheduling import build_wa_me_url, format_amount, format_local_dt


@dataclass
class SendResult:
    success: bool
    provider: str
    external_id: str = ""
    error: str = ""
    simulated: bool = False


def send_via_dry_run(phone: str, message: str) -> SendResult:
    return SendResult(
        success=True,
        provider="dry_run",
        external_id="simulated-ok",
        error="",
        simulated=True,
    )


def send_via_ntfy(
    phone: str,
    message: str,
    settings: Dict[str, Any],
    customer: Optional[Dict[str, Any]] = None,
) -> SendResult:
    server = (settings.get("ntfy_server") or "https://ntfy.sh").strip().rstrip("/")
    topic = (settings.get("ntfy_topic") or "").strip().strip("/")
    token = (settings.get("ntfy_token") or "").strip()
    app_url = (settings.get("ntfy_app_url") or "").strip().rstrip("/")

    if not topic:
        return SendResult(
            success=False,
            provider="ntfy",
            error="ntfy topic is not set. Enter a secret topic name in Settings.",
        )

    wa_url = build_wa_me_url(phone, message)
    if customer:
        amt = format_amount(customer.get("rent_amount", 0), customer.get("currency", "AUD"))
        car_parts = [customer.get("car_model") or "", customer.get("rego") or ""]
        car = " · ".join(p for p in car_parts if p) or "Rental Car"
        title = f"Rent Due: {customer.get('name', 'Customer')} ({amt})"
        body = f"{car} ({phone})\nTap 'Send WhatsApp' to send the pre-filled reminder."
    else:
        title = "Rent Reminders Test Alert"
        body = message

    actions = f"view, Send WhatsApp, {wa_url}"
    if app_url:
        actions = f"{actions}; view, Open Dashboard, {app_url}"

    headers: Dict[str, str] = {
        "Title": title,
        "Priority": "high",
        "Tags": "car,money_with_wings",
        "Actions": actions,
    }
    if app_url:
        headers["Click"] = app_url
    else:
        headers["Click"] = wa_url
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        resp = requests.post(f"{server}/{topic}", data=body.encode("utf-8"), headers=headers, timeout=15)
        data = resp.json() if resp.content and resp.headers.get("content-type", "").startswith("application/json") else {}
        if 200 <= resp.status_code < 300:
            return SendResult(
                success=True,
                provider="ntfy",
                external_id=str(data.get("id", "ntfy-ok")),
            )
        return SendResult(
            success=False,
            provider="ntfy",
            error=data.get("error") or resp.text or f"HTTP {resp.status_code}",
        )
    except requests.RequestException as exc:
        return SendResult(success=False, provider="ntfy", error=str(exc))


def send_via_meta_cloud(
    phone: str,
    message: str,
    settings: Dict[str, Any],
    customer: Optional[Dict[str, Any]] = None,
) -> SendResult:
    phone_number_id = (settings.get("meta_phone_number_id") or "").strip()
    access_token = (settings.get("meta_access_token") or "").strip()
    api_version = (settings.get("meta_api_version") or "v21.0").strip()

    if not phone_number_id or not access_token:
        return SendResult(
            success=False,
            provider="meta_cloud",
            error="Meta WhatsApp Cloud API credentials are missing (Phone Number ID or Access Token).",
        )

    to_digits = phone.lstrip("+")
    url = f"https://graph.facebook.com/{api_version}/{phone_number_id}/messages"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    use_template = str(settings.get("meta_use_template", "false")).lower() in ("1", "true", "yes")
    if use_template and customer is not None:
        template_name = (settings.get("meta_template_name") or "rent_reminder").strip()
        template_lang = (settings.get("meta_template_lang") or "en_AU").strip()
        car_label = (customer.get("car_model") or "").strip() or "your rental car"
        if customer.get("rego"):
            car_label = f"{car_label} ({customer['rego']})"
        amount_str = format_amount(customer.get("rent_amount", 0), customer.get("currency", "AUD"))
        due_str = format_local_dt(customer.get("next_run_at"), customer.get("timezone") or settings.get("timezone"))
        payload: Dict[str, Any] = {
            "messaging_product": "whatsapp",
            "to": to_digits,
            "type": "template",
            "template": {
                "name": template_name,
                "language": {"code": template_lang},
                "components": [
                    {
                        "type": "body",
                        "parameters": [
                            {"type": "text", "text": (customer.get("name") or "Customer").split()[0]},
                            {"type": "text", "text": amount_str},
                            {"type": "text", "text": car_label},
                            {"type": "text", "text": due_str},
                        ],
                    }
                ],
            },
        }
    else:
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to_digits,
            "type": "text",
            "text": {"preview_url": False, "body": message},
        }

    try:
        resp = requests.post(url, json=payload, headers=headers, timeout=15)
        data = resp.json() if resp.content else {}
        if resp.status_code in (200, 201):
            messages = data.get("messages") or []
            msg_id = messages[0].get("id", "") if messages else ""
            return SendResult(success=True, provider="meta_cloud", external_id=msg_id)
        err = data.get("error", {}).get("message") or resp.text or f"HTTP {resp.status_code}"
        return SendResult(success=False, provider="meta_cloud", error=str(err))
    except requests.RequestException as exc:
        return SendResult(success=False, provider="meta_cloud", error=str(exc))


def send_via_twilio(phone: str, message: str, settings: Dict[str, Any]) -> SendResult:
    account_sid = (settings.get("twilio_account_sid") or "").strip()
    auth_token = (settings.get("twilio_auth_token") or "").strip()
    from_number = (settings.get("twilio_whatsapp_from") or "").strip()

    if not account_sid or not auth_token or not from_number:
        return SendResult(
            success=False,
            provider="twilio",
            error="Twilio WhatsApp credentials are missing (Account SID, Auth Token, or From number).",
        )

    if not from_number.startswith("whatsapp:"):
        from_number = f"whatsapp:{from_number}"
    to_number = phone if phone.startswith("whatsapp:") else f"whatsapp:{phone}"

    url = f"https://api.twilio.com/2010-04-01/Accounts/{account_sid}/Messages.json"
    try:
        resp = requests.post(
            url,
            data={"From": from_number, "To": to_number, "Body": message},
            auth=(account_sid, auth_token),
            timeout=15,
        )
        data = resp.json() if resp.content else {}
        if resp.status_code in (200, 201):
            return SendResult(success=True, provider="twilio", external_id=data.get("sid", ""))
        err = data.get("message") or resp.text or f"HTTP {resp.status_code}"
        return SendResult(success=False, provider="twilio", error=str(err))
    except requests.RequestException as exc:
        return SendResult(success=False, provider="twilio", error=str(exc))


def send_whatsapp_message(
    phone: str,
    message: str,
    settings: Dict[str, Any],
    customer: Optional[Dict[str, Any]] = None,
    force_provider: Optional[str] = None,
) -> SendResult:
    provider = (force_provider or settings.get("provider") or "dry_run").strip().lower()
    if provider == "ntfy":
        return send_via_ntfy(phone, message, settings, customer=customer)
    if provider == "meta_cloud":
        return send_via_meta_cloud(phone, message, settings, customer=customer)
    if provider == "twilio":
        return send_via_twilio(phone, message, settings)
    return send_via_dry_run(phone, message)
