"""
Reads raw webhook data from Shopify (and quiz platforms) and turns it into a
structured IntentSignal that the message generator can reason about.

Add new event types here as you support more platforms.
"""

from dataclasses import dataclass, field
from typing import Any

from app.phone import normalise as _normalise_phone


@dataclass
class IntentSignal:
    event_type: str               # "cart_abandoned" | "quiz_completed" | "checkout_started"
    customer_name: str | None
    customer_phone: str | None
    customer_email: str | None
    cart_items: list[dict] = field(default_factory=list)
    cart_value: float = 0.0
    currency: str = "INR"
    quiz_answers: dict[str, Any] = field(default_factory=dict)
    is_repeat_customer: bool = False
    raw: dict = field(default_factory=dict)


def parse_shopify_cart_abandoned(payload: dict) -> IntentSignal:
    customer = payload.get("customer") or {}
    line_items = payload.get("line_items") or []

    items = [
        {
            "title": li.get("title"),
            "variant": li.get("variant_title"),
            "quantity": li.get("quantity", 1),
            "price": float(li.get("price", 0)),
        }
        for li in line_items
    ]

    return IntentSignal(
        event_type="cart_abandoned",
        customer_name=customer.get("first_name"),
        customer_phone=_normalise_phone(customer.get("phone") or payload.get("phone")),
        customer_email=customer.get("email") or payload.get("email"),
        cart_items=items,
        cart_value=sum(i["price"] * i["quantity"] for i in items),
        currency=payload.get("currency", "INR"),
        is_repeat_customer=(customer.get("orders_count", 0) > 0),
        raw=payload,
    )


def parse_quiz_completed(payload: dict) -> IntentSignal:
    """
    Generic quiz-completion parser. Most quiz platforms (Typeform, custom Shopify
    apps) post a JSON blob with answers — we normalize it here.
    """
    return IntentSignal(
        event_type="quiz_completed",
        customer_name=payload.get("name"),
        customer_phone=_normalise_phone(payload.get("phone")),
        customer_email=payload.get("email"),
        quiz_answers=payload.get("answers", {}),
        raw=payload,
    )


def parse_woocommerce_cart_abandoned(payload: dict) -> IntentSignal:
    """WooCommerce abandoned cart — payload from WooCommerce webhook or CartFlows plugin."""
    billing = payload.get("billing") or {}
    line_items = payload.get("line_items") or []

    items = [
        {
            "title": li.get("name"),
            "variant": None,
            "quantity": li.get("quantity", 1),
            "price": float(li.get("price", 0)),
        }
        for li in line_items
    ]

    return IntentSignal(
        event_type="cart_abandoned",
        customer_name=billing.get("first_name"),
        customer_phone=_normalise_phone(billing.get("phone")),
        customer_email=billing.get("email"),
        cart_items=items,
        cart_value=float(payload.get("total", 0)),
        currency=payload.get("currency", "INR"),
        raw=payload,
    )


def parse_woocommerce_order_created(payload: dict) -> str | None:
    """Returns normalised customer phone (or None) from a WooCommerce order webhook."""
    billing = payload.get("billing") or {}
    return _normalise_phone(billing.get("phone"))
