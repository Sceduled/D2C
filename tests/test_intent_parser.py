"""Unit tests for intent parsers — Shopify, WooCommerce, generic quiz."""

from app.intent_parser import (
    IntentSignal,
    parse_shopify_cart_abandoned,
    parse_quiz_completed,
    parse_woocommerce_cart_abandoned,
    parse_woocommerce_order_created,
)


# ---------------------------------------------------------------------------
# Shopify cart abandoned
# ---------------------------------------------------------------------------

class TestShopifyCartAbandoned:
    def test_full_payload(self):
        payload = {
            "customer": {
                "first_name": "Priya",
                "phone": "+919876543210",
                "email": "p@x.com",
                "orders_count": 3,
            },
            "line_items": [
                {"title": "DHT Blocker", "variant_title": "30-day", "quantity": 2, "price": "1299.00"},
                {"title": "Scalp Serum", "variant_title": None, "quantity": 1, "price": "899.00"},
            ],
            "currency": "INR",
        }
        signal = parse_shopify_cart_abandoned(payload)
        assert signal.event_type == "cart_abandoned"
        assert signal.customer_name == "Priya"
        assert signal.customer_phone == "+919876543210"
        assert signal.customer_email == "p@x.com"
        assert len(signal.cart_items) == 2
        assert signal.cart_value == 2 * 1299 + 899
        assert signal.is_repeat_customer is True

    def test_phone_falls_back_to_top_level(self):
        signal = parse_shopify_cart_abandoned({
            "customer": {"first_name": "X"},
            "phone": "9876543201",
            "email": "fallback@x.com",
        })
        assert signal.customer_phone == "+919876543201"
        assert signal.customer_email == "fallback@x.com"

    def test_missing_customer(self):
        signal = parse_shopify_cart_abandoned({"line_items": []})
        assert signal.customer_name is None
        assert signal.customer_phone is None
        assert signal.cart_items == []
        assert signal.cart_value == 0
        assert signal.is_repeat_customer is False

    def test_missing_line_items(self):
        signal = parse_shopify_cart_abandoned({"customer": {"first_name": "A"}})
        assert signal.cart_items == []
        assert signal.cart_value == 0

    def test_zero_orders_count_means_first_time(self):
        signal = parse_shopify_cart_abandoned({"customer": {"orders_count": 0}})
        assert signal.is_repeat_customer is False

    def test_default_currency_is_inr(self):
        signal = parse_shopify_cart_abandoned({})
        assert signal.currency == "INR"

    def test_string_price_converted_to_float(self):
        signal = parse_shopify_cart_abandoned({
            "line_items": [{"title": "X", "quantity": 1, "price": "499.50"}]
        })
        assert signal.cart_value == 499.5

    def test_raw_preserved(self):
        payload = {"weird_key": "weird_value"}
        signal = parse_shopify_cart_abandoned(payload)
        assert signal.raw == payload


# ---------------------------------------------------------------------------
# Quiz completed
# ---------------------------------------------------------------------------

class TestQuizCompleted:
    def test_full_payload(self):
        signal = parse_quiz_completed({
            "name": "Anita",
            "phone": "+91222",
            "email": "a@x.com",
            "answers": {"concern": "thinning", "age_band": "25_35"},
        })
        assert signal.event_type == "quiz_completed"
        assert signal.customer_name == "Anita"
        assert signal.quiz_answers["concern"] == "thinning"

    def test_missing_answers_is_empty_dict(self):
        signal = parse_quiz_completed({"name": "X"})
        assert signal.quiz_answers == {}

    def test_empty_payload(self):
        signal = parse_quiz_completed({})
        assert signal.event_type == "quiz_completed"
        assert signal.customer_name is None
        assert signal.cart_items == []


# ---------------------------------------------------------------------------
# WooCommerce cart abandoned
# ---------------------------------------------------------------------------

class TestWooCartAbandoned:
    def test_full_payload(self):
        signal = parse_woocommerce_cart_abandoned({
            "billing": {"first_name": "Raj", "phone": "9876543202", "email": "r@x.com"},
            "line_items": [{"name": "Biotin Gummies", "quantity": 3, "price": "699"}],
            "total": "2097.00",
            "currency": "INR",
        })
        assert signal.customer_name == "Raj"
        assert signal.customer_phone == "+919876543202"
        assert signal.cart_value == 2097.0
        assert signal.cart_items[0]["title"] == "Biotin Gummies"
        assert signal.cart_items[0]["variant"] is None

    def test_missing_billing(self):
        signal = parse_woocommerce_cart_abandoned({"total": "0"})
        assert signal.customer_phone is None
        assert signal.cart_value == 0

    def test_missing_total_defaults_to_zero(self):
        signal = parse_woocommerce_cart_abandoned({})
        assert signal.cart_value == 0


# ---------------------------------------------------------------------------
# WooCommerce order created
# ---------------------------------------------------------------------------

class TestWooOrderCreated:
    def test_returns_phone(self):
        phone = parse_woocommerce_order_created({"billing": {"phone": "9876543203"}})
        assert phone == "+919876543203"

    def test_missing_billing(self):
        assert parse_woocommerce_order_created({}) is None

    def test_missing_phone(self):
        assert parse_woocommerce_order_created({"billing": {}}) is None


# ---------------------------------------------------------------------------
# IntentSignal dataclass invariants
# ---------------------------------------------------------------------------

class TestIntentSignalDataclass:
    def test_default_factories_independent(self):
        a = IntentSignal(event_type="x", customer_name=None,
                         customer_phone=None, customer_email=None)
        b = IntentSignal(event_type="y", customer_name=None,
                         customer_phone=None, customer_email=None)
        a.cart_items.append({"x": 1})
        assert b.cart_items == []
