"""
End-to-end flow tests.

These tests exercise the full happy-path and key failure-path cycles
entirely through the FastAPI TestClient, to verify that the sub-systems
(intake → scheduler jobs → conversation engine → recovery events) work
together correctly.

All external I/O remains stubbed by conftest.
"""

import json

import pytest

from app import db


# ---------------------------------------------------------------------------
# Reusable helpers
# ---------------------------------------------------------------------------

HEADERS = {"X-D2C-Api-Key": "test-key-123"}

_INTENT_DICT = {
    "event_type": "cart_abandoned",
    "customer_name": "Priya",
    "customer_phone": "+919900000001",
    "customer_email": "p@e2e.com",
    "cart_items": [{"title": "DHT Blocker", "quantity": 1, "price": 1299, "variant": None}],
    "cart_value": 1299.0,
    "currency": "INR",
    "quiz_answers": {},
    "is_repeat_customer": False,
    "raw": {},
}

SHOPIFY_CART = {
    "customer": {"first_name": "Priya", "phone": "+919900000001", "email": "p@e2e.com"},
    "line_items": [{"title": "DHT Blocker", "quantity": 1, "price": "1299.00", "variant_title": None}],
    "total_price": "1299.00",
    "currency": "INR",
}


def _post_cart(client, phone="+919900000001", brand="brand_a"):
    payload = {
        "customer": {"first_name": "Priya", "phone": phone, "email": "p@e2e.com"},
        "line_items": [{"title": "DHT Blocker", "quantity": 1, "price": "1299.00", "variant_title": None}],
        "total_price": "1299.00",
        "currency": "INR",
    }
    return client.post("/webhooks/shopify/cart-abandoned",
                       json=payload, headers=HEADERS)


def _post_msg(client, phone, text, brand="brand_a"):
    return client.post("/webhooks/whatsapp/message-received",
                       json={"phone": phone, "message": text})


# ---------------------------------------------------------------------------
# E2E 1 — Cart abandoned → initial WhatsApp sent → sequence created
# ---------------------------------------------------------------------------

class TestCartAbandonedIntake:
    def test_full_intake_flow(self, client, mock_whatsapp, mock_scheduler):
        r = _post_cart(client)
        assert r.status_code == 200
        body = r.json()

        # Sequence created
        sid = body["sequence_id"]
        seq = db.get_sequence(sid)
        assert seq is not None
        assert seq["phone"] == "+919900000001"
        assert seq["status"] == "active"

        # Initial WhatsApp sent
        assert len(mock_whatsapp.items) == 1
        assert mock_whatsapp.items[0]["phone"] == "+919900000001"

        # 4 followup jobs + 1 expire check
        assert len(mock_scheduler.jobs) == 5

        # Message logged
        assert db.get_messages_today(sid) == 1

    def test_customer_profile_created(self, client, mock_whatsapp, mock_scheduler):
        _post_cart(client, phone="+919900000002")
        prof = db.get_customer_profile("+919900000002", "brand_a")
        assert prof is not None
        assert prof["total_sessions"] == 1

    def test_strategy_saved_to_sequence(self, client, mock_whatsapp, mock_scheduler):
        r = _post_cart(client, phone="+91STRAT")
        sid = r.json()["sequence_id"]
        strategy = db.get_strategy_from_sequence(sid)
        assert strategy is not None  # strategist ran and returned something


# ---------------------------------------------------------------------------
# E2E 2 — Follow-up steps fired through mock scheduler
# ---------------------------------------------------------------------------

class TestFollowupStepsFired:
    def test_step1_through_step3_sends_whatsapp(self, client, mock_whatsapp, mock_scheduler, monkeypatch):
        from app.config import settings
        monkeypatch.setattr(settings, "demo_fast_sequence", True)

        r = _post_cart(client, phone="+919900000004")
        sid = r.json()["sequence_id"]

        sent = []
        monkeypatch.setattr("app.channel_dispatcher.dispatch",
                            lambda *a, **kw: sent.append(True) or {"status": "stubbed"})

        from app.scheduler import _send_followup_job
        for step in [1, 2, 3]:
            # Clear daily message log between steps so daily cap doesn't block
            with db._conn() as conn:
                conn.execute("DELETE FROM messages_sent WHERE sequence_id=?", (sid,))
                conn.commit()
            _send_followup_job(sid, "brand_a", step)

        # Each step fired its dispatch
        assert len(sent) == 3
        # Each step logged (1 per step after clearing)
        assert db.get_messages_today(sid) == 1

    def test_step4_sends_voice(self, client, mock_whatsapp, mock_voice, mock_scheduler, monkeypatch):
        from app.config import settings
        monkeypatch.setattr(settings, "demo_fast_sequence", True)

        r = _post_cart(client, phone="+919900000005")
        sid = r.json()["sequence_id"]

        from app.scheduler import _send_followup_job
        _send_followup_job(sid, "brand_a", 4)
        assert len(mock_voice.calls) == 1
        assert mock_voice.calls[0]["phone"] == "+919900000005"


# ---------------------------------------------------------------------------
# E2E 3 — Conversation loop
# ---------------------------------------------------------------------------

class TestConversationLoop:
    def test_customer_reply_generates_ai_response(self, client, mock_whatsapp, mock_scheduler, monkeypatch):
        monkeypatch.setattr("app.main.is_opt_out", lambda t: False)
        monkeypatch.setattr("app.main.needs_handoff", lambda t: False)

        _post_cart(client, phone="+919900000006")
        mock_whatsapp.clear()

        r = _post_msg(client, "+919900000006", "is the product safe?")
        assert r.status_code == 200
        assert r.json()["action"] == "replied"

        # AI reply sent via mocked WhatsApp
        assert len(mock_whatsapp.items) == 1

    def test_conversation_history_grows_per_turn(self, client, mock_whatsapp, mock_scheduler, monkeypatch):
        monkeypatch.setattr("app.main.is_opt_out", lambda t: False)
        monkeypatch.setattr("app.main.needs_handoff", lambda t: False)

        r = _post_cart(client, phone="+919900000007")
        sid = r.json()["sequence_id"]
        mock_whatsapp.clear()

        _post_msg(client, "+919900000007", "first question")
        _post_msg(client, "+919900000007", "second question")

        history = db.get_conversation_history(sid, limit=50)
        customer_turns = [h for h in history if h["role"] == "customer"]
        assert len(customer_turns) == 2

    def test_sends_time_memory_set(self, client, mock_whatsapp, mock_scheduler, monkeypatch):
        monkeypatch.setattr("app.main.is_opt_out", lambda t: False)
        monkeypatch.setattr("app.main.needs_handoff", lambda t: False)

        r = _post_cart(client, phone="+919900000008")
        sid = r.json()["sequence_id"]
        _post_msg(client, "+919900000008", "hi")
        seq = db.get_sequence(sid)
        assert seq["preferred_send_hour"] is not None


# ---------------------------------------------------------------------------
# E2E 4 — Opt-out flow
# ---------------------------------------------------------------------------

class TestOptOutFlow:
    def test_stop_keyword_blacklists_and_suppresses(self, client, mock_whatsapp, mock_scheduler, monkeypatch):
        monkeypatch.setattr("app.main.is_opt_out", lambda t: True)

        r = _post_cart(client, phone="+919900000009")
        sid = r.json()["sequence_id"]
        mock_whatsapp.clear()

        _post_msg(client, "+919900000009", "STOP")

        assert db.is_blacklisted("+919900000009")
        assert db.get_sequence(sid)["status"] == "suppressed"
        # Opt-out confirmation was sent
        assert any(m["intent_event"] == "opt_out_confirm" for m in mock_whatsapp.items)


# ---------------------------------------------------------------------------
# E2E 5 — Purchase recovery (order-created suppresses sequence)
# ---------------------------------------------------------------------------

class TestPurchaseRecovery:
    def test_order_created_suppresses_active_sequence(self, client, mock_whatsapp, mock_scheduler):
        r = _post_cart(client, phone="+919900000010")
        sid = r.json()["sequence_id"]

        order_payload = {
            "customer": {"phone": "+919900000010"},
            "billing_address": {"phone": "+919900000010"},
            "total_price": "1299.00",
            "currency": "INR",
            "line_items": [{"title": "DHT Blocker"}],
        }
        r2 = client.post("/webhooks/shopify/order-created",
                         json=order_payload, headers=HEADERS)
        assert r2.json()["suppressed_sequences"] == 1

        seq = db.get_sequence(sid)
        assert seq["status"] == "suppressed"

    def test_attribution_step_recorded_after_suppression(self, client, mock_whatsapp, mock_scheduler):
        r = _post_cart(client, phone="+919900000011")
        sid = r.json()["sequence_id"]
        # Step 0 message was logged during intake
        # Suppress via opt-out webhook
        client.post("/webhooks/whatsapp/opted-out", json={"phone": "+919900000011"})
        seq = db.get_sequence(sid)
        assert seq["attribution_step"] == 0  # step of last sent message


# ---------------------------------------------------------------------------
# E2E 6 — Bolna voice call full cycle
# ---------------------------------------------------------------------------

class TestBolnaVoiceFullCycle:
    def test_voice_call_completed_stores_transcript(self, client, mock_whatsapp, mock_voice,
                                                     mock_scheduler, monkeypatch):
        monkeypatch.setattr("app.conversation_agent.is_hot_lead", lambda t: False)
        monkeypatch.setattr("app.conversation_agent.needs_handoff", lambda t: False)

        # Set up sequence + voice call mapping
        sid = db.create_sequence("brand_a", "+91VOICE2", "Dan", "cart_abandoned",
                                  _INTENT_DICT | {"customer_phone": "+91VOICE2"})
        execution_id = "e2e_bolna_1"
        db.log_voice_call(sid, execution_id, "+91VOICE2")

        # Bolna sends single 'completed' event with full payload
        r = client.post("/webhooks/bolna/call-status", json={
            "id": execution_id,
            "status": "completed",
            "transcript": "Customer: I want to buy the product.\nAgent: Great, let me help.",
            "answered_by_voice_mail": False,
            "telephony_data": {
                "hangup_reason": "normal",
                "hangup_by": "customer",
                "to_number": "+91VOICE2",
            },
        })
        assert r.json()["action"] == "transcript_stored"
        call = db.get_voice_call(execution_id)
        assert "I want to buy the product" in (call["transcript"] or "")
        assert call["status"] == "answered"

    def test_voice_call_voicemail_sends_whatsapp(self, client, mock_whatsapp, mock_voice,
                                                  mock_scheduler):
        sid = db.create_sequence("brand_a", "+91VM_E2E", "Kim", "cart_abandoned",
                                  _INTENT_DICT | {"customer_phone": "+91VM_E2E"})
        execution_id = "e2e_vm_1"
        db.log_voice_call(sid, execution_id, "+91VM_E2E")

        mock_whatsapp.clear()
        r = client.post("/webhooks/bolna/call-status", json={
            "id": execution_id,
            "status": "completed",
            "answered_by_voice_mail": True,
            "transcript": "",
            "telephony_data": {"hangup_reason": "voicemail", "to_number": "+91VM_E2E"},
        })
        assert r.json()["action"] == "voicemail_whatsapp_sent"
        assert any(m["phone"] == "+91VM_E2E" for m in mock_whatsapp.items)

    def test_voice_call_no_answer_then_whatsapp_fallback(self, client, mock_whatsapp,
                                                          mock_voice, mock_scheduler):
        sid = db.create_sequence("brand_a", "+91NA_E2E", "Kim", "cart_abandoned",
                                  _INTENT_DICT | {"customer_phone": "+91NA_E2E"})
        execution_id = "e2e_na_1"
        db.log_voice_call(sid, execution_id, "+91NA_E2E")

        # Exhaust retries by bumping attempts to max
        db.increment_voice_call_attempts(sid)
        db.increment_voice_call_attempts(sid)  # now 3 = _MAX_CALL_ATTEMPTS

        mock_whatsapp.clear()
        r = client.post("/webhooks/bolna/call-status", json={
            "id": execution_id,
            "status": "no-answer",
            "telephony_data": {"hangup_reason": "no-answer", "to_number": "+91NA_E2E"},
        })
        assert r.json()["action"] == "no_answer_whatsapp_sent"
        assert any(m["phone"] == "+91NA_E2E" for m in mock_whatsapp.items)


# ---------------------------------------------------------------------------
# E2E 7 — Retry queue round-trip
# ---------------------------------------------------------------------------

class TestRetryQueueRoundTrip:
    def test_failed_send_queued_then_retried(self, client, mock_whatsapp, mock_scheduler):
        # Force initial send to fail
        mock_whatsapp.force_status = "error"
        _post_cart(client, phone="+91RETRY_E2E")
        mock_whatsapp.force_status = None  # restore for retry

        # Move all retry items into the past
        from datetime import datetime, timezone, timedelta
        past = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        with db._conn() as conn:
            conn.execute("UPDATE retry_queue SET next_retry_at=?", (past,))
            conn.commit()

        pending_before = db.get_retry_queue_summary()["pending"]
        assert pending_before >= 1

        from app.scheduler import _retry_processor_job
        _retry_processor_job()

        summary = db.get_retry_queue_summary()
        assert summary["succeeded"] >= 1
        assert summary["pending"] == 0


# ---------------------------------------------------------------------------
# E2E 8 — A/B variant is stored on sequence
# ---------------------------------------------------------------------------

class TestABVariant:
    def test_variant_stored_on_sequence(self, client, mock_whatsapp, mock_scheduler, brand_loader):
        """When A/B is disabled (default in brand fixture), variant = 'control'."""
        r = _post_cart(client, phone="+91AB")
        sid = r.json()["sequence_id"]
        seq = db.get_sequence(sid)
        assert seq["variant"] == "control"

    def test_ab_enabled_picks_variant(self, client, mock_whatsapp, mock_scheduler, brand_loader):
        """Enable A/B and verify the variant is one of the declared options."""
        brand_loader["ab_test"] = {
            "enabled": True,
            "variants": ["control", "variant_a"],
            "weights": [1, 1],
        }
        r = _post_cart(client, phone="+91AB2")
        sid = r.json()["sequence_id"]
        seq = db.get_sequence(sid)
        assert seq["variant"] in ("control", "variant_a")
