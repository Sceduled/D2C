"""
WhatsApp sending adapter.

Provider priority (first configured wins):
  1. Meta Cloud API — set WHATSAPP_PHONE_NUMBER_ID + WHATSAPP_ACCESS_TOKEN in .env
  2. Wati           — set WATI_API_ENDPOINT + WATI_ACCESS_TOKEN in .env
  3. AiSensy        — set AISENSY_API_KEY in .env
  4. Stub/log       — SEND_LIVE=False or no keys set (dev default)
"""

import json
from datetime import datetime, timezone
from pathlib import Path

import httpx

from app.config import settings


LOG_PATH = Path(__file__).parent.parent / "logs" / "whatsapp_sent.jsonl"
LOG_PATH.parent.mkdir(exist_ok=True)


def _log_message(record: dict) -> None:
    record["logged_at"] = datetime.now(timezone.utc).isoformat()
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def _normalise_phone(phone: str) -> str:
    """Strip leading + for providers that expect plain E.164 digits."""
    return phone.lstrip("+")


# ---------------------------------------------------------------------------
# Wati
# ---------------------------------------------------------------------------

def _send_via_wati(phone: str, message: str) -> dict:
    """Send a free-form session message via Wati (within 24h customer reply window)."""
    num = _normalise_phone(phone)
    url = f"{settings.wati_api_endpoint.rstrip('/')}/api/v1/sendSessionMessage/{num}"
    headers = {"Authorization": f"Bearer {settings.wati_access_token}"}
    with httpx.Client(timeout=15.0) as client:
        r = client.post(url, json={"messageText": message}, headers=headers)
        r.raise_for_status()
        return r.json()


def _send_template_via_wati(
    phone: str,
    template_name: str,
    params: list[str],
    broadcast_name: str = "",
) -> dict:
    """Send a pre-approved template via Wati."""
    num = _normalise_phone(phone)
    url = f"{settings.wati_api_endpoint.rstrip('/')}/api/v1/sendTemplateMessage"
    headers = {"Authorization": f"Bearer {settings.wati_access_token}"}
    body = {
        "template_name": template_name,
        "broadcast_name": broadcast_name or template_name,
        "parameters": [{"name": str(i + 1), "value": v} for i, v in enumerate(params)],
    }
    with httpx.Client(timeout=15.0) as client:
        r = client.post(url, params={"whatsappNumber": num}, json=body, headers=headers)
        r.raise_for_status()
        return r.json()


# ---------------------------------------------------------------------------
# Meta WhatsApp Cloud API
# ---------------------------------------------------------------------------

_META_BASE = "https://graph.facebook.com/v19.0"


def _send_via_meta(phone: str, message: str) -> dict:
    """Send a free-form message via Meta WhatsApp Cloud API."""
    url = f"{_META_BASE}/{settings.whatsapp_phone_number_id}/messages"
    headers = {
        "Authorization": f"Bearer {settings.whatsapp_access_token}",
        "Content-Type": "application/json",
    }
    body = {
        "messaging_product": "whatsapp",
        "to": _normalise_phone(phone),
        "type": "text",
        "text": {"body": message},
    }
    with httpx.Client(timeout=15.0) as client:
        r = client.post(url, json=body, headers=headers)
        r.raise_for_status()
        return r.json()


def _send_template_via_meta(phone: str, template_name: str, params: list[str]) -> dict:
    """Send a Meta-approved template via Cloud API."""
    components = []
    if params:
        components.append({
            "type": "body",
            "parameters": [{"type": "text", "text": p} for p in params],
        })
    url = f"{_META_BASE}/{settings.whatsapp_phone_number_id}/messages"
    headers = {
        "Authorization": f"Bearer {settings.whatsapp_access_token}",
        "Content-Type": "application/json",
    }
    body = {
        "messaging_product": "whatsapp",
        "to": _normalise_phone(phone),
        "type": "template",
        "template": {
            "name": template_name,
            "language": {"code": "en"},
            "components": components,
        },
    }
    with httpx.Client(timeout=15.0) as client:
        r = client.post(url, json=body, headers=headers)
        r.raise_for_status()
        return r.json()


# ---------------------------------------------------------------------------
# AiSensy
# ---------------------------------------------------------------------------

def _send_via_aisensy(phone: str, message: str) -> dict:
    payload = {
        "apiKey": settings.aisensy_api_key,
        "campaignName": settings.aisensy_campaign_name,
        "destination": phone,
        "userName": "customer",
        "templateParams": [message],
    }
    with httpx.Client(timeout=15.0) as client:
        r = client.post("https://backend.aisensy.com/campaign/t1/api/v2", json=payload)
        r.raise_for_status()
        return r.json()


def _send_template_via_aisensy(phone: str, campaign_name: str, params: list[str]) -> dict:
    payload = {
        "apiKey": settings.aisensy_api_key,
        "campaignName": campaign_name,
        "destination": phone,
        "userName": "customer",
        "templateParams": params,
    }
    with httpx.Client(timeout=15.0) as client:
        r = client.post("https://backend.aisensy.com/campaign/t1/api/v2", json=payload)
        r.raise_for_status()
        return r.json()


# ---------------------------------------------------------------------------
# Provider routing helpers
# ---------------------------------------------------------------------------

def _active_provider() -> str:
    if settings.whatsapp_phone_number_id and settings.whatsapp_access_token:
        return "meta"
    if settings.wati_api_endpoint and settings.wati_access_token:
        return "wati"
    if settings.aisensy_api_key:
        return "aisensy"
    return "stub"


# ---------------------------------------------------------------------------
# Public API — same signature regardless of provider
# ---------------------------------------------------------------------------

def send_whatsapp_template(
    phone: str | None,
    campaign_name: str,
    params: list[str],
    intent_event: str,
) -> dict:
    """Send a Meta-approved WhatsApp template.

    campaign_name is used as-is for AiSensy; treated as template_name for Wati.
    params maps to {{1}}, {{2}}, ... placeholders in order.
    """
    if not phone:
        record = {"status": "skipped", "reason": "no_phone",
                  "campaign": campaign_name, "intent_event": intent_event}
        _log_message(record)
        return record

    provider = _active_provider()
    if not settings.send_live or provider == "stub":
        record = {"status": "stubbed", "phone": phone, "campaign": campaign_name,
                  "params": params, "intent_event": intent_event, "provider": provider}
        _log_message(record)
        return record

    try:
        if provider == "meta":
            api_response = _send_template_via_meta(phone, campaign_name, params)
        elif provider == "wati":
            api_response = _send_template_via_wati(phone, campaign_name, params)
        else:
            api_response = _send_template_via_aisensy(phone, campaign_name, params)
        record = {"status": "sent", "phone": phone, "campaign": campaign_name,
                  "params": params, "intent_event": intent_event,
                  "provider": provider, "api_response": api_response}
    except httpx.HTTPError as e:
        record = {"status": "error", "phone": phone, "campaign": campaign_name,
                  "params": params, "intent_event": intent_event,
                  "provider": provider, "error": str(e)}
    _log_message(record)
    return record


def send_whatsapp(phone: str | None, message: str, intent_event: str) -> dict:
    if not phone:
        record = {"status": "skipped", "reason": "no_phone",
                  "message": message, "intent_event": intent_event}
        _log_message(record)
        return record

    provider = _active_provider()
    if not settings.send_live or provider == "stub":
        record = {"status": "stubbed", "phone": phone, "message": message,
                  "intent_event": intent_event, "provider": provider}
        _log_message(record)
        return record

    try:
        if provider == "meta":
            api_response = _send_via_meta(phone, message)
        elif provider == "wati":
            api_response = _send_via_wati(phone, message)
        else:
            api_response = _send_via_aisensy(phone, message)
        record = {"status": "sent", "phone": phone, "message": message,
                  "intent_event": intent_event, "provider": provider,
                  "api_response": api_response}
    except httpx.HTTPError as e:
        record = {"status": "error", "phone": phone, "message": message,
                  "intent_event": intent_event, "provider": provider, "error": str(e)}
    _log_message(record)
    return record
