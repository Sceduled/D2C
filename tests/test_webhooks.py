"""
Webhook contract tests — all 13 endpoints via FastAPI TestClient.

Endpoints:
  POST /webhooks/{brand_id}/shopify/cart-abandoned        (1)
  POST /webhooks/{brand_id}/shopify/order-created         (2)
  POST /webhooks/{brand_id}/quiz-completed                (3)
  POST /webhooks/{brand_id}/woocommerce/cart-abandoned    (4)
  POST /webhooks/{brand_id}/woocommerce/order-created     (5)
  POST /webhooks/{brand_id}/whatsapp/opted-out            (6)
  POST /webhooks/{brand_id}/whatsapp/message-received     (7 — opt-out)
  POST /webhooks/{brand_id}/whatsapp/message-received     (8 — handoff)
  POST /webhooks/{brand_id}/whatsapp/message-received     (9 — normal reply)
  POST /webhooks/bolna/call-status (ringing/intermediate) (10)
  POST /webhooks/bolna/call-status (completed/answered)   (11)
  POST /webhooks/bolna/call-status (completed/voicemail)  (12)
  GET  /health                                            (13)

All external I/O is stubbed by conftest (WhatsApp, Voice, Groq, scheduler, email).
"""

import json

import pytest

from app import db


# ---------------------------------------------------------------------------
# Minimal payloads
# ---------------------------------------------------------------------------

SHOPIFY_CART = {
    "customer": {"first_name": "Priya", "phone": "+919876543210", "email": "p@x.com"},
    "line_items": [{"title": "DHT Blocker", "quantity": 1, "price": "1299.00", "variant_title": None}],
    "total_price": "1299.00",
    "currency": "INR",
}

SHOPIFY_ORDER = {
    "customer": {"phone": "+919876543210"},
    "billing_address": {"phone": "+919876543210"},
    "total_price": "1299.00",
    "currency": "INR",
    "line_items": [{"title": "DHT Blocker"}],
}

QUIZ_PAYLOAD = {
    "name": "Priya",
    "phone": "+919876543210",
    "email": "p@x.com",
    "answers": {"hair_concern": "thinning"},
}

WOO_CART = {
    "billing": {"first_name": "Raj", "phone": "+91888", "email": "r@x.com"},
    "line_items": [{"name": "DHT Blocker", "quantity": 1, "price": "999", "variation": {}}],
    "total": "999.00",
    "currency": "INR",
}

WOO_ORDER = {
    "billing": {"phone": "+919876543210"},
    "total": "999.00",
    "currency": "INR",
    "line_items": [{"name": "DHT Blocker"}],
}


def _bolna_payload(execution_id: str, status: str, hangup_reason: str = "normal",
                   transcript: str = "", answered_by_voice_mail: bool = False) -> dict:
    """Build a Bolna-formatted webhook payload."""
    payload: dict = {
        "id": execution_id,
        "status": status,
        "transcript": transcript,
        "answered_by_voice_mail": answered_by_voice_mail,
        "telephony_data": {
            "hangup_reason": hangup_reason,
            "hangup_by": "customer",
            "to_number": "+91VOICE",
        },
    }
    return payload


# ---------------------------------------------------------------------------
# Auth helper — brand_loader fixture patches load_brand,
# but we still need the X-Brand-Key header accepted.
# The auth module reads the brand config, so brand_loader does that for us.
# ---------------------------------------------------------------------------

HEADERS = {"X-D2C-Api-Key": "test-key-123"}


# ---------------------------------------------------------------------------
# 1. POST /webhooks/{brand_id}/shopify/cart-abandoned
# ---------------------------------------------------------------------------

class TestShopifyCartAbandoned:
    def test_returns_sequence_id(self, client):
        r = client.post("/webhooks/shopify/cart-abandoned",
                        json=SHOPIFY_CART, headers=HEADERS)
        assert r.status_code == 200
        body = r.json()
        assert "sequence_id" in body
        assert body["intent_event"] == "cart_abandoned"

    def test_idempotency_deduplicates(self, client):
        r1 = client.post("/webhooks/shopify/cart-abandoned",
                         json=SHOPIFY_CART, headers=HEADERS)
        r2 = client.post("/webhooks/shopify/cart-abandoned",
                         json=SHOPIFY_CART, headers=HEADERS)
        assert r1.json()["sequence_id"] == r2.json()["sequence_id"]
        # Second response says deduplicated
        assert r2.json()["send_result"]["status"] == "deduplicated"

    def test_missing_auth_rejected(self, client, monkeypatch):
        from app.config import settings
        monkeypatch.setattr(settings, "webhook_api_key", "required-key")
        r = client.post("/webhooks/shopify/cart-abandoned",
                        json=SHOPIFY_CART)
        assert r.status_code in (401, 403)

    def test_creates_db_sequence(self, client):
        r = client.post("/webhooks/shopify/cart-abandoned",
                        json=SHOPIFY_CART, headers=HEADERS)
        sid = r.json()["sequence_id"]
        seq = db.get_sequence(sid)
        assert seq is not None
        assert seq["phone"] == "+919876543210"

    def test_schedules_followup_jobs(self, client, mock_scheduler):
        client.post("/webhooks/shopify/cart-abandoned",
                    json=SHOPIFY_CART, headers=HEADERS)
        # 4 step jobs + 1 expire check job
        assert len(mock_scheduler.jobs) == 5


# ---------------------------------------------------------------------------
# 2. POST /webhooks/{brand_id}/shopify/order-created
# ---------------------------------------------------------------------------

class TestShopifyOrderCreated:
    def test_suppresses_active_sequence(self, client):
        # First create an active sequence for this phone
        sid = db.create_sequence("brand_a", "+919876543210", "Priya",
                                  "cart_abandoned",
                                  {"event_type": "cart_abandoned", "customer_name": "Priya",
                                   "customer_phone": "+919876543210", "customer_email": None,
                                   "cart_items": [], "cart_value": 0, "currency": "INR",
                                   "quiz_answers": {}, "is_repeat_customer": False, "raw": {}})
        r = client.post("/webhooks/shopify/order-created",
                        json=SHOPIFY_ORDER, headers=HEADERS)
        assert r.status_code == 200
        assert r.json()["suppressed_sequences"] == 1
        assert db.get_sequence(sid)["status"] == "suppressed"

    def test_no_phone_suppresses_zero(self, client):
        payload = {**SHOPIFY_ORDER, "customer": {}, "billing_address": {}}
        r = client.post("/webhooks/shopify/order-created",
                        json=payload, headers=HEADERS)
        assert r.json()["suppressed_sequences"] == 0

    def test_returns_phone(self, client):
        r = client.post("/webhooks/shopify/order-created",
                        json=SHOPIFY_ORDER, headers=HEADERS)
        assert r.json()["phone"] == "+919876543210"


# ---------------------------------------------------------------------------
# 3. POST /webhooks/{brand_id}/quiz-completed
# ---------------------------------------------------------------------------

class TestQuizCompleted:
    def test_returns_sequence_id(self, client):
        r = client.post("/webhooks/quiz-completed",
                        json=QUIZ_PAYLOAD, headers=HEADERS)
        assert r.status_code == 200
        assert "sequence_id" in r.json()

    def test_intent_event_is_quiz(self, client):
        r = client.post("/webhooks/quiz-completed",
                        json=QUIZ_PAYLOAD, headers=HEADERS)
        assert r.json()["intent_event"] == "quiz_completed"


# ---------------------------------------------------------------------------
# 4. POST /webhooks/{brand_id}/woocommerce/cart-abandoned
# ---------------------------------------------------------------------------

class TestWooCommerceCartAbandoned:
    def test_returns_sequence_id(self, client):
        r = client.post("/webhooks/woocommerce/cart-abandoned",
                        json=WOO_CART, headers=HEADERS)
        assert r.status_code == 200
        assert "sequence_id" in r.json()

    def test_missing_auth_rejected(self, client, monkeypatch):
        from app.config import settings
        monkeypatch.setattr(settings, "webhook_api_key", "required-key")
        r = client.post("/webhooks/woocommerce/cart-abandoned",
                        json=WOO_CART)
        assert r.status_code in (401, 403)


# ---------------------------------------------------------------------------
# 5. POST /webhooks/{brand_id}/woocommerce/order-created
# ---------------------------------------------------------------------------

class TestWooCommerceOrderCreated:
    def test_suppresses_sequence(self, client):
        sid = db.create_sequence("brand_a", "+919876543210", "Priya",
                                  "cart_abandoned",
                                  {"event_type": "cart_abandoned", "customer_name": "P",
                                   "customer_phone": "+919876543210", "customer_email": None,
                                   "cart_items": [], "cart_value": 0, "currency": "INR",
                                   "quiz_answers": {}, "is_repeat_customer": False, "raw": {}})
        r = client.post("/webhooks/woocommerce/order-created",
                        json=WOO_ORDER, headers=HEADERS)
        assert r.status_code == 200
        assert r.json()["suppressed_sequences"] == 1

    def test_no_phone_returns_zero(self, client):
        payload = {**WOO_ORDER, "billing": {}}
        r = client.post("/webhooks/woocommerce/order-created",
                        json=payload, headers=HEADERS)
        assert r.json()["suppressed_sequences"] == 0


# ---------------------------------------------------------------------------
# 6. POST /webhooks/{brand_id}/whatsapp/opted-out
# ---------------------------------------------------------------------------

class TestWhatsAppOptedOut:
    def test_blacklists_phone(self, client):
        r = client.post("/webhooks/whatsapp/opted-out",
                        json={"phone": "+91OPTOUT"})
        assert r.status_code == 200
        assert r.json()["blacklisted"] is True
        assert db.is_blacklisted("+91OPTOUT")

    def test_suppresses_sequence(self, client):
        sid = db.create_sequence("brand_a", "+91OPTOUT2", "Joe",
                                  "cart_abandoned",
                                  {"event_type": "cart_abandoned", "customer_name": "Joe",
                                   "customer_phone": "+91OPTOUT2", "customer_email": None,
                                   "cart_items": [], "cart_value": 0, "currency": "INR",
                                   "quiz_answers": {}, "is_repeat_customer": False, "raw": {}})
        client.post("/webhooks/whatsapp/opted-out",
                    json={"phone": "+91OPTOUT2"})
        assert db.get_sequence(sid)["status"] == "suppressed"

    def test_missing_phone_returns_false(self, client):
        r = client.post("/webhooks/whatsapp/opted-out", json={})
        assert r.json()["blacklisted"] is False


# ---------------------------------------------------------------------------
# 7. POST /webhooks/{brand_id}/whatsapp/message-received — opt-out keyword
# ---------------------------------------------------------------------------

class TestWhatsAppMessageOptOut:
    def test_stop_keyword_blacklists(self, client, mock_whatsapp, monkeypatch):
        monkeypatch.setattr("app.main.is_opt_out", lambda text: True)
        r = client.post("/webhooks/whatsapp/message-received",
                        json={"phone": "+91STOP", "message": "STOP"})
        assert r.status_code == 200
        assert r.json()["action"] == "opted_out"
        assert db.is_blacklisted("+91STOP")

    def test_opt_out_sends_confirmation(self, client, mock_whatsapp, monkeypatch):
        monkeypatch.setattr("app.main.is_opt_out", lambda text: True)
        client.post("/webhooks/whatsapp/message-received",
                    json={"phone": "+91OK", "message": "stop"})
        assert any(m["intent_event"] == "opt_out_confirm" for m in mock_whatsapp.items)


# ---------------------------------------------------------------------------
# 8. POST /webhooks/{brand_id}/whatsapp/message-received — handoff
# ---------------------------------------------------------------------------

class TestWhatsAppMessageHandoff:
    def test_handoff_trigger_sets_status(self, client, mock_whatsapp, monkeypatch):
        monkeypatch.setattr("app.main.is_opt_out", lambda text: False)
        monkeypatch.setattr("app.main.needs_handoff", lambda text: True)

        sid = db.create_sequence("brand_a", "+91HAND", "Sam", "cart_abandoned",
                                  {"event_type": "cart_abandoned", "customer_name": "Sam",
                                   "customer_phone": "+91HAND", "customer_email": None,
                                   "cart_items": [], "cart_value": 0, "currency": "INR",
                                   "quiz_answers": {}, "is_repeat_customer": False, "raw": {}})

        r = client.post("/webhooks/whatsapp/message-received",
                        json={"phone": "+91HAND", "message": "I need a refund"})
        assert r.json()["action"] == "handed_off"
        assert db.get_sequence(sid)["status"] == "handed_off"

    def test_handoff_sends_confirmation_whatsapp(self, client, mock_whatsapp, monkeypatch):
        monkeypatch.setattr("app.main.is_opt_out", lambda text: False)
        monkeypatch.setattr("app.main.needs_handoff", lambda text: True)
        db.create_sequence("brand_a", "+91HAND2", "Lee", "cart_abandoned",
                            {"event_type": "cart_abandoned", "customer_name": "Lee",
                             "customer_phone": "+91HAND2", "customer_email": None,
                             "cart_items": [], "cart_value": 0, "currency": "INR",
                             "quiz_answers": {}, "is_repeat_customer": False, "raw": {}})
        client.post("/webhooks/whatsapp/message-received",
                    json={"phone": "+91HAND2", "message": "complain"})
        assert any(m["intent_event"] == "handoff_confirm" for m in mock_whatsapp.items)


# ---------------------------------------------------------------------------
# 9. POST /webhooks/{brand_id}/whatsapp/message-received — normal reply
# ---------------------------------------------------------------------------

class TestWhatsAppMessageNormalReply:
    def _setup_active_seq(self, phone="+91REPLY"):
        return db.create_sequence("brand_a", phone, "Ana", "cart_abandoned",
                                   {"event_type": "cart_abandoned", "customer_name": "Ana",
                                    "customer_phone": phone, "customer_email": None,
                                    "cart_items": [], "cart_value": 0, "currency": "INR",
                                    "quiz_answers": {}, "is_repeat_customer": False, "raw": {}})

    def test_reply_sends_whatsapp(self, client, mock_whatsapp, monkeypatch):
        monkeypatch.setattr("app.main.is_opt_out", lambda text: False)
        monkeypatch.setattr("app.main.needs_handoff", lambda text: False)
        self._setup_active_seq()
        r = client.post("/webhooks/whatsapp/message-received",
                        json={"phone": "+91REPLY", "message": "is this safe?"})
        assert r.status_code == 200
        assert r.json()["action"] == "replied"

    def test_reply_stores_conversation(self, client, mock_whatsapp, monkeypatch):
        monkeypatch.setattr("app.main.is_opt_out", lambda text: False)
        monkeypatch.setattr("app.main.needs_handoff", lambda text: False)
        sid = self._setup_active_seq("+91REPLY2")
        client.post("/webhooks/whatsapp/message-received",
                    json={"phone": "+91REPLY2", "message": "what is the dosage?"})
        history = db.get_conversation_history(sid, limit=50)
        assert any(h["role"] == "customer" for h in history)
        assert any(h["role"] == "assistant" for h in history)

    def test_reply_sets_in_conversation(self, client, mock_whatsapp, monkeypatch):
        monkeypatch.setattr("app.main.is_opt_out", lambda text: False)
        monkeypatch.setattr("app.main.needs_handoff", lambda text: False)
        sid = self._setup_active_seq("+91REPLY3")
        client.post("/webhooks/whatsapp/message-received",
                    json={"phone": "+91REPLY3", "message": "hello"})
        assert db.get_sequence(sid)["status"] == "in_conversation"

    def test_no_active_sequence_returns_no_sequence(self, client, monkeypatch):
        monkeypatch.setattr("app.main.is_opt_out", lambda text: False)
        monkeypatch.setattr("app.main.needs_handoff", lambda text: False)
        r = client.post("/webhooks/whatsapp/message-received",
                        json={"phone": "+91NOBODY", "message": "hi"})
        assert r.json()["action"] == "no_active_sequence"

    def test_returns_turn_count(self, client, mock_whatsapp, monkeypatch):
        monkeypatch.setattr("app.main.is_opt_out", lambda text: False)
        monkeypatch.setattr("app.main.needs_handoff", lambda text: False)
        self._setup_active_seq("+91REPLY4")
        r = client.post("/webhooks/whatsapp/message-received",
                        json={"phone": "+91REPLY4", "message": "interested"})
        assert isinstance(r.json()["turns"], int)

    def test_missing_phone_or_text_ignored(self, client):
        r = client.post("/webhooks/whatsapp/message-received",
                        json={"phone": "+91X", "message": ""})
        assert r.json()["action"] == "ignored"

    def test_hot_lead_detected_in_reply(self, client, mock_whatsapp, monkeypatch):
        monkeypatch.setattr("app.main.is_opt_out", lambda text: False)
        monkeypatch.setattr("app.main.needs_handoff", lambda text: False)
        monkeypatch.setattr("app.main.is_hot_lead", lambda text: True)
        self._setup_active_seq("+91HOT")
        r = client.post("/webhooks/whatsapp/message-received",
                        json={"phone": "+91HOT", "message": "I am ready to buy now"})
        assert r.json()["hot_lead"] is True


# ---------------------------------------------------------------------------
# 10-12. POST /webhooks/bolna/call-status
# ---------------------------------------------------------------------------

class TestBolnaCallStatus:
    def _make_voice_seq(self, execution_id="exec_b1", phone="+91VOICE"):
        sid = db.create_sequence("brand_a", phone, "Raj", "cart_abandoned",
                                  {"event_type": "cart_abandoned", "customer_name": "Raj",
                                   "customer_phone": phone, "customer_email": None,
                                   "cart_items": [], "cart_value": 0, "currency": "INR",
                                   "quiz_answers": {}, "is_repeat_customer": False, "raw": {}})
        db.log_voice_call(sid, execution_id, phone)
        return sid, execution_id

    # 10 — intermediate status (ringing) is acknowledged without action
    def test_intermediate_status_acknowledged(self, client):
        payload = _bolna_payload("exec_ring1", "ringing")
        r = client.post("/webhooks/bolna/call-status", json=payload)
        assert r.status_code == 200
        assert r.json()["action"] == "acknowledged"

    def test_unknown_status_ignored(self, client):
        payload = _bolna_payload("exec_unk1", "some_future_status")
        r = client.post("/webhooks/bolna/call-status", json=payload)
        assert r.status_code == 200
        assert r.json()["action"] == "ignored"

    # 11 — completed (answered by human) → transcript stored
    def test_completed_answered_stores_transcript(self, client, mock_whatsapp, monkeypatch):
        monkeypatch.setattr("app.conversation_agent.is_hot_lead", lambda t: False)
        monkeypatch.setattr("app.conversation_agent.needs_handoff", lambda t: False)

        sid, eid = self._make_voice_seq(execution_id="exec_comp1")
        payload = _bolna_payload(
            eid, "completed",
            hangup_reason="normal",
            transcript="Customer: yes I'm interested\nAgent: Great, let me help",
        )
        r = client.post("/webhooks/bolna/call-status", json=payload)
        assert r.status_code == 200
        assert r.json()["action"] == "transcript_stored"

    def test_completed_unknown_execution_ignored(self, client, mock_whatsapp):
        payload = _bolna_payload("unknown_exec_xyz", "completed")
        r = client.post("/webhooks/bolna/call-status", json=payload)
        assert r.json()["action"] == "ignored"

    # 12 — completed with voicemail flag → WhatsApp fallback
    def test_completed_voicemail_sends_whatsapp(self, client, mock_whatsapp, mock_scheduler):
        sid, eid = self._make_voice_seq(execution_id="exec_vm1")
        payload = _bolna_payload(eid, "completed", answered_by_voice_mail=True)
        r = client.post("/webhooks/bolna/call-status", json=payload)
        assert r.json()["action"] == "voicemail_whatsapp_sent"

    def test_no_answer_schedules_retry(self, client, mock_whatsapp, mock_scheduler):
        sid, eid = self._make_voice_seq(execution_id="exec_na1")
        payload = _bolna_payload(eid, "no-answer")
        r = client.post("/webhooks/bolna/call-status", json=payload)
        assert r.status_code == 200
        assert "retry" in r.json()["action"] or "whatsapp" in r.json()["action"]


# ---------------------------------------------------------------------------
# 13. GET /health
# ---------------------------------------------------------------------------

class TestHealth:
    def test_returns_json(self, client):
        r = client.get("/health")
        assert r.status_code == 200

    def test_has_status_key(self, client):
        body = client.get("/health").json()
        assert "status" in body

    def test_has_checks_dict(self, client):
        body = client.get("/health").json()
        assert isinstance(body.get("checks"), dict)

    def test_sqlite_check_present(self, client):
        body = client.get("/health").json()
        assert "sqlite" in body["checks"]

    def test_retry_queue_key_present(self, client):
        body = client.get("/health").json()
        assert "retry_queue" in body
        assert "pending" in body["retry_queue"]


# ---------------------------------------------------------------------------
# Analytics endpoints (bonus contract tests)
# ---------------------------------------------------------------------------

class TestAnalyticsEndpoints:
    def test_analytics_returns_200(self, client):
        r = client.get("/api/analytics")
        assert r.status_code == 200

    def test_export_csv_content_type(self, client):
        r = client.get("/api/analytics/export.csv")
        assert "text/csv" in r.headers.get("content-type", "")

    def test_retry_queue_api(self, client):
        r = client.get("/api/retry-queue")
        assert r.status_code == 200
        body = r.json()
        assert "pending" in body
        assert "dead" in body
