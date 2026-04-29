"""
APScheduler-based follow-up sequence runner.

5-gate check before every send:
  1. Suppressed?         → skip
  2. Blacklisted?        → skip
  3. In conversation / handed off? → skip
  4. Outside send window? → reschedule to next window open
  5. Daily cap reached?  → skip

Steps:
  1 — 4h   / 10s demo   (educational WhatsApp)
  2 — 3d   / 20s demo   (social proof WhatsApp)
  3 — 7d   / 30s demo   (final nudge + link)
  4 — 8d   / 40s demo   (voice call fallback)

Additional jobs:
  retry_processor — every 5 minutes, retries failed sends with exponential backoff
"""

import json
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from apscheduler.schedulers.background import BackgroundScheduler

from app.config import settings

if TYPE_CHECKING:
    pass

# Initialised lazily in start() so the SQLite path respects any monkeypatch in tests.
_scheduler: BackgroundScheduler | None = None

_DELAYS: dict[int, int] = (
    {1: 10, 2: 20, 3: 30, 4: 40}
    if settings.demo_fast_sequence
    else {1: 4 * 3600, 2: 3 * 86400, 3: 7 * 86400, 4: 8 * 86400}
)


def start() -> None:
    global _scheduler
    from app.config import settings
    from app.db import DB_PATH
    from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore

    jobstore_url = settings.database_url if settings.database_url else f"sqlite:///{DB_PATH}"
    _scheduler = BackgroundScheduler(
        jobstores={"default": SQLAlchemyJobStore(url=jobstore_url)},
        job_defaults={"misfire_grace_time": 3600},
        timezone="UTC",
    )
    _scheduler.start()
    # Register retry processor — runs every 5 minutes
    _scheduler.add_job(
        _retry_processor_job,
        trigger="interval",
        minutes=5,
        id="retry_processor",
        replace_existing=True,
    )


def stop() -> None:
    if _scheduler.running:
        _scheduler.shutdown(wait=False)


def schedule_sequence(sequence_id: int, brand_id: str) -> None:
    for step, delay_seconds in _DELAYS.items():
        run_at = datetime.now(timezone.utc) + timedelta(seconds=delay_seconds)
        _scheduler.add_job(
            _send_followup_job,
            trigger="date",
            run_date=run_at,
            args=[sequence_id, brand_id, step],
            id=f"seq_{sequence_id}_step_{step}",
            replace_existing=True,
        )

    # Expire check: fires 24h after the final step (60s in demo).
    # If the sequence is still active with no reply, it's recorded as expired.
    final_delay = max(_DELAYS.values())
    expire_grace = 60 if settings.demo_fast_sequence else 86400
    expire_at = datetime.now(timezone.utc) + timedelta(seconds=final_delay + expire_grace)
    _scheduler.add_job(
        _expire_check_job,
        trigger="date",
        run_date=expire_at,
        args=[sequence_id],
        id=f"seq_{sequence_id}_expire",
        replace_existing=True,
    )


def cancel_sequence(sequence_id: int) -> None:
    for step in _DELAYS:
        job_id = f"seq_{sequence_id}_step_{step}"
        if _scheduler.get_job(job_id):
            _scheduler.remove_job(job_id)
    expire_job_id = f"seq_{sequence_id}_expire"
    if _scheduler.get_job(expire_job_id):
        _scheduler.remove_job(expire_job_id)


def _apply_preferred_send_hour(run_at: datetime, preferred_hour: int | None) -> datetime:
    """Shift run_at to the customer's preferred send hour on the same or next day."""
    if preferred_hour is None:
        return run_at
    adjusted = run_at.replace(hour=preferred_hour, minute=0, second=0, microsecond=0)
    # If the adjusted time is in the past, push to next day at that hour
    if adjusted <= datetime.now(timezone.utc):
        adjusted += timedelta(days=1)
    return adjusted


def _send_followup_job(sequence_id: int, brand_id: str, step: int) -> None:
    """Runs inside the APScheduler thread — 5-gate check then send."""
    from app.brand_loader import load_brand
    from app.channel_dispatcher import dispatch
    from app.db import (
        get_sequence, is_suppressed, is_blacklisted,
        get_messages_today, log_message, add_retry_item,
        get_strategy_from_sequence, get_last_customer_reply_time,
        get_customer_profile, get_conversation_history, add_conversation_msg,
    )
    from app.followup_generator import generate_followup_message, generate_voice_script
    from app.guardrails import validate, add_opt_out_footer
    from app.intent_parser import IntentSignal
    from app.send_window import is_within_window, next_window_open
    from app.voice_sender import send_voice

    # Gate 1 — purchased
    if is_suppressed(sequence_id):
        print(f"[scheduler] seq {sequence_id} step {step} — suppressed, skipping")
        return

    row = get_sequence(sequence_id)
    if not row:
        return

    # Gate 2 — opted out
    intent_dict = json.loads(row["intent_json"])
    intent = IntentSignal(**intent_dict)
    if is_blacklisted(intent.customer_phone or ""):
        print(f"[scheduler] seq {sequence_id} step {step} — blacklisted, skipping")
        return

    # Gate 3 — customer is in active conversation or handed off
    if row["status"] in ("in_conversation", "handed_off"):
        print(f"[scheduler] seq {sequence_id} step {step} — {row['status']}, skipping")
        return

    brand = load_brand()

    # Gate 4 — outside send window (skip in demo mode)
    if not settings.demo_fast_sequence and not is_within_window(brand):
        next_run = next_window_open(brand)
        # Also apply preferred send hour if set
        next_run = _apply_preferred_send_hour(next_run, row.get("preferred_send_hour"))
        job_id = f"seq_{sequence_id}_step_{step}"
        _scheduler.add_job(
            _send_followup_job,
            trigger="date",
            run_date=next_run,
            args=[sequence_id, brand_id, step],
            id=job_id,
            replace_existing=True,
        )
        print(f"[scheduler] seq {sequence_id} step {step} — outside window, rescheduled for {next_run.isoformat()}")
        return

    # Gate 5 — daily message cap
    max_per_day = int(brand.get("max_messages_per_day", 2))
    if get_messages_today(sequence_id) >= max_per_day:
        print(f"[scheduler] seq {sequence_id} step {step} — daily cap ({max_per_day}) reached, skipping")
        return

    # Attribution-aware checkout URL: step + sequence ID for funnel tracking
    checkout_url = (
        brand.get("checkout_url", "")
        + f"?utm_source=agent&utm_medium=whatsapp"
        + f"&utm_campaign=recovery_step{step}"
        + f"&ref=d2c_{sequence_id}_{step}"
    )

    # Load strategy + customer profile for context-aware generation
    strategy  = get_strategy_from_sequence(sequence_id)
    phone     = intent.customer_phone or ""
    profile   = get_customer_profile(phone, brand_id) or {}
    chat_hist = get_conversation_history(sequence_id, limit=6)

    if step == 4:
        # Voice call fallback
        if not brand.get("voice_enabled"):
            print(f"[scheduler] seq {sequence_id} step 4 — voice disabled, skipping")
            return
        # DND check — skip if number is on TRAI Do Not Disturb registry
        from app.dnd_check import is_on_dnd
        if is_on_dnd(phone):
            print(f"[scheduler] seq {sequence_id} step 4 — DND registered, skipping voice call")
            return
        script = generate_voice_script(
            intent, brand,
            customer_profile=profile,
            conversation_history=chat_hist,
        )
        result = send_voice(phone, script, sequence_id)
        log_message(sequence_id, 4, script, result["status"], channel="voice")
    else:
        # Session detection: WhatsApp allows free-form only within 24h of a customer reply.
        # Skip this gate in demo mode (messages are stubbed, no real API involved).
        last_reply = get_last_customer_reply_time(sequence_id)
        in_session = (
            last_reply is not None
            and (datetime.now(timezone.utc) - last_reply).total_seconds() < 86400
        )
        if not settings.demo_fast_sequence and not in_session:
            template_cfg = brand.get("whatsapp_templates", {}).get(f"step_{step}")
            if template_cfg:
                from app.whatsapp_sender import send_whatsapp_template
                result = send_whatsapp_template(
                    phone,
                    template_cfg["campaign_name"],
                    [intent.customer_name or "there"],
                    f"followup_step{step}",
                )
                log_message(sequence_id, step, f"[template:{template_cfg['campaign_name']}]",
                            result["status"])
                print(f"[scheduler] seq {sequence_id} step {step} — outside session, sent template: {result['status']}")
                return
            else:
                print(f"[scheduler] seq {sequence_id} step {step} — outside 24h session, no template configured, skipping")
                return

        variant = row.get("variant", "control")
        message = generate_followup_message(
            step, intent, brand, checkout_url,
            variant=variant, strategy=strategy,
            customer_profile=profile,
            recent_history=chat_hist,
        )

        # Guardrail: validate → retry once if needed
        ok, reason = validate(message, brand)
        if not ok:
            message = generate_followup_message(
                step, intent, brand, checkout_url,
                variant=variant, strategy=strategy,
                customer_profile=profile,
                recent_history=chat_hist,
                extra_instruction=f"Avoid these phrases: {reason}",
            )

        message = add_opt_out_footer(message, step)
        result = dispatch(intent, brand, message, event_tag=f"followup_step{step}")
        log_message(sequence_id, step, message, result["status"])

        # Store in conversations so the AI chat agent sees what was sent
        add_conversation_msg(sequence_id, "assistant", f"[step {step}] {message}")

        # Queue for retry if send failed
        if result.get("status") == "error":
            add_retry_item(
                sequence_id, step,
                "whatsapp",
                intent.customer_phone or "",
                message,
                result.get("error", "unknown"),
            )

    print(f"[scheduler] seq {sequence_id} step {step} — {result['status']}")


def _retry_processor_job() -> None:
    """
    Runs every 5 minutes. Picks up pending retry items and re-attempts sending.
    Exponential backoff: 5m → 30m → 2h → dead.
    """
    from app.db import get_pending_retries, mark_retry_success, advance_retry, get_retry_queue_summary
    from app.whatsapp_sender import send_whatsapp

    items = get_pending_retries()
    if not items:
        return

    print(f"[retry] processing {len(items)} pending item(s)")

    newly_dead: list[dict] = []
    for item in items:
        attempts = item["attempts"] + 1
        try:
            result = send_whatsapp(item["phone"], item["message"], "retry")
            if result.get("status") in ("sent", "stubbed"):
                mark_retry_success(item["id"])
                print(f"[retry] item {item['id']} — succeeded on attempt {attempts}")
            else:
                advance_retry(item["id"], attempts)
                if attempts >= 4:
                    newly_dead.append(item)
                print(f"[retry] item {item['id']} — failed attempt {attempts}, will retry later")
        except Exception as e:
            advance_retry(item["id"], attempts)
            if attempts >= 4:
                newly_dead.append(item)
            print(f"[retry] item {item['id']} — exception on attempt {attempts}: {e}")

    # Alert ops when items die permanently
    if newly_dead:
        _alert_dead_retries(newly_dead)


def _expire_check_job(sequence_id: int) -> None:
    """
    Runs 24h after the final sequence step (60s in demo mode).
    If the sequence is still active with no customer reply → record as expired
    so the learning layer can learn from the failure.
    """
    from app.db import get_sequence, set_sequence_status, get_last_customer_reply_time
    from app.learning import record_sequence_outcome

    row = get_sequence(sequence_id)
    if not row:
        return
    if row["status"] != "active":
        # Already resolved (purchased, handed_off, suppressed, in_conversation, etc.)
        return

    last_reply = get_last_customer_reply_time(sequence_id)
    if last_reply is not None:
        # Customer replied at some point — not a clean expiry
        return

    record_sequence_outcome(sequence_id, "expired")
    set_sequence_status(sequence_id, "expired")
    print(f"[scheduler] seq {sequence_id} — expired (no reply after final step)")


def _alert_dead_retries(dead_items: list[dict]) -> None:
    """Send a Sentry event + optional email when retry items exhaust all attempts."""
    try:
        import sentry_sdk
        if sentry_sdk.is_initialized():
            sentry_sdk.capture_message(
                f"[D2C] {len(dead_items)} retry item(s) exhausted — permanent send failure",
                level="error",
                extras={"dead_items": [
                    {"id": i["id"], "phone": i["phone"], "channel": i["channel"]}
                    for i in dead_items
                ]},
            )
    except Exception:
        pass

    from app.config import settings
    if not settings.ops_alert_email or not settings.sendgrid_api_key:
        return
    try:
        import sendgrid
        from sendgrid.helpers.mail import Mail
        body = f"{len(dead_items)} WhatsApp send(s) have permanently failed after 4 attempts:\n\n"
        for i in dead_items:
            body += f"  • item {i['id']} — phone {i['phone']} — {i.get('error_log', '')}\n"
        sendgrid.SendGridAPIClient(api_key=settings.sendgrid_api_key).send(Mail(
            from_email=settings.sendgrid_from_email,
            to_emails=settings.ops_alert_email,
            subject="[D2C Agent] Dead retry queue alert",
            plain_text_content=body,
        ))
    except Exception as e:
        print(f"[retry] failed to send dead-retry alert: {e}")
