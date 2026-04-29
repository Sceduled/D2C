"""
CRM dispatcher — loads the correct adapter from brand config and fires events.

Usage (from any webhook handler):
    from app.crm.dispatcher import push_crm_event
    push_crm_event(brand, "sequence_started", {
        "phone": "+919876543210",
        "name": "Priya",
        "email": None,
        "brand_id": brand_id,
        "brand_name": brand.get("brand_name"),
        "cart_value": 2999,
        "currency": "INR",
        "intent_event": "cart_abandoned",
        "sequence_id": 42,
    })

All errors are swallowed — CRM sync is non-critical.
"""

from app.crm.base import BaseCRM


def _load_adapter(brand_config: dict) -> BaseCRM | None:
    crm_cfg = brand_config.get("crm")
    if not crm_cfg:
        return None
    provider = crm_cfg.get("provider")
    if not provider:
        return None

    if provider == "hubspot":
        from app.crm.hubspot import HubSpotCRM
        return HubSpotCRM(crm_cfg)

    if provider == "zoho":
        from app.crm.zoho import ZohoCRM
        return ZohoCRM(crm_cfg)

    if provider == "webhook":
        from app.crm.generic_webhook import GenericWebhookCRM
        return GenericWebhookCRM(crm_cfg)

    return None


def push_crm_event(brand_config: dict, event_type: str, payload: dict) -> None:
    adapter = _load_adapter(brand_config)
    if not adapter:
        return
    try:
        adapter.push_event(event_type, payload)
    except Exception:
        pass  # non-critical; CRM errors must never break the main flow
