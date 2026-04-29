"""
Routes a message to the best available channel based on brand config and contact info.

Priority order:
  1. WhatsApp  — if customer_phone is present (always preferred)
  2. Email     — if customer_email is present AND brand has email_fallback_enabled: true
  3. Skip      — if no usable contact
"""

from app.intent_parser import IntentSignal


def dispatch(
    intent: IntentSignal,
    brand: dict,
    message: str,
    event_tag: str = "recovery",
) -> dict:
    if intent.customer_phone:
        from app.channels.whatsapp import WhatsAppChannel
        return WhatsAppChannel().send(intent.customer_phone, message, event_tag)

    if intent.customer_email and brand.get("email_fallback_enabled"):
        from app.channels.email import EmailChannel
        return EmailChannel().send(intent.customer_email, message, event_tag)

    return {"status": "skipped", "reason": "no_contact_available"}
