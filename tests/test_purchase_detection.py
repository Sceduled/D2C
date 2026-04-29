"""
Phase 7 — Purchase Detection Tests (40 tests)

Full flow: cart-abandoned → active sequence → step messages → order webhook →
suppress_by_phone → cancel_sequence → attribution_step → profile update →
strategy_outcomes row.

Groups:
  - TestSuppressByPhone: direct DB function (6)
  - TestShopifyOrderWebhook: HTTP end-to-end (10)
  - TestWooCommerceOrderWebhook: HTTP end-to-end (6)
  - TestAttributionStep: step tracking (5)
  - TestRecordCustomerPurchase: profile/history updates (5)
  - TestPurchaseOutcomeRecording: strategy_outcomes rows (4)
  - TestMultiBrandAndEdgeCases: isolation and edge cases (4)
"""
import json

import app.db as db
from app.db import (
    suppress_by_phone,
    get_sequence,
    get_sequence_by_phone,
    log_message,
    upsert_customer_profile,
    get_customer_profile,
    record_strategy_outcome,
    get_strategy_scores,
    save_strategy_to_sequence,
)
from app.learning import record_sequence_outcome


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

HEADERS = {"X-D2C-Api-Key": "test-key-123"}

_INTENT = {
    "event_type": "cart_abandoned",
    "customer_name": "Priya",
    "customer_phone": "+919900005001",
    "customer_email": "priya@test.com",
    "cart_items": [{"title": "DHT Blocker", "quantity": 1, "price": 1299, "variant": None}],
    "cart_value": 1299.0,
    "currency": "INR",
    "quiz_answers": {},
    "is_repeat_customer": False,
    "raw": {},
}

_STRATEGY = {
    "strategy_type": "discovery",
    "primary_angle": "Gentle nudge",
    "tone": "warm",
    "urgency": "none",
    "language_style": "indian_english",
    "product_focus": [],
    "cross_sell_products": [],
    "what_to_avoid": [],
    "opening_hook_idea": "Hey, you left something",
    "recommended_steps": 3,
    "source": "rules",
}


def _p(n: int) -> str:
    return f"+9198700{n:05d}"


def _make_seq(phone="+919900005001", brand_id="brand_a"):
    return db.create_sequence(brand_id, phone, "Priya", "cart_abandoned", _INTENT)


def _log_step(seq_id, step, status="sent"):
    log_message(seq_id, step, f"Step {step} message", status)


def _shopify_order(client, phone, brand_id="brand_a", line_items=None, total="1299.00"):
    items = line_items or [{"title": "DHT Blocker", "quantity": 1, "price": "1299.00"}]
    return client.post(
        "/webhooks/shopify/order-created",
        headers=HEADERS,
        json={
            "customer": {"phone": phone},
            "line_items": items,
            "total_price": total,
            "currency": "INR",
        },
    )


def _woo_order(client, phone, brand_id="brand_a", line_items=None, total=1299.0):
    items = line_items or [{"name": "DHT Blocker", "quantity": 1, "price": "1299.00"}]
    return client.post(
        "/webhooks/woocommerce/order-created",
        headers=HEADERS,
        json={
            "billing": {"phone": phone},
            "line_items": items,
            "total": total,
            "currency": "INR",
        },
    )


def _cart(client, phone, brand="brand_a"):
    return client.post(
        "/webhooks/shopify/cart-abandoned",
        headers=HEADERS,
        json={
            "customer": {"first_name": "Priya", "phone": phone, "email": "p@test.com"},
            "line_items": [{"title": "DHT Blocker", "quantity": 1, "price": "1299.00"}],
            "total_price": "1299.00",
            "currency": "INR",
        },
    )


# ===========================================================================
# suppress_by_phone — direct DB function
# ===========================================================================

class TestSuppressByPhone:

    def test_suppresses_active_sequence(self):
        phone = _p(50001)
        sid = _make_seq(phone)
        count = suppress_by_phone(phone)
        assert count == 1
        assert get_sequence(sid)["status"] == "suppressed"

    def test_suppresses_in_conversation_sequence(self):
        phone = _p(50002)
        sid = _make_seq(phone)
        db.set_sequence_status(sid, "in_conversation")
        count = suppress_by_phone(phone)
        assert count == 1
        assert get_sequence(sid)["status"] == "suppressed"

    def test_ignores_already_suppressed(self):
        phone = _p(50003)
        sid = _make_seq(phone)
        suppress_by_phone(phone)           # first call
        count = suppress_by_phone(phone)   # second call — already suppressed
        assert count == 0

    def test_ignores_handed_off_sequence(self):
        phone = _p(50004)
        sid = _make_seq(phone)
        db.set_sequence_status(sid, "handed_off")
        count = suppress_by_phone(phone)
        assert count == 0

    def test_multiple_active_sequences_all_suppressed(self):
        phone = _p(50005)
        sid1 = _make_seq(phone)
        sid2 = _make_seq(phone)
        count = suppress_by_phone(phone)
        assert count == 2
        assert get_sequence(sid1)["status"] == "suppressed"
        assert get_sequence(sid2)["status"] == "suppressed"

    def test_unknown_phone_returns_zero(self):
        count = suppress_by_phone("+919900000000")
        assert count == 0


# ===========================================================================
# Shopify order webhook — HTTP end-to-end
# ===========================================================================

class TestShopifyOrderWebhook:

    def test_happy_path_returns_suppressed_count(self, client):
        phone = _p(51001)
        _cart(client, phone)
        r = _shopify_order(client, phone)
        assert r.status_code == 200
        assert r.json()["suppressed_sequences"] == 1

    def test_response_contains_phone(self, client):
        phone = _p(51002)
        _cart(client, phone)
        r = _shopify_order(client, phone)
        assert r.json()["phone"] is not None

    def test_sequence_status_becomes_suppressed(self, client):
        phone = _p(51003)
        _cart(client, phone)
        seq_before = get_sequence_by_phone(phone)
        sid = seq_before["id"]
        _shopify_order(client, phone)
        assert get_sequence(sid)["status"] == "suppressed"

    def test_no_active_sequence_returns_zero(self, client):
        phone = _p(51004)
        r = _shopify_order(client, phone)
        assert r.status_code == 200
        assert r.json()["suppressed_sequences"] == 0

    def test_record_sequence_outcome_writes_purchase_row(self, client):
        phone = _p(51005)
        _cart(client, phone)
        seq = get_sequence_by_phone(phone)
        save_strategy_to_sequence(seq["id"], _STRATEGY)
        _shopify_order(client, phone)
        scores = get_strategy_scores("brand_a")
        discovery = next((s for s in scores if s["strategy_type"] == "discovery"), None)
        assert discovery is not None
        assert discovery["conversions"] >= 1

    def test_scheduler_jobs_cancelled_after_order(self, client, mock_scheduler):
        phone = _p(51006)
        _cart(client, phone)
        seq = get_sequence_by_phone(phone)
        sid = seq["id"]
        # Jobs should have been scheduled for this sequence
        _shopify_order(client, phone)
        # All step jobs must be gone
        assert mock_scheduler.get_job(f"seq_{sid}_step_1") is None
        assert mock_scheduler.get_job(f"seq_{sid}_step_2") is None

    def test_no_phone_in_payload_no_crash(self, client):
        r = client.post(
            "/webhooks/shopify/order-created",
            headers=HEADERS,
            json={"line_items": [], "total_price": "0", "currency": "INR"},
        )
        assert r.status_code == 200
        assert r.json()["suppressed_sequences"] == 0

    def test_phone_from_billing_address_fallback(self, client):
        phone = _p(51008)
        _cart(client, phone)
        # Payload: no customer.phone, but billing_address.phone present
        r = client.post(
            "/webhooks/shopify/order-created",
            headers=HEADERS,
            json={
                "customer": {},
                "billing_address": {"phone": phone},
                "line_items": [{"title": "DHT Blocker"}],
                "total_price": "1299.00",
                "currency": "INR",
            },
        )
        assert r.status_code == 200
        assert r.json()["suppressed_sequences"] == 1

    def test_profile_purchase_count_incremented(self, client):
        phone = _p(51009)
        _cart(client, phone)
        upsert_customer_profile(phone, "brand_a")
        _shopify_order(client, phone, line_items=[{"title": "DHT Blocker", "quantity": 1, "price": "1299.00"}], total="1299.00")
        profile = get_customer_profile(phone, "brand_a")
        assert profile["purchase_count"] >= 1

    def test_profile_product_history_updated(self, client):
        phone = _p(51010)
        _cart(client, phone)
        upsert_customer_profile(phone, "brand_a")
        _shopify_order(client, phone, line_items=[{"title": "DHT Blocker", "quantity": 1, "price": "1299.00"}])
        profile = get_customer_profile(phone, "brand_a")
        assert "DHT Blocker" in profile["product_history"]


# ===========================================================================
# WooCommerce order webhook — HTTP end-to-end
# ===========================================================================

class TestWooCommerceOrderWebhook:

    def test_happy_path_returns_suppressed_count(self, client):
        phone = _p(52001)
        _cart(client, phone)
        r = _woo_order(client, phone)
        assert r.status_code == 200
        assert r.json()["suppressed_sequences"] == 1

    def test_sequence_status_becomes_suppressed(self, client):
        phone = _p(52002)
        _cart(client, phone)
        seq = get_sequence_by_phone(phone)
        sid = seq["id"]
        _woo_order(client, phone)
        assert get_sequence(sid)["status"] == "suppressed"

    def test_no_active_sequence_returns_zero(self, client):
        phone = _p(52003)
        r = _woo_order(client, phone)
        assert r.json()["suppressed_sequences"] == 0

    def test_record_sequence_outcome_writes_purchase_row(self, client):
        phone = _p(52004)
        _cart(client, phone)
        seq = get_sequence_by_phone(phone)
        save_strategy_to_sequence(seq["id"], _STRATEGY)
        _woo_order(client, phone)
        scores = get_strategy_scores("brand_a")
        discovery = next((s for s in scores if s["strategy_type"] == "discovery"), None)
        assert discovery is not None and discovery["conversions"] >= 1

    def test_scheduler_jobs_cancelled(self, client, mock_scheduler):
        phone = _p(52005)
        _cart(client, phone)
        seq = get_sequence_by_phone(phone)
        sid = seq["id"]
        _woo_order(client, phone)
        assert mock_scheduler.get_job(f"seq_{sid}_step_1") is None
        assert mock_scheduler.get_job(f"seq_{sid}_step_2") is None

    def test_profile_purchase_count_incremented(self, client):
        phone = _p(52006)
        _cart(client, phone)
        upsert_customer_profile(phone, "brand_a")
        _woo_order(client, phone, line_items=[{"name": "Scalp Serum"}], total=899.0)
        profile = get_customer_profile(phone, "brand_a")
        assert profile["purchase_count"] >= 1


# ===========================================================================
# Attribution step — which step converted the customer
# ===========================================================================

class TestAttributionStep:

    def test_no_messages_sent_attribution_is_none(self):
        phone = _p(53001)
        sid = _make_seq(phone)
        suppress_by_phone(phone)
        assert get_sequence(sid)["attribution_step"] is None

    def test_one_message_sent_attribution_is_step_1(self):
        phone = _p(53002)
        sid = _make_seq(phone)
        _log_step(sid, 1, "sent")
        suppress_by_phone(phone)
        assert get_sequence(sid)["attribution_step"] == 1

    def test_three_messages_sent_attribution_is_last_step(self):
        phone = _p(53003)
        sid = _make_seq(phone)
        _log_step(sid, 1, "sent")
        _log_step(sid, 2, "sent")
        _log_step(sid, 3, "sent")
        suppress_by_phone(phone)
        assert get_sequence(sid)["attribution_step"] == 3

    def test_failed_message_not_counted_as_attribution(self):
        phone = _p(53004)
        sid = _make_seq(phone)
        _log_step(sid, 1, "sent")
        _log_step(sid, 2, "failed")
        suppress_by_phone(phone)
        # Last sent/stubbed is step 1, not step 2 (failed)
        assert get_sequence(sid)["attribution_step"] == 1

    def test_attribution_step_passed_to_strategy_outcome(self):
        phone = _p(53005)
        sid = _make_seq(phone)
        save_strategy_to_sequence(sid, _STRATEGY)
        _log_step(sid, 1, "sent")
        _log_step(sid, 2, "sent")
        suppress_by_phone(phone)
        record_sequence_outcome(sid, "purchase")
        with db._conn() as conn:
            row = conn.execute(
                "SELECT attribution_step FROM strategy_outcomes WHERE sequence_id=?", (sid,)
            ).fetchone()
        assert row["attribution_step"] == 2


# ===========================================================================
# record_customer_purchase — profile/history updates
# ===========================================================================

class TestRecordCustomerPurchase:

    def test_purchase_count_starts_at_zero_then_increments(self):
        phone = _p(54001)
        upsert_customer_profile(phone, "brand_a")
        profile_before = get_customer_profile(phone, "brand_a")
        assert profile_before["purchase_count"] == 0
        db.record_customer_purchase(phone, "brand_a", 1299.0, ["DHT Blocker"])
        profile_after = get_customer_profile(phone, "brand_a")
        assert profile_after["purchase_count"] == 1

    def test_total_spent_accumulated(self):
        phone = _p(54002)
        upsert_customer_profile(phone, "brand_a")
        db.record_customer_purchase(phone, "brand_a", 1299.0, [])
        db.record_customer_purchase(phone, "brand_a", 899.0, [])
        profile = get_customer_profile(phone, "brand_a")
        assert abs(profile["total_spent"] - 2198.0) < 0.01

    def test_product_history_appended(self):
        phone = _p(54003)
        upsert_customer_profile(phone, "brand_a")
        db.record_customer_purchase(phone, "brand_a", 1299.0, ["DHT Blocker"])
        db.record_customer_purchase(phone, "brand_a", 899.0, ["Scalp Serum"])
        profile = get_customer_profile(phone, "brand_a")
        assert "DHT Blocker" in profile["product_history"]
        assert "Scalp Serum" in profile["product_history"]

    def test_product_history_capped_at_50(self):
        phone = _p(54004)
        upsert_customer_profile(phone, "brand_a")
        for i in range(55):
            db.record_customer_purchase(phone, "brand_a", 100.0, [f"Product {i}"])
        profile = get_customer_profile(phone, "brand_a")
        assert len(profile["product_history"]) <= 50

    def test_second_purchase_cumulative(self):
        phone = _p(54005)
        upsert_customer_profile(phone, "brand_a")
        db.record_customer_purchase(phone, "brand_a", 1299.0, ["DHT Blocker"])
        db.record_customer_purchase(phone, "brand_a", 1299.0, ["DHT Blocker"])
        profile = get_customer_profile(phone, "brand_a")
        assert profile["purchase_count"] == 2
        assert abs(profile["total_spent"] - 2598.0) < 0.01


# ===========================================================================
# Purchase vs opt-out vs engaged — outcome rows
# ===========================================================================

class TestPurchaseOutcomeRecording:

    def test_purchase_outcome_stored_correctly(self):
        sid = _make_seq(_p(55001))
        save_strategy_to_sequence(sid, _STRATEGY)
        record_sequence_outcome(sid, "purchase")
        with db._conn() as conn:
            row = conn.execute(
                "SELECT outcome FROM strategy_outcomes WHERE sequence_id=?", (sid,)
            ).fetchone()
        assert row["outcome"] == "purchase"

    def test_opted_out_outcome_stored_correctly(self):
        sid = _make_seq(_p(55002))
        save_strategy_to_sequence(sid, _STRATEGY)
        record_sequence_outcome(sid, "opted_out")
        with db._conn() as conn:
            row = conn.execute(
                "SELECT outcome FROM strategy_outcomes WHERE sequence_id=?", (sid,)
            ).fetchone()
        assert row["outcome"] == "opted_out"

    def test_engaged_outcome_stored_correctly(self):
        sid = _make_seq(_p(55003))
        save_strategy_to_sequence(sid, _STRATEGY)
        record_sequence_outcome(sid, "engaged")
        with db._conn() as conn:
            row = conn.execute(
                "SELECT outcome FROM strategy_outcomes WHERE sequence_id=?", (sid,)
            ).fetchone()
        assert row["outcome"] == "engaged"

    def test_no_strategy_stored_unknown_strategy_type(self):
        # No save_strategy_to_sequence call — strategy_json is NULL
        sid = _make_seq(_p(55004))
        record_sequence_outcome(sid, "purchase")
        with db._conn() as conn:
            row = conn.execute(
                "SELECT strategy_type FROM strategy_outcomes WHERE sequence_id=?", (sid,)
            ).fetchone()
        assert row["strategy_type"] == "unknown"


# ===========================================================================
# Multi-brand isolation and edge cases
# ===========================================================================

class TestMultiBrandAndEdgeCases:

    def test_order_for_one_phone_does_not_suppress_other_phone(self, client):
        phone_a = _p(56001)
        phone_b = _p(56002)
        _cart(client, phone_a)
        _cart(client, phone_b)
        seq_b = get_sequence_by_phone(phone_b)
        _shopify_order(client, phone_a)
        # phone_b's sequence should still be active
        assert get_sequence_by_phone(phone_b) is not None
        assert get_sequence(seq_b["id"])["status"] == "active"

    def test_blacklisted_phone_order_still_works(self, client):
        phone = _p(56003)
        _cart(client, phone)
        db.add_to_blacklist(phone, "opted_out")
        r = _shopify_order(client, phone)
        assert r.status_code == 200
        assert r.json()["suppressed_sequences"] == 1

    def test_woo_order_no_billing_phone_no_crash(self, client):
        r = client.post(
            "/webhooks/woocommerce/order-created",
            headers=HEADERS,
            json={"billing": {}, "line_items": [], "total": 0, "currency": "INR"},
        )
        assert r.status_code == 200
        assert r.json()["suppressed_sequences"] == 0

    def test_double_order_webhook_idempotent(self, client):
        phone = _p(56004)
        _cart(client, phone)
        _shopify_order(client, phone)  # first order
        r2 = _shopify_order(client, phone)  # duplicate webhook
        assert r2.status_code == 200
        # Second call finds no active sequences — returns 0
        assert r2.json()["suppressed_sequences"] == 0
