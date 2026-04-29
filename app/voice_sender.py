"""
Outbound voice call adapter — Bolna AI.

Two modes:
- send_live=False  : logs to logs/voice_calls.jsonl, no real call made
- send_live=True   : calls Bolna POST /call API

How it works with Bolna:
  1. We POST to https://api.bolna.ai/call with the agent_id and recipient number.
  2. Bolna connects to the customer and runs the AI agent configured on the
     Bolna dashboard. `user_data` carries the LLM-generated voice script so
     the agent knows the customer's name, product, and reason for the call.
  3. Bolna sends status webhooks to /webhooks/bolna/call-status.
  4. We store the execution_id → sequence_id mapping in voice_calls so we
     can act on the outcome (no-answer retry, voicemail fallback, transcript).
"""

import json
from datetime import datetime, timezone
from pathlib import Path

import httpx

from app.config import settings

LOG_PATH = Path(__file__).parent.parent / "logs" / "voice_calls.jsonl"
LOG_PATH.parent.mkdir(exist_ok=True)

BOLNA_API_BASE = "https://api.bolna.ai"


def _log(record: dict) -> None:
    record["logged_at"] = datetime.now(timezone.utc).isoformat()
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def send_voice(
    phone: str | None,
    script: str,
    sequence_id: int,
    user_data: dict | None = None,
) -> dict:
    """
    Initiate an outbound AI voice call via Bolna.

    `script` is passed as `user_data.opening_context` so the Bolna agent can
    personalise its opening line and then hold a live conversation.

    On success, stores execution_id → sequence_id in voice_calls so the
    /webhooks/bolna/call-status handler can look up context from execution_id.
    """
    if not phone:
        record = {"status": "skipped", "reason": "no_phone", "sequence_id": sequence_id}
        _log(record)
        return record

    if not settings.send_live or not settings.bolna_api_key:
        stub_id = f"stub_{sequence_id}_{int(datetime.now(timezone.utc).timestamp())}"
        record = {
            "status": "stubbed",
            "phone": phone,
            "execution_id": stub_id,
            "script_preview": script[:120],
            "sequence_id": sequence_id,
        }
        _log(record)
        _store_call(sequence_id, stub_id, phone)
        return record

    payload: dict = {
        "agent_id": settings.bolna_agent_id,
        "recipient_phone_number": phone,
        "user_data": {
            "opening_context": script,
            **(user_data or {}),
        },
    }
    if settings.bolna_from_number:
        payload["from_phone_number"] = settings.bolna_from_number

    try:
        resp = httpx.post(
            f"{BOLNA_API_BASE}/call",
            headers={
                "Authorization": f"Bearer {settings.bolna_api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
        execution_id = data.get("execution_id") or data.get("call_id", "")
        record = {
            "status": "sent",
            "phone": phone,
            "execution_id": execution_id,
            "sequence_id": sequence_id,
        }
        _store_call(sequence_id, execution_id, phone)
    except Exception as e:
        record = {
            "status": "error",
            "phone": phone,
            "error": str(e),
            "sequence_id": sequence_id,
        }

    _log(record)
    return record


def _store_call(sequence_id: int, execution_id: str, phone: str) -> None:
    """Persist execution_id → sequence_id mapping for outcome tracking."""
    try:
        from app.db import log_voice_call
        log_voice_call(sequence_id, execution_id, phone)
    except Exception as e:
        print(f"[voice] failed to store call mapping: {e}")


def fetch_execution(execution_id: str) -> dict | None:
    """
    Fetch full execution details from Bolna API.
    Returns the execution object or None on failure.
    """
    if not settings.bolna_api_key:
        return None
    try:
        resp = httpx.get(
            f"{BOLNA_API_BASE}/executions/{execution_id}",
            headers={"Authorization": f"Bearer {settings.bolna_api_key}"},
            timeout=10,
        )
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        print(f"[voice] execution fetch failed for {execution_id}: {e}")
        return None
