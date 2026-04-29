"""
Phase 4 — Conversation Flow Tests (30 tests)

Covers:
  - Signal detection unit tests (is_opt_out, needs_handoff, is_hot_lead, detect_language)
  - Conversation state machine via HTTP: status transitions, scheduler job cancellation
  - Language detection via HTTP
  - Conversation history growth and preferred_send_hour
  - generate_reply: history truncation at 10 turns, safe fallback on LLM error
"""
import app.db as db

from app.conversation_agent import (
    is_opt_out, needs_handoff, is_hot_lead, detect_language,
    generate_reply, _SAFE_FALLBACK,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

HEADERS = {"X-D2C-Api-Key": "test-key-123"}


def _p(n: int) -> str:
    return f"+9198700{n:05d}"


def _cart(client, phone, brand="brand_a"):
    r = client.post(
        "/webhooks/shopify/cart-abandoned",
        headers=HEADERS,
        json={
            "customer": {"first_name": "Priya", "phone": phone, "email": "p@test.com"},
            "line_items": [{"title": "DHT Blocker", "quantity": 1, "price": "1299.00"}],
            "total_price": "1299.00",
            "currency": "INR",
        },
    )
    assert r.status_code == 200, r.text
    return r


def _reply(client, phone, text, brand="brand_a"):
    """Send a Wati-format inbound WhatsApp message."""
    digits = phone.lstrip("+")
    return client.post(
        "/webhooks/whatsapp/message-received",
        json={"waId": digits, "text": text},
    )


# ===========================================================================
# Signal Detection — Unit Tests (import directly, no HTTP)
# ===========================================================================

class TestSignalDetectionUnit:

    # ---- is_opt_out ----

    def test_stop_lowercase(self):
        assert is_opt_out("stop") is True

    def test_stop_uppercase(self):
        assert is_opt_out("STOP") is True

    def test_hinglish_band_karo(self):
        assert is_opt_out("band karo") is True

    def test_hindi_devanagari_band(self):
        assert is_opt_out("बंद") is True

    def test_ok_fine_not_opt_out(self):
        assert is_opt_out("ok fine") is False

    def test_sentence_containing_stop_not_opt_out(self):
        # "stop" inside a sentence → not a command
        assert is_opt_out("I can't stop thinking about this") is False

    # ---- needs_handoff ----

    def test_refund_triggers_handoff(self):
        assert needs_handoff("I want a refund") is True

    def test_manager_request_triggers_handoff(self):
        assert needs_handoff("speak to a manager") is True

    def test_positive_feedback_no_handoff(self):
        assert needs_handoff("good product") is False

    # ---- is_hot_lead ----

    def test_how_to_pay_is_hot_lead(self):
        assert is_hot_lead("how do i pay") is True

    def test_buy_now_is_hot_lead(self):
        assert is_hot_lead("buy now") is True

    def test_thinking_about_it_not_hot_lead(self):
        assert is_hot_lead("I'll think about it") is False

    # ---- detect_language ----

    def test_hindi_devanagari_detected(self):
        assert detect_language("मुझे यह चाहिए") == "Hindi"

    def test_tamil_script_detected(self):
        assert detect_language("இது நல்லது") == "Tamil"

    def test_english_returns_none(self):
        assert detect_language("hello there") is None


# ===========================================================================
# Conversation State Machine — via HTTP client
# ===========================================================================

class TestConversationStateMachine:

    def test_normal_reply_action_is_replied(self, client):
        phone = _p(101)
        _cart(client, phone)
        r = _reply(client, phone, "What is in this product?")
        assert r.status_code == 200
        assert r.json()["action"] == "replied"

    def test_normal_reply_status_via_db(self, client):
        phone = _p(102)
        _cart(client, phone)
        _reply(client, phone, "Tell me more")
        # get_sequence_by_phone includes in_conversation status
        seq = db.get_sequence_by_phone(phone)
        assert seq is not None
        assert seq["status"] == "in_conversation"

    def test_opt_out_reply_suppresses_sequence(self, client):
        phone = _p(103)
        _cart(client, phone)
        r = _reply(client, phone, "stop")
        assert r.json()["action"] == "opted_out"
        # No more active/in_conversation sequence
        assert db.get_sequence_by_phone(phone) is None

    def test_opt_out_reply_blacklists_phone(self, client):
        phone = _p(104)
        _cart(client, phone)
        _reply(client, phone, "STOP")
        assert db.is_blacklisted(phone) is True

    def test_opt_out_cancels_scheduler_jobs(self, client, mock_scheduler):
        phone = _p(105)
        _cart(client, phone)
        # Grab seq id before opt-out
        seq = db.get_sequence_by_phone(phone)
        sid = seq["id"]
        _reply(client, phone, "band karo")
        # All step jobs must be gone
        assert mock_scheduler.get_job(f"seq_{sid}_step_1") is None
        assert mock_scheduler.get_job(f"seq_{sid}_step_2") is None
        assert mock_scheduler.get_job(f"seq_{sid}_step_3") is None

    def test_handoff_reply_sets_status_handed_off(self, client):
        phone = _p(106)
        _cart(client, phone)
        r = _reply(client, phone, "I want a refund please")
        assert r.json()["action"] == "handed_off"
        # Sequence is now handed_off — not in active/in_conversation pool
        assert db.get_sequence_by_phone(phone) is None

    def test_handoff_cancels_scheduler_jobs(self, client, mock_scheduler):
        phone = _p(107)
        _cart(client, phone)
        seq = db.get_sequence_by_phone(phone)
        sid = seq["id"]
        _reply(client, phone, "speak to a real person")
        assert mock_scheduler.get_job(f"seq_{sid}_step_2") is None
        assert mock_scheduler.get_job(f"seq_{sid}_step_3") is None

    def test_hot_lead_reply_action_is_replied_and_sequence_still_active(self, client):
        phone = _p(108)
        _cart(client, phone)
        r = _reply(client, phone, "how do i pay for this")
        assert r.json()["action"] == "replied"
        seq = db.get_sequence_by_phone(phone)
        assert seq is not None  # still in_conversation, not suppressed

    def test_empty_text_ignored(self, client):
        phone = _p(109)
        _cart(client, phone)
        r = client.post(
            "/webhooks/whatsapp/message-received",
            json={"waId": phone.lstrip("+"), "text": ""},
        )
        assert r.json()["action"] == "ignored"

    def test_missing_phone_ignored(self, client):
        r = client.post(
            "/webhooks/whatsapp/message-received",
            json={"text": "hello"},  # no waId or phone
        )
        assert r.json()["action"] == "ignored"

    def test_reply_with_no_active_sequence(self, client):
        # Phone that never had a cart — no sequence
        phone = _p(110)
        r = _reply(client, phone, "hello there")
        assert r.json()["action"] == "no_active_sequence"


# ===========================================================================
# Language Detection via HTTP
# ===========================================================================

class TestLanguageDetectionHTTP:

    def test_hindi_reply_processed_not_ignored(self, client):
        phone = _p(201)
        _cart(client, phone)
        r = _reply(client, phone, "मुझे और जानकारी चाहिए")
        assert r.json()["action"] == "replied"
        seq = db.get_sequence_by_phone(phone)
        assert seq is not None
        assert seq["status"] == "in_conversation"

    def test_tamil_reply_processed_not_ignored(self, client):
        phone = _p(202)
        _cart(client, phone)
        r = _reply(client, phone, "இது நல்ல தயாரிப்பு")
        assert r.json()["action"] == "replied"


# ===========================================================================
# Conversation History Growth + preferred_send_hour
# ===========================================================================

class TestConversationHistory:

    def test_history_grows_with_each_turn(self, client):
        phone = _p(301)
        _cart(client, phone)
        seq_before = db.get_sequence_by_phone(phone)
        sid = seq_before["id"]

        _reply(client, phone, "Tell me more")
        _reply(client, phone, "What about the price?")
        _reply(client, phone, "How long does shipping take?")

        history = db.get_conversation_history(sid)
        # 1 initial assistant + 3 customer + 3 assistant replies = 7 rows
        assert len(history) == 7

    def test_preferred_send_hour_set_after_reply(self, client):
        phone = _p(302)
        _cart(client, phone)
        seq = db.get_sequence_by_phone(phone)
        sid = seq["id"]

        _reply(client, phone, "What ingredients are in this?")

        updated = db.get_sequence(sid)
        assert updated["preferred_send_hour"] is not None


# ===========================================================================
# generate_reply Unit Tests
# ===========================================================================

class TestGenerateReplyUnit:

    def test_history_truncated_to_10_turns(self, brand, mock_groq):
        """With 12 history turns, generate_reply only passes 10 to the LLM."""
        history = [
            {"role": "customer" if i % 2 == 0 else "assistant", "message": f"msg {i}"}
            for i in range(12)
        ]
        generate_reply("new question", history, brand, "Priya")
        # messages[1:] = 10 history turns (sliced) + 1 incoming = 11 items max
        assert len(mock_groq.last_call_messages) <= 11

    def test_llm_exception_returns_safe_fallback(self, brand, mock_groq):
        mock_groq.raise_exc = Exception("LLM is down")
        result = generate_reply("hello", [], brand, "Priya")
        assert result.message == _SAFE_FALLBACK
