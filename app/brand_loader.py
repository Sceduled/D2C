import json
from pathlib import Path

from app.config import settings

_BRAND_JSON = Path(__file__).parent.parent / "brand.json"
_TEMPLATES_JSON = Path(__file__).parent.parent / "whatsapp_templates.json"

_cache: dict | None = None


def load_brand() -> dict:
    """Return the single brand config for this deployment."""
    global _cache
    if _cache is not None:
        return _cache

    brand: dict = {
        "brand_id":               settings.brand_id,
        "brand_name":             settings.brand_name,
        "brand_voice":            settings.brand_voice,
        "advisor_name":           settings.advisor_name,
        "advisor_intro":          settings.advisor_intro,
        "checkout_url":           settings.checkout_url,
        "product_logic":          settings.product_logic,
        "timezone":               settings.timezone,
        "send_window_start":      settings.send_window_start,
        "send_window_end":        settings.send_window_end,
        "max_messages_per_day":   settings.max_messages_per_day,
        "max_conversation_turns": settings.max_conversation_turns,
        "replenishment_delay_days": settings.replenishment_delay_days,
        "consent_required":       settings.consent_required,
        "voice_enabled":          settings.voice_enabled,
        "voice_consent_required": settings.voice_consent_required,
        "human_handoff_email":    settings.human_handoff_email,
        "api_key":                settings.webhook_api_key,
        "language":               "English",
        "product_graph":          {},
        "forbidden_words":        [],
        "whatsapp_templates":     {},
        "ab_test":                {"enabled": False, "variants": ["control"], "weights": [100]},
        "crm":                    {"provider": None},
    }

    if _BRAND_JSON.exists():
        brand.update(json.loads(_BRAND_JSON.read_text(encoding="utf-8")))

    if _TEMPLATES_JSON.exists():
        brand["whatsapp_templates"] = json.loads(_TEMPLATES_JSON.read_text(encoding="utf-8"))

    _cache = brand
    return brand


def invalidate_cache() -> None:
    """Call after modifying brand.json or whatsapp_templates.json at runtime."""
    global _cache
    _cache = None
