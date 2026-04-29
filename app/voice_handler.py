"""
Voice call outcome handler — Bolna AI.

Called by the /webhooks/bolna/call-status endpoint for every Bolna event.

Bolna sends one webhook per status transition. We act on terminal statuses:

  completed         → customer answered; extract transcript, check signals
  no-answer         → not picked up → retry call (max 2 retries) → WhatsApp fallback
  busy              → line busy → retry in 1h (max 2 retries) → WhatsApp fallback
  failed / canceled → call failed → mark and log
  stopped           → provider issue → mark and log
  balance-low       → account issue → alert ops

Intermediate statuses (scheduled, queued, initiated, ringing, in-progress,
call-disconnected) are acknowledged without action.

Bolna payload key reference:
  id                          → execution_id (our call_id in voice_calls)
  status                      → terminal status string
  transcript                  → full conversation text
  answered_by_voice_mail      → bool: voicemail detected?
  telephony_data.hangup_reason → "normal", "no-answer", "busy", etc.
  telephony_data.hangup_by    → "customer" | "agent"
  telephony_data.recording_url → call recording
"""

from datetime import datetime, timedelta, timezone

# Bolna terminal statuses
_TERMINAL = {"completed", "no-answer", "busy", "failed", "canceled", "stopped", "balance-low"}
_INTERMEDIATE = {"scheduled", "queued", "initiated", "ringing", "in-progress", "call-disconnected"}

_MAX_CALL_ATTEMPTS = 3  # 1 original + 2 retries


def handle_bolna_event(payload: dict) -> dict:
    """
    Single entry point for all Bolna webhook events.
    Routes to the correct handler based on status.
    """
    # Bolna uses 'id' for execution_id in the payload root
    execution_id = payload.get("id") or payload.get("execution_id", "")
    status = payload.get("status", "")

    if not execution_id:
        return {"action": "ignored", "reason": "missing execution_id"}

    # Intermediate statuses — acknowledge only
    if status in _INTERMEDIATE:
        print(f"[voice] execution {execution_id} — intermediate status: {status}")
        return {"action": "acknowledged", "status": status, "execution_id": execution_id}

    # Non-terminal unknown statuses — log and ignore
    if status not in _TERMINAL:
        print(f"[voice] execution {execution_id} — unknown status: {status}")
        return {"action": "ignored", "reason": f"unknown status: {status}"}

    from app.db import get_voice_call, get_sequence

    vc = get_voice_call(execution_id)
    if not vc:
        # Fallback: try fetching from Bolna API
        from app.voice_sender import fetch_execution
        data = fetch_execution(execution_id)
        if not data:
            return {"action": "ignored", "reason": "execution_id not in voice_calls and API fetch failed"}
        # Store the mapping now
        seq_id_from_context = payload.get("context_details", {}).get("sequence_id")
        if seq_id_from_context:
            from app.db import log_voice_call
            telephony = payload.get("telephony_data", {})
            log_voice_call(int(seq_id_from_context), execution_id, telephony.get("to_number", ""))
            vc = get_voice_call(execution_id)
        if not vc:
            return {"action": "ignored", "reason": "cannot resolve execution_id to sequence"}

    sequence_id = vc["sequence_id"]
    seq = get_sequence(sequence_id)
    if not seq:
        return {"action": "ignored", "reason": "sequence not found"}

    # Route by terminal status
    if status == "completed":
        return _handle_completed(execution_id, sequence_id, seq, payload)

    if status == "no-answer":
        return _handle_no_answer(execution_id, sequence_id, seq)

    if status == "busy":
        return _handle_busy(execution_id, sequence_id, seq)

    if status in ("failed", "canceled", "stopped", "balance-low"):
        return _handle_failed(execution_id, sequence_id, seq, status)

    return {"action": "ignored", "reason": f"unhandled status: {status}"}


def _handle_completed(execution_id: str, sequence_id: int, seq: dict, payload: dict) -> dict:
    """
    Call completed (answered + AI conversation ran).
    Extract transcript, check voicemail, update profile, detect signals.
    """
    from app.db import (
        update_voice_call_status, add_conversation_msg, log_message,
        log_handoff, log_hot_lead_signal, set_sequence_status,
    )
    from app.conversation_agent import is_hot_lead, needs_handoff
    from app.brand_loader import load_brand

    telephony = payload.get("telephony_data") or {}
    transcript_text = payload.get("transcript") or ""
    answered_voicemail = payload.get("answered_by_voice_mail", False)
    hangup_reason = telephony.get("hangup_reason", "normal")

    # Voicemail — Bolna detected answering machine
    if answered_voicemail:
        update_voice_call_status(
            execution_id, "voicemail",
            disconnection_reason=hangup_reason,
            transcript=transcript_text,
        )
        _send_voicemail_whatsapp(seq)
        print(f"[voice] seq {sequence_id} — voicemail detected, WhatsApp fallback sent")
        return {"action": "voicemail_whatsapp_sent", "sequence_id": sequence_id}

    # Answered by human — process transcript
    update_voice_call_status(
        execution_id, "answered",
        disconnection_reason=hangup_reason,
        transcript=transcript_text,
        summary=_build_summary(payload),
    )

    # Store transcript in conversations so CRM panel shows it
    if transcript_text:
        add_conversation_msg(sequence_id, "assistant", f"[voice transcript] {transcript_text[:2000]}")
    log_message(sequence_id, 4, transcript_text[:500] or "[voice call completed]", "answered", channel="voice")

    # Update customer profile from spoken text
    combined_customer_text = _extract_customer_speech(transcript_text)
    if combined_customer_text and seq.get("phone"):
        from app.customer_profile import update_profile_from_reply
        update_profile_from_reply(seq["phone"], seq["brand_id"], combined_customer_text)

    brand = load_brand()
    actions_taken = []

    # Hot lead signal in voice
    if is_hot_lead(combined_customer_text):
        actions_taken.append("hot_lead_alert")
        log_hot_lead_signal(sequence_id, combined_customer_text, source="voice")
        _send_hot_lead_alert_voice(brand, seq, combined_customer_text, _build_summary(payload))

    # Handoff trigger in voice
    if needs_handoff(combined_customer_text):
        actions_taken.append("handoff")
        from app.scheduler import cancel_sequence
        set_sequence_status(sequence_id, "handed_off")
        cancel_sequence(sequence_id)
        log_handoff(sequence_id, combined_customer_text, conversation_brief=_build_summary(payload))
        _send_handoff_alert_voice(brand, seq, combined_customer_text, _build_summary(payload))

    print(f"[voice] seq {sequence_id} — completed. Signals: {actions_taken or ['none']}")
    return {
        "action": "transcript_stored",
        "sequence_id": sequence_id,
        "signals": actions_taken,
        "answered_by_voice_mail": False,
    }


def _handle_no_answer(execution_id: str, sequence_id: int, seq: dict) -> dict:
    from app.db import update_voice_call_status, increment_voice_call_attempts

    attempts = increment_voice_call_attempts(sequence_id)
    update_voice_call_status(execution_id, "no_answer", disconnection_reason="no-answer")
    if attempts < _MAX_CALL_ATTEMPTS:
        _schedule_retry_call(sequence_id, seq["brand_id"], delay_hours=3)
        return {"action": f"retry_scheduled (attempt {attempts})", "sequence_id": sequence_id}
    # Exhausted retries → WhatsApp fallback
    _send_no_answer_whatsapp(seq)
    return {"action": "no_answer_whatsapp_sent", "sequence_id": sequence_id}


def _handle_busy(execution_id: str, sequence_id: int, seq: dict) -> dict:
    from app.db import update_voice_call_status, increment_voice_call_attempts

    attempts = increment_voice_call_attempts(sequence_id)
    update_voice_call_status(execution_id, "busy", disconnection_reason="busy")
    if attempts < _MAX_CALL_ATTEMPTS:
        _schedule_retry_call(sequence_id, seq["brand_id"], delay_hours=1)
        return {"action": f"busy_retry_scheduled (attempt {attempts})", "sequence_id": sequence_id}
    _send_no_answer_whatsapp(seq)
    return {"action": "busy_whatsapp_sent", "sequence_id": sequence_id}


def _handle_failed(execution_id: str, sequence_id: int, seq: dict, reason: str) -> dict:
    from app.db import update_voice_call_status
    update_voice_call_status(execution_id, f"failed:{reason}", disconnection_reason=reason)
    print(f"[voice] seq {sequence_id} — call {reason}")
    return {"action": "failed", "reason": reason, "sequence_id": sequence_id}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _build_summary(payload: dict) -> str:
    """Build a short summary from Bolna's extracted_data or transcript."""
    extracted = payload.get("extracted_data") or {}
    if extracted:
        return "; ".join(f"{k}: {v}" for k, v in extracted.items() if v)
    transcript = payload.get("transcript") or ""
    # Return last 300 chars of transcript as a rough summary
    return transcript[-300:].strip() if transcript else ""


def _extract_customer_speech(transcript: str) -> str:
    """
    Extract lines starting with 'Customer:' or 'User:' from Bolna's
    plain-text transcript. Falls back to the full text.
    """
    lines = []
    for line in transcript.splitlines():
        low = line.lower().strip()
        if low.startswith("customer:") or low.startswith("user:"):
            lines.append(line.split(":", 1)[-1].strip())
    return " ".join(lines) if lines else transcript


def _schedule_retry_call(sequence_id: int, brand_id: str, delay_hours: int) -> None:
    from app.scheduler import _scheduler
    run_at = datetime.now(timezone.utc) + timedelta(hours=delay_hours)
    _scheduler.add_job(
        _retry_voice_job,
        trigger="date",
        run_date=run_at,
        args=[sequence_id, brand_id],
        id=f"voice_retry_{sequence_id}_{int(run_at.timestamp())}",
        replace_existing=False,
    )
    print(f"[voice] seq {sequence_id} — retry call scheduled for {run_at.isoformat()}")


def _retry_voice_job(sequence_id: int, brand_id: str) -> None:
    """APScheduler job: re-attempt the voice call."""
    import json
    from app.db import get_sequence, is_blacklisted, is_suppressed, log_message
    from app.brand_loader import load_brand
    from app.followup_generator import generate_voice_script
    from app.intent_parser import IntentSignal
    from app.voice_sender import send_voice

    if is_suppressed(sequence_id):
        print(f"[voice retry] seq {sequence_id} — suppressed, skipping")
        return

    seq = get_sequence(sequence_id)
    if not seq:
        return

    intent_dict = json.loads(seq["intent_json"])
    intent = IntentSignal(**intent_dict)

    if is_blacklisted(intent.customer_phone or ""):
        print(f"[voice retry] seq {sequence_id} — blacklisted, skipping")
        return

    brand = load_brand()
    script = generate_voice_script(intent, brand)
    result = send_voice(intent.customer_phone, script, sequence_id)
    log_message(sequence_id, 4, script, result["status"], channel="voice")
    print(f"[voice retry] seq {sequence_id} — {result['status']}")


def _send_voicemail_whatsapp(seq: dict) -> None:
    from app.whatsapp_sender import send_whatsapp
    from app.brand_loader import load_brand
    from app.db import log_message

    brand = load_brand()
    name  = seq.get("name") or "there"
    link  = brand.get("checkout_url", "")

    message = (
        f"Hey {name}, just tried giving you a quick call — "
        f"looks like you might have been busy. "
        f"No worries at all. If you have a question about the products "
        f"or want to pick up where you left off, I'm right here on WhatsApp. "
        + (f"And if you're ready, here's the link: {link}" if link else "")
    )
    result = send_whatsapp(seq.get("phone"), message, "voicemail_followup")
    log_message(seq["id"], 4, message, result["status"], channel="whatsapp")
    print(f"[voice] seq {seq['id']} — voicemail WhatsApp sent: {result['status']}")


def _send_no_answer_whatsapp(seq: dict) -> None:
    from app.whatsapp_sender import send_whatsapp
    from app.brand_loader import load_brand
    from app.db import log_message

    brand = load_brand()
    name  = seq.get("name") or "there"
    link  = brand.get("checkout_url", "")

    message = (
        f"Hi {name}, tried reaching you a couple of times — "
        f"you must be caught up with things. "
        + (f"I'll leave this here in case it's useful: {link}. " if link else "")
        + f"Feel free to reply here anytime if you have a question. No pressure at all."
    )
    result = send_whatsapp(seq.get("phone"), message, "no_answer_followup")
    log_message(seq["id"], 4, message, result["status"], channel="whatsapp")
    print(f"[voice] seq {seq['id']} — no-answer WhatsApp sent: {result['status']}")


def _send_hot_lead_alert_voice(brand: dict, seq: dict,
                                customer_text: str, summary: str) -> None:
    handoff_email = brand.get("human_handoff_email")
    if not handoff_email:
        return
    try:
        from app.config import settings
        import sendgrid
        from sendgrid.helpers.mail import Mail
        body = (
            f"VOICE CALL HOT LEAD\n\n"
            f"Customer: {seq.get('name') or seq.get('phone')}\n"
            f"Phone: {seq.get('phone')}\n"
            f"Sequence ID: {seq['id']}\n\n"
            f"What they said:\n{customer_text[:500]}\n\n"
            f"Call summary:\n{summary}"
        )
        sendgrid.SendGridAPIClient(api_key=settings.sendgrid_api_key).send(Mail(
            from_email=settings.sendgrid_from_email,
            to_emails=handoff_email,
            subject=f"[D2C Agent] Voice call hot lead — {brand.get('brand_name', '')}",
            plain_text_content=body,
        ))
    except Exception:
        pass


def _send_handoff_alert_voice(brand: dict, seq: dict,
                               customer_text: str, summary: str) -> None:
    handoff_email = brand.get("human_handoff_email")
    if not handoff_email:
        return
    try:
        from app.config import settings
        import sendgrid
        from sendgrid.helpers.mail import Mail
        body = (
            f"VOICE CALL HANDOFF REQUIRED\n\n"
            f"Customer: {seq.get('name') or seq.get('phone')}\n"
            f"Phone: {seq.get('phone')}\n"
            f"Sequence ID: {seq['id']}\n\n"
            f"Trigger detected in call:\n{customer_text[:500]}\n\n"
            f"Call summary:\n{summary}"
        )
        sendgrid.SendGridAPIClient(api_key=settings.sendgrid_api_key).send(Mail(
            from_email=settings.sendgrid_from_email,
            to_emails=handoff_email,
            subject=f"[D2C Agent] Voice handoff required — {brand.get('brand_name', '')}",
            plain_text_content=body,
        ))
    except Exception:
        pass
