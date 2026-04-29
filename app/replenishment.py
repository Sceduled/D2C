"""
Replenishment loop — turns one-time buyers into repeat customers.

When a sequence is suppressed (purchase confirmed), this module schedules
a D+45 (configurable) WhatsApp reorder nudge. It uses a different tone
than cart recovery: the customer already trusts the brand — this is a
warm check-in from a friend who remembers them.

Flow:
  suppress_by_phone() called → schedule_replenishment() called
  → APScheduler fires _send_replenishment_job() at D+45
  → Groq generates warm reorder message
  → Message sent via WhatsApp
  → New sequence row created with intent_event = 'replenishment'
"""

from app.llm import chat


_REPLENISHMENT_SYSTEM = """You are writing a WhatsApp reorder reminder for an existing customer of a D2C brand.

CONTEXT
This customer bought the product ~45 days ago. They're likely midway through or finishing their supply. This is NOT a sales pitch to a stranger — this is a warm check-in from a brand they already chose.

TONE
- Personal and warm. Like a friend checking in, not a brand pushing a sale.
- One sentence of genuine interest in their experience. Not generic — tie it to what they bought.
- One observation about where they likely are in their journey (e.g., "if you started around the time you ordered, you're about 6 weeks in now").
- One easy, low-friction path to reorder if they're ready — no urgency, no pressure.

FORMAT
- 3 short paragraphs max. WhatsApp, not email.
- No exclamation marks.
- No "Limited time offer" or urgency tricks — they're an existing customer, not a lead.
- No bullet points. Prose only.
- Output the message body only. No preamble."""


def generate_replenishment_message(
    name: str | None,
    brand: dict,
    original_intent: dict,
) -> str:
    """
    Generate a D+45 reorder nudge message.
    original_intent: the intent_dict from the original suppressed sequence.
    """
    lang = brand.get("language", "English")

    cart_items = original_intent.get("cart_items") or []
    items_str = (
        ", ".join(i.get("title", "your product") for i in cart_items)
        if cart_items
        else "your order"
    )
    quiz_answers = original_intent.get("quiz_answers") or {}
    concern = quiz_answers.get("concern", "")

    user_prompt = f"""Brand: {brand['brand_name']}
Brand voice: {brand.get('brand_voice', '')}
Product knowledge: {brand.get('product_logic', '')}

Customer name: {name or 'there'}
What they bought: {items_str}
Original concern: {concern or 'not specified'}
Days since purchase: ~45

Checkout link for reorder: {brand.get('checkout_url', '')}

Respond in {lang}.
Write the reorder check-in message now."""

    try:
        return chat("fast", _REPLENISHMENT_SYSTEM, user_prompt, max_tokens=350)
    except Exception:
        product = items_str
        return (
            f"It's been about 6 weeks since you started with {product}. "
            f"Hope you're seeing some changes — that's usually when the early signs show up. "
            f"If you're running low and want to keep the momentum going, "
            f"here's the link whenever you're ready: {brand.get('checkout_url', '')}"
        )


def schedule_replenishment(sequence_id: int, brand_id: str, delay_days: int = 45) -> None:
    """Schedule a replenishment message job via APScheduler."""
    from datetime import datetime, timedelta, timezone
    from app.scheduler import _scheduler

    run_at = datetime.now(timezone.utc) + timedelta(days=delay_days)
    job_id = f"replenishment_{sequence_id}"

    _scheduler.add_job(
        _send_replenishment_job,
        trigger="date",
        run_date=run_at,
        args=[sequence_id, brand_id],
        id=job_id,
        replace_existing=True,
    )
    print(f"[replenishment] seq {sequence_id} — reorder message scheduled for {run_at.date()}")


def _send_replenishment_job(sequence_id: int, brand_id: str) -> None:
    """APScheduler job: generate + send replenishment message, create new sequence row."""
    import json
    import dataclasses
    from app.brand_loader import load_brand
    from app.db import (
        get_sequence, is_blacklisted, create_sequence, log_message,
        mark_replenishment_scheduled,
    )
    from app.whatsapp_sender import send_whatsapp
    from app.intent_parser import IntentSignal

    original = get_sequence(sequence_id)
    if not original:
        return

    intent_dict = json.loads(original["intent_json"])
    phone = original.get("phone")
    name  = original.get("name")

    if not phone or is_blacklisted(phone):
        print(f"[replenishment] seq {sequence_id} — skipped (no phone or blacklisted)")
        return

    brand = load_brand()
    message = generate_replenishment_message(name, brand, intent_dict)

    # Build a minimal IntentSignal for the new replenishment sequence
    intent = IntentSignal(
        event_type="replenishment",
        customer_phone=phone,
        customer_name=name,
        customer_email=intent_dict.get("customer_email"),
        cart_items=intent_dict.get("cart_items") or [],
        cart_value=intent_dict.get("cart_value") or 0,
        currency=intent_dict.get("currency", "INR"),
        quiz_answers=intent_dict.get("quiz_answers") or {},
        is_repeat_customer=True,
    )

    result = send_whatsapp(phone, message, "replenishment")
    new_seq_id = create_sequence(
        brand_id, phone, name,
        "replenishment", dataclasses.asdict(intent),
    )
    log_message(new_seq_id, 0, message, result["status"])
    mark_replenishment_scheduled(sequence_id)

    print(f"[replenishment] seq {sequence_id} → new seq {new_seq_id} — {result['status']}")
