"""
Comprehensive edge-case tests for the full conversation flow.

Covers every inbound message path, all 5 scheduler gates,
the expire-check job, and the Wati payload format.

All external I/O is stubbed by conftest fixtures.

Phone numbers: all use valid Indian E.164 format (+91[6-9]XXXXXXXXX)
because phone.py normalises invalid numbers to None, breaking lookups.
Tests that bypass the Shopify parser (direct db.create_sequence) can use
any string since normalisation is skipped there.
"""

import json
import pytest

from app import db


HEADERS = {"X-D2C-Api-Key": "test-key-123"}

_BASE_INTENT = {
    "event_type": "cart_abandoned",
    "customer_name": "Priya",
    "customer_phone": "+919900002001",
    "customer_email": "p@e2e.com",
    "cart_items": [{"title": "DHT Blocker", "quantity": 1, "price": 1299, "variant": None}],
    "cart_value": 1299.0,
    "currency": "INR",
    "quiz_answers": {},
    "is_repeat_customer": False,
    "raw": {},
}

# Valid Indian test phones (+91 9XXXXXXXXX, range 2001–2099, clear of test_e2e.py)
def _p(n: int) -> str:
    """Return a unique valid Indian test mobile number."""
    return f"+9199000{n:05d}"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _cart(client, phone=_p(1), brand="brand_a"):
    """Create a cart-abandoned sequence via the Shopify webhook."""
    payload = {
        "customer": {"first_name": "Priya", "phone": phone, "email": "p@e2e.com"},
        "line_items": [{"title": "DHT Blocker", "quantity": 1, "price": "1299.00", "variant_title": None}],
        "total_price": "1299.00",
        "currency": "INR",
    }
    r = client.post("/webhooks/shopify/cart-abandoned", json=payload, headers=HEADERS)
    assert r.status_code == 200, f"Cart creation failed: {r.text}"
    return r


def _msg(client, phone, text, brand="brand_a"):
    """Inbound message via AiSensy payload format (phone field)."""
    return client.post(
        "/webhooks/whatsapp/message-received",
        json={"phone": phone, "message": text},
    )


def _msg_wati(client, phone_digits, text, brand="brand_a"):
    """Inbound message via Wati payload format (waId field, no +, text field)."""
    return client.post(
        "/webhooks/whatsapp/message-received",
        json={"waId": phone_digits, "text": text},
    )


# ===========================================================================
# 1. INBOUND — OPT-OUT EDGE CASES
# ===========================================================================

class TestOptOutEdgeCases:
    """All paths through is_opt_out → blacklist + suppress + confirmation."""

    def test_english_stop_exact(self, client, mock_whatsapp, mock_scheduler):
        phone = _p(1)
        _cart(client, phone=phone)
        mock_whatsapp.clear()
        r = _msg(client, phone, "stop")
        assert r.status_code == 200
        assert r.json()["action"] == "opted_out"
        assert db.is_blacklisted(phone)
        assert any(m["intent_event"] == "opt_out_confirm" for m in mock_whatsapp.items)

    def test_english_stop_uppercase(self, client, mock_whatsapp, mock_scheduler):
        phone = _p(2)
        _cart(client, phone=phone)
        r = _msg(client, phone, "STOP")
        assert r.json()["action"] == "opted_out"

    def test_unsubscribe(self, client, mock_whatsapp, mock_scheduler):
        phone = _p(3)
        _cart(client, phone=phone)
        r = _msg(client, phone, "unsubscribe")
        assert r.json()["action"] == "opted_out"

    def test_hindi_devanagari_stop(self, client, mock_whatsapp, mock_scheduler):
        phone = _p(4)
        _cart(client, phone=phone)
        r = _msg(client, phone, "बंद करो")
        assert r.json()["action"] == "opted_out"
        assert db.is_blacklisted(phone)

    def test_hindi_hatao(self, client, mock_whatsapp, mock_scheduler):
        phone = _p(5)
        _cart(client, phone=phone)
        r = _msg(client, phone, "हटाओ")
        assert r.json()["action"] == "opted_out"

    def test_tamil_stop(self, client, mock_whatsapp, mock_scheduler):
        phone = _p(6)
        _cart(client, phone=phone)
        r = _msg(client, phone, "நிறுத்து")
        assert r.json()["action"] == "opted_out"

    def test_telugu_stop(self, client, mock_whatsapp, mock_scheduler):
        phone = _p(7)
        _cart(client, phone=phone)
        r = _msg(client, phone, "ఆపు")
        assert r.json()["action"] == "opted_out"

    def test_hinglish_band_karo(self, client, mock_whatsapp, mock_scheduler):
        phone = _p(8)
        _cart(client, phone=phone)
        r = _msg(client, phone, "band karo")
        assert r.json()["action"] == "opted_out"

    def test_hinglish_mat_bhejo(self, client, mock_whatsapp, mock_scheduler):
        phone = _p(9)
        _cart(client, phone=phone)
        r = _msg(client, phone, "mat bhejo")
        assert r.json()["action"] == "opted_out"

    def test_sentence_with_stop_not_opted_out(self, client, mock_whatsapp, mock_scheduler, monkeypatch):
        """'please stop sending' is NOT an opt-out — exact match only."""
        phone = _p(10)
        _cart(client, phone=phone)
        mock_whatsapp.clear()
        monkeypatch.setattr("app.main.needs_handoff", lambda t: False)
        r = _msg(client, phone, "please stop sending these messages")
        assert r.json()["action"] != "opted_out"

    def test_opt_out_confirmation_message_sent(self, client, mock_whatsapp, mock_scheduler):
        """Opt-out confirmation WhatsApp message must be sent."""
        phone = _p(11)
        _cart(client, phone=phone)
        mock_whatsapp.clear()
        _msg(client, phone, "quit")
        assert any("opt_out_confirm" == m.get("intent_event") for m in mock_whatsapp.items)


# ===========================================================================
# 2. INBOUND — HANDOFF EDGE CASES
# ===========================================================================

class TestHandoffEdgeCases:
    """needs_handoff → handed_off status, cancel jobs, confirmation message."""

    def test_refund_triggers_handoff(self, client, mock_whatsapp, mock_scheduler):
        phone = _p(20)
        r = _cart(client, phone=phone)
        sid = r.json()["sequence_id"]
        mock_whatsapp.clear()

        result = _msg(client, phone, "I want a refund")
        assert result.json()["action"] == "handed_off"

        seq = db.get_sequence(sid)
        assert seq["status"] == "handed_off"
        assert len(mock_whatsapp.items) >= 1
        assert not any(j["id"] == f"seq_{sid}_step_1" for j in mock_scheduler.jobs)

    def test_complaint_triggers_handoff(self, client, mock_whatsapp, mock_scheduler):
        phone = _p(21)
        _cart(client, phone=phone)
        r = _msg(client, phone, "I have a complaint about the product")
        assert r.json()["action"] == "handed_off"

    def test_manager_request_triggers_handoff(self, client, mock_whatsapp, mock_scheduler):
        phone = _p(22)
        _cart(client, phone=phone)
        r = _msg(client, phone, "I want to speak to a manager")
        assert r.json()["action"] == "handed_off"

    def test_handoff_with_no_sequence_still_returns_handed_off(self, client, mock_whatsapp, mock_scheduler):
        """Handoff for unknown phone returns handed_off (confirmation sent) without crashing."""
        r = _msg(client, _p(23), "I need a refund")
        assert r.status_code == 200
        assert r.json()["action"] == "handed_off"

    def test_legal_threat_triggers_handoff(self, client, mock_whatsapp, mock_scheduler):
        phone = _p(24)
        _cart(client, phone=phone)
        r = _msg(client, phone, "I will take legal action")
        assert r.json()["action"] == "handed_off"

    def test_escalate_triggers_handoff(self, client, mock_whatsapp, mock_scheduler):
        phone = _p(25)
        _cart(client, phone=phone)
        r = _msg(client, phone, "please escalate this")
        assert r.json()["action"] == "handed_off"


# ===========================================================================
# 3. INBOUND — HOT LEAD EDGE CASES
# ===========================================================================

class TestHotLeadEdgeCases:
    """Hot lead signals → is_hot_lead True, reply still generated."""

    def test_how_to_pay_is_hot_lead(self, client, mock_whatsapp, mock_scheduler, monkeypatch):
        monkeypatch.setattr("app.main.is_opt_out", lambda t: False)
        monkeypatch.setattr("app.main.needs_handoff", lambda t: False)

        phone = _p(30)
        _cart(client, phone=phone)
        mock_whatsapp.clear()
        r = _msg(client, phone, "how do i pay for this?")
        assert r.status_code == 200
        assert r.json()["action"] == "replied"
        assert r.json()["hot_lead"] is True

    def test_buy_now_signal(self, client, mock_whatsapp, mock_scheduler, monkeypatch):
        monkeypatch.setattr("app.main.is_opt_out", lambda t: False)
        monkeypatch.setattr("app.main.needs_handoff", lambda t: False)

        phone = _p(31)
        _cart(client, phone=phone)
        r = _msg(client, phone, "i want to buy now")
        assert r.json()["action"] == "replied"
        assert r.json()["hot_lead"] is True

    def test_discount_code_request_is_hot(self, client, mock_whatsapp, mock_scheduler, monkeypatch):
        monkeypatch.setattr("app.main.is_opt_out", lambda t: False)
        monkeypatch.setattr("app.main.needs_handoff", lambda t: False)

        phone = _p(32)
        _cart(client, phone=phone)
        r = _msg(client, phone, "do you have a discount code?")
        assert r.json()["action"] == "replied"
        assert r.json()["hot_lead"] is True

    def test_normal_question_not_hot(self, client, mock_whatsapp, mock_scheduler, monkeypatch):
        monkeypatch.setattr("app.main.is_opt_out", lambda t: False)
        monkeypatch.setattr("app.main.needs_handoff", lambda t: False)

        phone = _p(33)
        _cart(client, phone=phone)
        r = _msg(client, phone, "what are the ingredients?")
        assert r.json()["action"] == "replied"
        assert r.json()["hot_lead"] is False


# ===========================================================================
# 4. INBOUND — NORMAL REPLY EDGE CASES
# ===========================================================================

class TestNormalReplyEdgeCases:
    """Regular conversation flow, language detection, history, profile updates."""

    def test_no_active_sequence_returns_ignored(self, client, mock_whatsapp, mock_scheduler,
                                                 monkeypatch):
        monkeypatch.setattr("app.main.is_opt_out", lambda t: False)
        monkeypatch.setattr("app.main.needs_handoff", lambda t: False)
        r = _msg(client, _p(40), "hello there")
        assert r.json()["action"] == "no_active_sequence"

    def test_empty_message_ignored(self, client, mock_whatsapp, mock_scheduler):
        r = _msg(client, _p(41), "")
        assert r.json()["action"] == "ignored"
        assert r.json()["reason"] == "missing phone or text"

    def test_missing_phone_ignored(self, client, mock_whatsapp, mock_scheduler):
        r = client.post("/webhooks/whatsapp/message-received",
                        json={"message": "hello"})
        assert r.json()["action"] == "ignored"

    def test_whitespace_only_message_ignored(self, client, mock_whatsapp, mock_scheduler):
        r = _msg(client, _p(42), "   ")
        assert r.json()["action"] == "ignored"

    def test_hindi_reply_detected_as_hindi(self, client, mock_whatsapp, mock_scheduler, monkeypatch):
        monkeypatch.setattr("app.main.is_opt_out", lambda t: False)
        monkeypatch.setattr("app.main.needs_handoff", lambda t: False)

        phone = _p(43)
        _cart(client, phone=phone)
        _msg(client, phone, "नमस्ते यह उत्पाद कैसे काम करता है")

        from tests.conftest import _MockGroqClient
        assert "Hindi" in _MockGroqClient.last_call_system

    def test_tamil_reply_detected(self, client, mock_whatsapp, mock_scheduler, monkeypatch):
        monkeypatch.setattr("app.main.is_opt_out", lambda t: False)
        monkeypatch.setattr("app.main.needs_handoff", lambda t: False)

        phone = _p(44)
        _cart(client, phone=phone)
        _msg(client, phone, "வணக்கம் இந்த தயாரிப்பு எப்படி வேலை செய்கிறது")

        from tests.conftest import _MockGroqClient
        assert "Tamil" in _MockGroqClient.last_call_system

    def test_english_reply_no_language_override(self, client, mock_whatsapp, mock_scheduler, monkeypatch):
        monkeypatch.setattr("app.main.is_opt_out", lambda t: False)
        monkeypatch.setattr("app.main.needs_handoff", lambda t: False)

        phone = _p(45)
        _cart(client, phone=phone)
        _msg(client, phone, "is this product good for dry scalp?")

        from tests.conftest import _MockGroqClient
        system = _MockGroqClient.last_call_system
        assert "Hindi" not in system and "Tamil" not in system

    def test_conversation_history_grows_per_turn(self, client, mock_whatsapp,
                                                  mock_scheduler, monkeypatch):
        monkeypatch.setattr("app.main.is_opt_out", lambda t: False)
        monkeypatch.setattr("app.main.needs_handoff", lambda t: False)

        phone = _p(46)
        r = _cart(client, phone=phone)
        sid = r.json()["sequence_id"]

        _msg(client, phone, "first question about the product")
        _msg(client, phone, "second question about dosage")

        history = db.get_conversation_history(sid, limit=50)
        assert len([h for h in history if h["role"] == "customer"]) == 2
        assert len([h for h in history if h["role"] == "assistant"]) == 3

    def test_sequence_set_to_in_conversation_on_reply(self, client, mock_whatsapp,
                                                       mock_scheduler, monkeypatch):
        monkeypatch.setattr("app.main.is_opt_out", lambda t: False)
        monkeypatch.setattr("app.main.needs_handoff", lambda t: False)

        phone = _p(47)
        r = _cart(client, phone=phone)
        sid = r.json()["sequence_id"]
        _msg(client, phone, "hello")
        seq = db.get_sequence(sid)
        assert seq["status"] == "in_conversation"

    def test_preferred_send_hour_set_from_reply_time(self, client, mock_whatsapp,
                                                      mock_scheduler, monkeypatch):
        monkeypatch.setattr("app.main.is_opt_out", lambda t: False)
        monkeypatch.setattr("app.main.needs_handoff", lambda t: False)

        phone = _p(48)
        r = _cart(client, phone=phone)
        sid = r.json()["sequence_id"]
        _msg(client, phone, "hi")
        seq = db.get_sequence(sid)
        assert seq["preferred_send_hour"] is not None
        assert 0 <= seq["preferred_send_hour"] <= 23

    def test_max_conversation_turns_resets_to_active(self, client, mock_whatsapp,
                                                      mock_scheduler, monkeypatch, brand_loader):
        """After max_conversation_turns the status is reset to active so scheduler can resume."""
        monkeypatch.setattr("app.main.is_opt_out", lambda t: False)
        monkeypatch.setattr("app.main.needs_handoff", lambda t: False)
        brand_loader["max_conversation_turns"] = 2

        phone = _p(49)
        r = _cart(client, phone=phone)
        sid = r.json()["sequence_id"]

        _msg(client, phone, "question 1")
        _msg(client, phone, "question 2")
        _msg(client, phone, "question 3")  # turn 3, past limit of 2

        seq = db.get_sequence(sid)
        assert seq["status"] == "active"  # reset after exceeding cap


# ===========================================================================
# 5. INBOUND — WATI PAYLOAD FORMAT
# ===========================================================================

class TestWatiPayloadFormat:
    """Wati sends waId (no +) and 'text' field instead of 'phone' and 'message'."""

    def test_wati_format_opt_out(self, client, mock_whatsapp, mock_scheduler):
        phone = _p(60)
        _cart(client, phone=phone)
        digits = phone.lstrip("+")
        r = _msg_wati(client, digits, "stop")
        assert r.json()["action"] == "opted_out"
        assert db.is_blacklisted(phone)

    def test_wati_format_normal_reply(self, client, mock_whatsapp, mock_scheduler, monkeypatch):
        monkeypatch.setattr("app.main.is_opt_out", lambda t: False)
        monkeypatch.setattr("app.main.needs_handoff", lambda t: False)

        phone = _p(61)
        _cart(client, phone=phone)
        mock_whatsapp.clear()
        digits = phone.lstrip("+")
        r = _msg_wati(client, digits, "is this safe for daily use?")
        assert r.status_code == 200
        assert r.json()["action"] == "replied"

    def test_wati_format_handoff(self, client, mock_whatsapp, mock_scheduler):
        phone = _p(62)
        _cart(client, phone=phone)
        digits = phone.lstrip("+")
        r = _msg_wati(client, digits, "I want a refund")
        assert r.json()["action"] == "handed_off"

    def test_wati_format_hindi_opt_out(self, client, mock_whatsapp, mock_scheduler):
        phone = _p(63)
        _cart(client, phone=phone)
        digits = phone.lstrip("+")
        r = _msg_wati(client, digits, "बंद करो")
        assert r.json()["action"] == "opted_out"

    def test_wati_waId_with_plus_prefix_normalised(self, client, mock_whatsapp, mock_scheduler):
        """Some Wati setups include + in waId — normalise correctly."""
        phone = _p(64)
        _cart(client, phone=phone)
        r = _msg_wati(client, phone, "stop")  # waId WITH + prefix
        assert r.json()["action"] == "opted_out"

    def test_wati_text_field_used_not_message(self, client, mock_whatsapp, mock_scheduler,
                                               monkeypatch):
        """Wati uses 'text' field; 'message' is absent — both should work."""
        monkeypatch.setattr("app.main.is_opt_out", lambda t: False)
        monkeypatch.setattr("app.main.needs_handoff", lambda t: False)

        phone = _p(65)
        _cart(client, phone=phone)
        digits = phone.lstrip("+")
        # Using Wati format: waId + text (no 'message' key)
        r = client.post("/webhooks/whatsapp/message-received",
                        json={"waId": digits, "text": "how does this work?"})
        assert r.json()["action"] == "replied"


# ===========================================================================
# 6. SCHEDULER — ALL 5 GATES
# ===========================================================================

class TestSchedulerGates:
    """Each gate must cause the job to skip/reschedule without crashing."""

    def _make_seq(self, phone):
        intent = _BASE_INTENT | {"customer_phone": phone}
        return db.create_sequence("brand_a", phone, "Priya", "cart_abandoned", intent)

    def test_gate1_suppressed_skips(self, brand_loader, mock_scheduler, monkeypatch):
        phone = _p(70)
        sid = self._make_seq(phone)
        db.suppress_by_phone(phone)

        sent = []
        monkeypatch.setattr("app.channel_dispatcher.dispatch",
                            lambda *a, **kw: sent.append(True) or {"status": "stubbed"})

        from app.scheduler import _send_followup_job
        _send_followup_job(sid, "brand_a", 1)
        assert len(sent) == 0

    def test_gate2_blacklisted_skips(self, brand_loader, mock_scheduler, monkeypatch):
        phone = _p(71)
        sid = self._make_seq(phone)
        db.add_to_blacklist(phone, "test")

        sent = []
        monkeypatch.setattr("app.channel_dispatcher.dispatch",
                            lambda *a, **kw: sent.append(True) or {"status": "stubbed"})

        from app.scheduler import _send_followup_job
        _send_followup_job(sid, "brand_a", 1)
        assert len(sent) == 0

    def test_gate3_in_conversation_skips(self, brand_loader, mock_scheduler, monkeypatch):
        phone = _p(72)
        sid = self._make_seq(phone)
        db.set_sequence_status(sid, "in_conversation")

        sent = []
        monkeypatch.setattr("app.channel_dispatcher.dispatch",
                            lambda *a, **kw: sent.append(True) or {"status": "stubbed"})

        from app.scheduler import _send_followup_job
        _send_followup_job(sid, "brand_a", 1)
        assert len(sent) == 0

    def test_gate3_handed_off_skips(self, brand_loader, mock_scheduler, monkeypatch):
        phone = _p(73)
        sid = self._make_seq(phone)
        db.set_sequence_status(sid, "handed_off")

        sent = []
        monkeypatch.setattr("app.channel_dispatcher.dispatch",
                            lambda *a, **kw: sent.append(True) or {"status": "stubbed"})

        from app.scheduler import _send_followup_job
        _send_followup_job(sid, "brand_a", 1)
        assert len(sent) == 0

    def test_gate4_outside_window_reschedules(self, brand_loader, mock_scheduler, monkeypatch):
        from app.config import settings
        monkeypatch.setattr(settings, "demo_fast_sequence", False)
        phone = _p(74)
        sid = self._make_seq(phone)

        # Patch at module level (local import inside _send_followup_job reads from app.send_window)
        monkeypatch.setattr("app.send_window.is_within_window", lambda brand: False)
        from datetime import datetime, timezone, timedelta
        future = datetime.now(timezone.utc) + timedelta(hours=8)
        monkeypatch.setattr("app.send_window.next_window_open", lambda brand: future)

        sent = []
        monkeypatch.setattr("app.channel_dispatcher.dispatch",
                            lambda *a, **kw: sent.append(True) or {"status": "stubbed"})

        from app.scheduler import _send_followup_job
        _send_followup_job(sid, "brand_a", 1)
        assert len(sent) == 0
        # Job was rescheduled
        assert mock_scheduler.get_job(f"seq_{sid}_step_1") is not None

    def test_gate5_daily_cap_skips(self, brand_loader, mock_scheduler, monkeypatch):
        from app.config import settings
        monkeypatch.setattr(settings, "demo_fast_sequence", True)
        phone = _p(75)
        sid = self._make_seq(phone)

        # Fill daily cap (brand max = 2 in DEMO_BRAND)
        db.log_message(sid, 1, "msg1", "sent")
        db.log_message(sid, 2, "msg2", "sent")

        sent = []
        monkeypatch.setattr("app.channel_dispatcher.dispatch",
                            lambda *a, **kw: sent.append(True) or {"status": "stubbed"})

        from app.scheduler import _send_followup_job
        _send_followup_job(sid, "brand_a", 3)
        assert len(sent) == 0

    def test_nonexistent_sequence_returns_immediately(self, brand_loader, mock_scheduler):
        from app.scheduler import _send_followup_job
        _send_followup_job(99999, "brand_a", 1)  # should not raise


# ===========================================================================
# 7. EXPIRE CHECK JOB
# ===========================================================================

class TestExpireCheckJob:
    """Three branches: already resolved, replied (not expired), truly expired."""

    def _make_active_seq(self, phone):
        intent = _BASE_INTENT | {"customer_phone": phone}
        return db.create_sequence("brand_a", phone, "Priya", "cart_abandoned", intent)

    def test_active_no_reply_marks_expired(self, mock_scheduler):
        sid = self._make_active_seq(_p(80))
        assert db.get_sequence(sid)["status"] == "active"

        from app.scheduler import _expire_check_job
        _expire_check_job(sid)

        assert db.get_sequence(sid)["status"] == "expired"

    def test_already_suppressed_no_action(self, mock_scheduler):
        sid = self._make_active_seq(_p(81))
        db.set_sequence_status(sid, "suppressed")

        from app.scheduler import _expire_check_job
        _expire_check_job(sid)

        assert db.get_sequence(sid)["status"] == "suppressed"

    def test_already_handed_off_no_action(self, mock_scheduler):
        sid = self._make_active_seq(_p(82))
        db.set_sequence_status(sid, "handed_off")

        from app.scheduler import _expire_check_job
        _expire_check_job(sid)

        assert db.get_sequence(sid)["status"] == "handed_off"

    def test_customer_replied_not_expired(self, mock_scheduler):
        sid = self._make_active_seq(_p(83))
        db.add_conversation_msg(sid, "customer", "hmm maybe")

        from app.scheduler import _expire_check_job
        _expire_check_job(sid)

        assert db.get_sequence(sid)["status"] != "expired"

    def test_nonexistent_sequence_no_crash(self, mock_scheduler):
        from app.scheduler import _expire_check_job
        _expire_check_job(99999)

    def test_expire_records_outcome_in_learning(self, mock_scheduler):
        """Expired outcome must be recorded so the learning layer sees failures."""
        phone = _p(84)
        intent = _BASE_INTENT | {"customer_phone": phone}
        sid = db.create_sequence("brand_a", phone, "Priya", "cart_abandoned", intent)
        db.save_strategy_to_sequence(sid, {
            "strategy_type": "discovery",
            "primary_angle": "test",
            "tone": "warm",
        })

        outcomes_before = _count_strategy_outcomes()

        from app.scheduler import _expire_check_job
        _expire_check_job(sid)

        assert _count_strategy_outcomes() == outcomes_before + 1

    def test_expire_job_scheduled_with_sequence(self, mock_scheduler, brand_loader):
        """schedule_sequence must include the expire job."""
        from app.scheduler import schedule_sequence
        phone = _p(85)
        intent = _BASE_INTENT | {"customer_phone": phone}
        sid = db.create_sequence("brand_a", phone, "P", "cart_abandoned", intent)
        schedule_sequence(sid, "brand_a")
        assert mock_scheduler.get_job(f"seq_{sid}_expire") is not None

    def test_cancel_sequence_removes_expire_job(self, mock_scheduler, brand_loader):
        """cancel_sequence must also cancel the expire job."""
        from app.scheduler import schedule_sequence, cancel_sequence
        phone = _p(86)
        intent = _BASE_INTENT | {"customer_phone": phone}
        sid = db.create_sequence("brand_a", phone, "P", "cart_abandoned", intent)
        schedule_sequence(sid, "brand_a")
        cancel_sequence(sid)
        assert mock_scheduler.get_job(f"seq_{sid}_expire") is None


# ===========================================================================
# 8. FULL FLOW — SEND → REPLY → FOLLOW-UP → EXPIRE
# ===========================================================================

class TestFullFlowEdgeCases:
    """Stitched end-to-end paths with multiple turns."""

    def test_full_path_purchase_after_steps(self, client, mock_whatsapp, mock_scheduler, monkeypatch):
        """Cart → step1 → step2 → purchase → sequence suppressed."""
        from app.config import settings
        monkeypatch.setattr(settings, "demo_fast_sequence", True)

        phone = _p(90)
        r = _cart(client, phone=phone)
        sid = r.json()["sequence_id"]

        dispatched = []
        monkeypatch.setattr("app.channel_dispatcher.dispatch",
                            lambda *a, **kw: dispatched.append(True) or {"status": "stubbed"})

        from app.scheduler import _send_followup_job
        with db._conn() as conn:
            conn.execute("DELETE FROM messages_sent WHERE sequence_id=?", (sid,))
            conn.commit()
        _send_followup_job(sid, "brand_a", 1)

        with db._conn() as conn:
            conn.execute("DELETE FROM messages_sent WHERE sequence_id=?", (sid,))
            conn.commit()
        _send_followup_job(sid, "brand_a", 2)

        client.post("/webhooks/shopify/order-created",
                    json={"customer": {"phone": phone},
                          "billing_address": {"phone": phone},
                          "total_price": "1299.00", "currency": "INR",
                          "line_items": [{"title": "DHT Blocker"}]},
                    headers=HEADERS)

        seq = db.get_sequence(sid)
        assert seq["status"] == "suppressed"
        assert len(dispatched) == 2

    def test_full_path_reply_then_opt_out(self, client, mock_whatsapp, mock_scheduler, monkeypatch):
        """Cart → customer replies → then opts out → sequence suppressed."""
        monkeypatch.setattr("app.main.needs_handoff", lambda t: False)

        phone = _p(91)
        r = _cart(client, phone=phone)
        sid = r.json()["sequence_id"]

        # Normal reply
        monkeypatch.setattr("app.main.is_opt_out", lambda t: False)
        _msg(client, phone, "what are the ingredients?")
        assert db.get_sequence(sid)["status"] == "in_conversation"

        # Then opt-out
        monkeypatch.setattr("app.main.is_opt_out", lambda t: True)
        _msg(client, phone, "stop")
        assert db.is_blacklisted(phone)

    def test_blacklisted_phone_follow_up_blocked(self, client, mock_whatsapp,
                                                  mock_scheduler, monkeypatch):
        """After opt-out, scheduler follow-up for that phone is skipped."""
        from app.config import settings
        monkeypatch.setattr(settings, "demo_fast_sequence", True)

        phone = _p(92)
        r = _cart(client, phone=phone)
        sid = r.json()["sequence_id"]

        db.add_to_blacklist(phone, "test")

        dispatched = []
        monkeypatch.setattr("app.channel_dispatcher.dispatch",
                            lambda *a, **kw: dispatched.append(True) or {"status": "stubbed"})

        from app.scheduler import _send_followup_job
        _send_followup_job(sid, "brand_a", 2)
        assert len(dispatched) == 0

    def test_sequence_expires_after_no_reply(self, mock_scheduler):
        """If no customer reply after all steps, expire check marks it expired."""
        phone = _p(93)
        intent = _BASE_INTENT | {"customer_phone": phone}
        sid = db.create_sequence("brand_a", phone, "Priya", "cart_abandoned", intent)
        assert db.get_sequence(sid)["status"] == "active"

        from app.scheduler import _expire_check_job
        _expire_check_job(sid)

        assert db.get_sequence(sid)["status"] == "expired"


# ===========================================================================
# Helpers
# ===========================================================================

def _count_strategy_outcomes() -> int:
    with db._conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM strategy_outcomes").fetchone()[0]
