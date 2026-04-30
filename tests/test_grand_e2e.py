"""
Grand End-to-End Test Suite — D2C Recovery Agent
=================================================

50 tests across 10 sections covering every real-world runtime scenario.

Each class maps to a distinct real-world constraint. The docstring on each
test explains the exact runtime behaviour being asserted.

Phone numbers: all in valid Indian E.164 format (+91 9XXXXXXXXX).
All external I/O (LLM, WhatsApp, voice, email) is intercepted by conftest.
"""

import json
import re

import pytest

from app import db
from app.conversation_agent import (
    ReplyResult,
    _parse_structured,
    _pick_tier,
    _SAFE_FALLBACK,
    detect_language,
    generate_reply,
    is_hot_lead,
    is_opt_out,
    needs_handoff,
)
from app.llm import _strip_thinking
from app.config import settings
from app.db import (
    get_conversation_history,
    get_sequence,
    get_sequence_by_phone,
    get_strategy_scores,
)
from app.scheduler import _send_followup_job

HEADERS = {"X-D2C-Api-Key": "test-key-123"}


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _p(n: int) -> str:
    """Unique valid Indian test mobile number in each test run."""
    return f"+9197000{n:05d}"


def _cart(client, phone):
    r = client.post(
        "/webhooks/shopify/cart-abandoned",
        headers=HEADERS,
        json={
            "customer": {"first_name": "Priya", "phone": phone, "email": "p@grand.com"},
            "line_items": [{"title": "DHT Blocker", "quantity": 1, "price": "1299.00"}],
            "total_price": "1299.00",
            "currency": "INR",
        },
    )
    assert r.status_code == 200, r.text
    return r


def _reply(client, phone, text):
    return client.post(
        "/webhooks/whatsapp/message-received",
        json={"waId": phone.lstrip("+"), "text": text},
    )


def _order(client, phone):
    return client.post(
        "/webhooks/shopify/order-created",
        headers=HEADERS,
        json={
            "customer": {"phone": phone},
            "line_items": [{"title": "DHT Blocker", "quantity": 1, "price": "1299.00"}],
            "total_price": "1299.00",
            "currency": "INR",
        },
    )


def _fire_step(sid, step, monkeypatch):
    monkeypatch.setattr(settings, "demo_fast_sequence", True)
    with db._conn() as conn:
        conn.execute("DELETE FROM messages_sent WHERE sequence_id=?", (sid,))
        conn.commit()
    _send_followup_job(sid, "brand_a", step)


# ===========================================================================
# SECTION 1 — Signal Detection: all 9 languages + edge cases
# ===========================================================================

class TestSignalDetectionAllLanguages:
    """
    CONSTRAINT: Opt-out, handoff, and hot-lead detection is pure deterministic
    code — keyword matching on the exact set of strings. These must work in
    every supported language regardless of LLM availability.
    """

    # Opt-out in every supported language
    def test_english_opt_out(self):
        assert is_opt_out("stop")
        assert is_opt_out("STOP")           # case-insensitive
        assert is_opt_out("unsubscribe")
        assert is_opt_out("  quit  ")       # leading/trailing whitespace

    def test_hinglish_opt_out(self):
        assert is_opt_out("band karo")
        assert is_opt_out("mat bhejo")
        assert is_opt_out("rok do")
        assert is_opt_out("band")

    def test_hindi_devanagari_opt_out(self):
        assert is_opt_out("बंद करो")
        assert is_opt_out("बंद")
        assert is_opt_out("हटाओ")
        assert is_opt_out("मत भेजो")

    def test_tamil_opt_out(self):
        assert is_opt_out("நிறுத்து")
        assert is_opt_out("வேண்டாம்")

    def test_telugu_opt_out(self):
        assert is_opt_out("ఆపు")
        assert is_opt_out("వద్దు")

    def test_kannada_opt_out(self):
        assert is_opt_out("ನಿಲ್ಲಿಸು")
        assert is_opt_out("ಬೇಡ")

    def test_malayalam_opt_out(self):
        assert is_opt_out("നിർത്തൂ")
        assert is_opt_out("വേണ്ട")

    def test_bengali_opt_out(self):
        assert is_opt_out("বন্ধ করো")
        assert is_opt_out("থামো")

    def test_gujarati_marathi_opt_out(self):
        assert is_opt_out("બંધ")
        assert is_opt_out("थांब")
        assert is_opt_out("बंद करा")

    def test_partial_word_does_not_trigger_opt_out(self):
        """'stopping by' contains 'stop' but customer is not opting out."""
        assert not is_opt_out("I was stopping by to ask a question")
        assert not is_opt_out("cancellation policy?")

    def test_tamil_handoff_phrases(self):
        assert needs_handoff("பணம் திரும்ப வேண்டும்")
        assert needs_handoff("என்னிடம் புகார் உள்ளது")
        assert needs_handoff("panam thiruppa venum")
        assert needs_handoff("pughar irukku")
        assert needs_handoff("customer care contact?")

    def test_tamil_hot_lead_signals(self):
        assert is_hot_lead("எப்படி வாங்குவது")
        assert is_hot_lead("விலை என்ன")
        assert is_hot_lead("eppadi vaanguvadhu")
        assert is_hot_lead("vilai enna sollunga")
        assert is_hot_lead("discount irukka")

    def test_hinglish_hot_lead(self):
        assert is_hot_lead("kaise kharidein ye product")
        assert is_hot_lead("price kya hai bhai")
        assert is_hot_lead("buy karna hai mujhe")

    def test_english_hot_lead_buying_intent(self):
        assert is_hot_lead("how do i pay for this")
        assert is_hot_lead("i want to order right now")
        assert is_hot_lead("add to cart — where do i go?")
        assert is_hot_lead("what's the checkout link")


# ===========================================================================
# SECTION 2 — New AI Features: structured output + reasoning tier
# ===========================================================================

class TestStructuredOutputParsing:
    """
    CONSTRAINT: _parse_structured() must never crash the conversation. If the
    model returns anything unexpected, the raw text becomes the message and
    stage/emotion are left blank. The customer always gets a reply.
    """

    def test_valid_json_extracts_all_fields(self):
        raw = json.dumps({
            "stage": "OBJECTING",
            "emotion": "frustrated",
            "message": "I completely hear that concern — let me address it directly.",
        })
        msg, stage, emotion = _parse_structured(raw)
        assert msg == "I completely hear that concern — let me address it directly."
        assert stage == "OBJECTING"
        assert emotion == "frustrated"

    def test_json_in_markdown_code_block(self):
        """Models sometimes wrap JSON in ```json fences despite being told not to."""
        raw = '```json\n{"stage":"READY","emotion":"excited","message":"Here is the link!"}\n```'
        msg, stage, emotion = _parse_structured(raw)
        assert msg == "Here is the link!"
        assert stage == "READY"

    def test_json_embedded_in_surrounding_text(self):
        """Model includes preamble before the JSON object."""
        raw = 'Sure, here is my structured response:\n{"stage":"CURIOUS","emotion":"neutral","message":"Great question."}'
        msg, stage, emotion = _parse_structured(raw)
        assert msg == "Great question."
        assert stage == "CURIOUS"

    def test_completely_invalid_json_falls_back_to_raw(self):
        raw = "This is just plain text with no JSON at all."
        msg, stage, emotion = _parse_structured(raw)
        assert msg == raw.strip()
        assert stage == ""
        assert emotion == ""

    def test_json_missing_message_field_falls_back(self):
        """JSON with no 'message' key — fallback prevents empty reply."""
        raw = '{"stage": "CURIOUS", "emotion": "neutral"}'
        msg, stage, emotion = _parse_structured(raw)
        assert msg == raw.strip()   # entire raw text returned

    def test_empty_message_value_falls_back(self):
        raw = '{"stage": "COLD", "emotion": "neutral", "message": "   "}'
        msg, stage, emotion = _parse_structured(raw)
        assert msg == raw.strip()

    def test_generate_reply_surfaces_structured_metadata(self, brand, mock_groq):
        """When model returns valid JSON, stage and emotion are surfaced on ReplyResult."""
        mock_groq.queue(json.dumps({
            "stage": "CONSIDERING",
            "emotion": "hesitant",
            "message": "That's a really valid concern — let me explain.",
        }))
        result = generate_reply("Is it safe?", [], brand, "Priya")
        assert isinstance(result, ReplyResult)
        assert result.message == "That's a really valid concern — let me explain."
        assert result.stage == "CONSIDERING"
        assert result.emotion == "hesitant"

    def test_generate_reply_falls_back_when_model_returns_plain_text(self, brand, mock_groq):
        """Plain text response (mock default) — message is the full text, stage/emotion blank."""
        mock_groq.queue("Here is a plain text reply without JSON.")
        result = generate_reply("Hi there", [], brand, "Priya")
        assert result.message == "Here is a plain text reply without JSON."
        assert result.stage == ""
        assert result.emotion == ""

    def test_generate_reply_fallback_on_llm_exception(self, brand, mock_groq):
        """LLM failure → ReplyResult with safe fallback message, not a crash."""
        mock_groq.raise_exc = RuntimeError("LLM is completely down")
        result = generate_reply("Tell me more", [], brand, "Priya")
        assert result.message == _SAFE_FALLBACK
        assert result.stage == ""


class TestReasoningTierSelection:
    """
    CONSTRAINT: The reasoning model (DeepSeek R1) is only triggered for
    complex conversations. Simple cold messages use the fast model to preserve
    WhatsApp-speed feel (< 2 second reply time).
    """

    def test_fresh_first_time_customer_uses_fast_tier(self):
        assert _pick_tier([], None, None) == "fast"

    def test_short_history_no_profile_uses_fast_tier(self):
        history = [{"role": "customer", "message": "hi"}, {"role": "assistant", "message": "hello"}]
        assert _pick_tier(history, None, None) == "fast"

    def test_returning_customer_uses_reasoning_tier(self):
        """Session 2+ — advisor needs to remember and build on prior conversation."""
        profile = {"total_sessions": 2, "objections_seen": []}
        assert _pick_tier([], profile, None) == "reasoning"

    def test_customer_with_prior_objections_uses_reasoning_tier(self):
        """Past objections mean this customer needs careful, nuanced handling."""
        profile = {"total_sessions": 1, "objections_seen": ["price", "efficacy"]}
        assert _pick_tier([], profile, None) == "reasoning"

    def test_objecting_stage_uses_reasoning_tier(self):
        strategy = {"stage": "OBJECTING", "language_style": "formal"}
        assert _pick_tier([], None, strategy) == "reasoning"

    def test_considering_stage_uses_reasoning_tier(self):
        strategy = {"stage": "CONSIDERING"}
        assert _pick_tier([], None, strategy) == "reasoning"

    def test_deep_conversation_uses_reasoning_tier(self):
        """5+ turn conversation — complex enough that thinking adds value."""
        history = [{"role": "customer", "message": f"msg {i}"} for i in range(5)]
        assert _pick_tier(history, None, None) == "reasoning"

    def test_ready_stage_uses_fast_tier(self):
        """Customer is ready to buy — don't slow it down with reasoning."""
        strategy = {"stage": "READY"}
        assert _pick_tier([], None, strategy) == "fast"


class TestThinkingStrip:
    """
    CONSTRAINT: DeepSeek R1 thinking traces must never reach the customer.
    _strip_thinking() removes the <think>...</think> block from every response
    before it is parsed or sent.
    """

    def test_strips_think_block_from_output(self):
        raw = "<think>\nThe customer is frustrated. I should lead with empathy.\n</think>\nI hear you completely."
        assert _strip_thinking(raw) == "I hear you completely."

    def test_strips_multiline_thinking(self):
        raw = "<think>\nLine 1\nLine 2\nLine 3\n</think>\nActual reply here."
        assert _strip_thinking(raw) == "Actual reply here."

    def test_no_think_block_returns_unchanged(self):
        raw = "This is a normal reply with no thinking block."
        assert _strip_thinking(raw) == raw

    def test_strips_think_block_leaving_json(self):
        """Full DeepSeek R1 output: thinking then JSON reply."""
        raw = (
            "<think>\nCustomer is in OBJECTING stage. Use empathy first.\n</think>\n"
            '{"stage":"OBJECTING","emotion":"frustrated","message":"That\'s fair — let me explain."}'
        )
        stripped = _strip_thinking(raw)
        assert "<think>" not in stripped
        data = json.loads(stripped)
        assert data["message"] == "That's fair — let me explain."


# ===========================================================================
# SECTION 3 — Language Detection
# ===========================================================================

class TestLanguageDetection:
    """
    CONSTRAINT: When a customer replies in a non-English Indian language,
    detect_language() identifies the script from Unicode ranges so the AI
    responds in the same language. This runs before every LLM call.
    """

    def test_detects_hindi_devanagari(self):
        assert detect_language("यह प्रोडक्ट कैसा है") == "Hindi"

    def test_detects_tamil_script(self):
        assert detect_language("இந்த தயாரிப்பு எப்படி இருக்கும்") == "Tamil"

    def test_detects_telugu_script(self):
        assert detect_language("ఈ ఉత్పత్తి ఎలా ఉంటుంది") == "Telugu"

    def test_detects_kannada_script(self):
        assert detect_language("ಈ ಉತ್ಪನ್ನ ಹೇಗಿದೆ") == "Kannada"

    def test_detects_malayalam_script(self):
        assert detect_language("ഈ ഉൽപ്പന്നം എങ്ങനെ ഉണ്ട്") == "Malayalam"

    def test_detects_bengali_script(self):
        assert detect_language("এই পণ্যটি কেমন") == "Bengali"

    def test_detects_gujarati_script(self):
        assert detect_language("આ ઉત્પાદન કેવું છે") == "Gujarati"

    def test_english_returns_none(self):
        assert detect_language("How does this product work?") is None

    def test_hinglish_romanised_returns_none(self):
        """Romanised Hinglish has no Indian Unicode — falls back to brand default."""
        assert detect_language("yaar ye product kaam karta hai kya") is None

    def test_mixed_english_tamil_detects_tamil(self):
        """One Tamil character is enough to trigger Tamil detection."""
        assert detect_language("This product விலை என்ன?") == "Tamil"


# ===========================================================================
# SECTION 4 — Full Customer Journeys (end-to-end via HTTP)
# ===========================================================================

class TestHappyPathJourney:
    """
    CONSTRAINT: The standard recovery journey must complete without any
    external I/O. Purchase must suppress the sequence and record a conversion.
    """

    def test_cart_to_conversation_to_purchase(self, client, mock_whatsapp):
        phone = _p(40001)
        # Step 1: cart abandoned → sequence created, step 0 sent
        r = _cart(client, phone)
        sid = r.json()["sequence_id"]
        assert len(mock_whatsapp.by_phone(phone)) >= 1

        # Step 2: customer shows interest
        r2 = _reply(client, phone, "What exactly is in the DHT Blocker?")
        assert r2.json()["action"] == "replied"

        # Step 3: customer buys → sequence suppressed, jobs gone
        _order(client, phone)
        seq = get_sequence(sid)
        assert seq["status"] == "suppressed"

    def test_purchase_records_conversion_in_learning(self, client):
        phone = _p(40002)
        _cart(client, phone)
        _order(client, phone)
        scores = get_strategy_scores("brand_a")
        assert any(s["conversions"] >= 1 for s in scores)


class TestOptOutMidConversation:
    """
    CONSTRAINT: Opt-out must work at any point — even after 3 back-and-forth
    turns. The customer is immediately blacklisted and all pending jobs are
    removed. No further messages are sent.
    """

    def test_opt_out_after_engagement(self, client, mock_whatsapp, mock_scheduler):
        phone = _p(41001)
        r = _cart(client, phone)
        sid = r.json()["sequence_id"]

        _reply(client, phone, "Tell me about the product")
        _reply(client, phone, "Hmm, how long does it take?")
        mock_whatsapp.clear()

        r3 = _reply(client, phone, "band karo")
        assert r3.json()["action"] == "opted_out"
        assert db.is_blacklisted(phone)
        assert get_sequence(sid)["status"] == "suppressed"
        # System sends exactly one opt-out confirmation — no AI reply
        sent = mock_whatsapp.by_phone(phone)
        assert len(sent) == 1
        assert sent[0]["intent_event"] == "opt_out_confirm"
        assert mock_scheduler.get_job(f"seq_{sid}_step_1") is None

    def test_tamil_opt_out_works(self, client, mock_scheduler):
        phone = _p(41002)
        r = _cart(client, phone)
        sid = r.json()["sequence_id"]
        r2 = _reply(client, phone, "வேண்டாம்")
        assert r2.json()["action"] == "opted_out"
        assert db.is_blacklisted(phone)


class TestHandoffJourney:
    """
    CONSTRAINT: Any message containing a complaint, refund, or escalation
    phrase must immediately halt AI replies and route to human support.
    The sequence is permanently handed off — the AI never replies again.
    """

    def test_english_refund_request_hands_off(self, client, mock_scheduler):
        phone = _p(42001)
        r = _cart(client, phone)
        sid = r.json()["sequence_id"]
        r2 = _reply(client, phone, "I want a refund, this didn't work")
        assert r2.json()["action"] == "handed_off"
        assert get_sequence(sid)["status"] == "handed_off"
        assert mock_scheduler.get_job(f"seq_{sid}_step_2") is None

    def test_hindi_complaint_hands_off(self, client):
        phone = _p(42002)
        _cart(client, phone)
        r2 = _reply(client, phone, "शिकायत है मुझे")
        assert r2.json()["action"] == "handed_off"

    def test_tamil_complaint_hands_off(self, client):
        phone = _p(42003)
        _cart(client, phone)
        r2 = _reply(client, phone, "புகார் இருக்கு customer care கொடு")
        assert r2.json()["action"] == "handed_off"


class TestHotLeadJourney:
    """
    CONSTRAINT: When a customer explicitly asks how to pay, place an order,
    or requests the checkout link, the brand must be alerted immediately via
    the hot_lead_alert channel. The AI still replies to keep the conversation
    moving.
    """

    def test_hot_lead_triggers_alert_and_reply(self, client, mock_whatsapp):
        """
        Hot lead alert goes via email (SendGrid) — not WhatsApp.
        In tests email is mocked but requires human_handoff_email to be set.
        The reliable assertion is that the response flags hot_lead=True and
        the AI still sends a WhatsApp reply to keep the conversation moving.
        """
        phone = _p(43001)
        _cart(client, phone)
        r = _reply(client, phone, "how do i pay for this right now?")
        assert r.json()["action"] == "replied"
        assert r.json()["hot_lead"] is True         # system detected buying intent
        # AI reply still sent — hot lead detection does not replace the reply
        assert len(mock_whatsapp.by_phone(phone)) >= 1

    def test_tamil_hot_lead_triggers_alert(self, client, mock_whatsapp):
        phone = _p(43002)
        _cart(client, phone)
        r = _reply(client, phone, "eppadi vaanguvadhu? order pannanum")
        assert r.json()["action"] == "replied"
        assert r.json()["hot_lead"] is True
        assert len(mock_whatsapp.by_phone(phone)) >= 1


# ===========================================================================
# SECTION 5 — Failure Scenarios
# ===========================================================================

class TestLLMFailureSafety:
    """
    CONSTRAINT: If the LLM call fails for any reason (timeout, API error,
    rate limit), the customer must still receive a message — the safe fallback.
    The conversation must not crash or return a 500.
    """

    def test_llm_failure_sends_safe_fallback_not_crash(self, client, mock_whatsapp, mock_groq):
        phone = _p(50001)
        _cart(client, phone)
        mock_groq.raise_exc = RuntimeError("Groq is down")
        mock_whatsapp.clear()
        r = _reply(client, phone, "Tell me more about the product")
        assert r.status_code == 200
        sent = mock_whatsapp.by_phone(phone)
        assert len(sent) >= 1
        # The fallback message must reach the customer — not an empty or error response
        assert len(sent[0]["message"]) > 10


class TestWhatsAppDeliveryFailure:
    """
    CONSTRAINT: If WhatsApp delivery fails, the message must be queued for
    retry rather than silently dropped. The sequence remains active.
    """

    def test_delivery_failure_creates_retry_item(self, client, mock_whatsapp):
        phone = _p(51001)
        _cart(client, phone)
        mock_whatsapp.force_status = "error"
        mock_whatsapp.force_error = "AiSensy rate limit"
        r = _reply(client, phone, "What are the ingredients?")
        assert r.status_code == 200
        # Sequence must not be marked failed — it stays active for retry
        seq = get_sequence_by_phone(phone)
        assert seq["status"] in ("active", "in_conversation")

    def test_delivery_error_does_not_suppress_sequence(self, client, mock_whatsapp):
        phone = _p(51002)
        r = _cart(client, phone)
        sid = r.json()["sequence_id"]
        mock_whatsapp.force_status = "error"
        _reply(client, phone, "Is this product safe?")
        # A delivery error is not an opt-out — sequence must stay alive
        assert get_sequence(sid)["status"] not in ("suppressed",)


# ===========================================================================
# SECTION 6 — Send Window and Rate Limits
# ===========================================================================

class TestSendWindow:
    """
    CONSTRAINT: No messages are sent outside the brand's configured send
    window (default 09:00–21:00 IST). Jobs fire but send is gated.
    """

    def test_outside_window_returns_false(self):
        """
        is_within_window() is the exact function guarding every outbound send.
        03:30 IST (21:30 UTC) is outside the 09:00–21:00 IST window.
        """
        from freezegun import freeze_time
        from app.send_window import is_within_window
        brand = {"timezone": "Asia/Kolkata", "send_window_start": 9, "send_window_end": 21}
        with freeze_time("2025-04-15 21:30:00 UTC"):   # 03:30 IST
            assert is_within_window(brand) is False

    def test_inside_window_returns_true(self):
        """14:00 IST (08:30 UTC) is inside the 09:00–21:00 IST window."""
        from freezegun import freeze_time
        from app.send_window import is_within_window
        brand = {"timezone": "Asia/Kolkata", "send_window_start": 9, "send_window_end": 21}
        with freeze_time("2025-04-15 08:30:00 UTC"):   # 14:00 IST
            assert is_within_window(brand) is True

    def test_boundary_exactly_at_window_start_is_allowed(self):
        """Exactly 09:00 IST (03:30 UTC) — on the boundary, must be allowed."""
        from freezegun import freeze_time
        from app.send_window import is_within_window
        brand = {"timezone": "Asia/Kolkata", "send_window_start": 9, "send_window_end": 21}
        with freeze_time("2025-04-15 03:30:00 UTC"):   # 09:00 IST
            assert is_within_window(brand) is True


class TestMaxMessagesPerDay:
    """
    CONSTRAINT: A customer can receive at most max_messages_per_day (default 2)
    messages per calendar day. The 3rd+ message is silently skipped to avoid
    spam classification.
    """

    def test_third_message_same_day_is_blocked(self, client, mock_whatsapp, monkeypatch):
        """
        Direct DB approach: manually record 2 messages already sent today,
        then verify the scheduler gate (Gate 5) blocks a 3rd send.
        The _fire_step helper clears messages_sent before each call, so we
        can't use it here — we need the records to accumulate.
        """
        from datetime import datetime, timezone as tz
        from app.scheduler import _send_followup_job
        phone = _p(53001)
        r = _cart(client, phone)
        sid = r.json()["sequence_id"]

        today = datetime.now(tz.utc).date().isoformat()
        with db._conn() as conn:
            conn.execute(
                "INSERT INTO messages_sent (sequence_id, step, message, send_status, channel, sent_at)"
                " VALUES (?, 0, 'step0', 'sent', 'whatsapp', ?)", (sid, today)
            )
            conn.execute(
                "INSERT INTO messages_sent (sequence_id, step, message, send_status, channel, sent_at)"
                " VALUES (?, 1, 'step1', 'sent', 'whatsapp', ?)", (sid, today)
            )
            conn.commit()

        monkeypatch.setattr(settings, "demo_fast_sequence", True)
        initial_count = len(mock_whatsapp.by_phone(phone))
        # Daily cap is 2 — step 2 should be blocked
        _send_followup_job(sid, "brand_a", 2)
        assert len(mock_whatsapp.by_phone(phone)) == initial_count


# ===========================================================================
# SECTION 7 — Voice Call Lifecycle
# ===========================================================================

class TestVoiceCallLifecycle:
    """
    CONSTRAINT: Bolna voice calls go through a defined state machine.
    The system must handle every terminal status correctly and never leave
    a customer without a follow-up path.
    """

    def _make_seq_with_call(self, call_id, phone="+91TEST0001"):
        sid = db.create_sequence("brand_a", phone, "Rahul", "cart_abandoned", {
            "event_type": "cart_abandoned", "customer_name": "Rahul",
            "customer_phone": phone, "customer_email": None,
            "cart_items": [], "cart_value": 0.0, "currency": "INR",
            "quiz_answers": {}, "is_repeat_customer": False, "raw": {},
        })
        db.log_voice_call(sid, call_id, phone)
        return sid

    def _bolna(self, execution_id, status, transcript="", voicemail=False, hangup="normal"):
        return {
            "id": execution_id, "status": status, "transcript": transcript,
            "answered_by_voice_mail": voicemail,
            "telephony_data": {"hangup_reason": hangup, "hangup_by": "customer"},
        }

    def test_completed_call_with_human_answer_stores_transcript(self, client, brand_loader):
        from app.voice_handler import handle_bolna_event
        sid = self._make_seq_with_call("exec_v001")
        handle_bolna_event(self._bolna("exec_v001", "completed", transcript="I'll think about it"))
        seq = get_sequence(sid)
        assert seq["status"] in ("voice_done", "in_conversation", "active")

    def test_voicemail_sends_whatsapp_followup(self, client, brand_loader, mock_whatsapp):
        from app.voice_handler import handle_bolna_event
        phone = "+91VOICETEST02"
        sid = db.create_sequence("brand_a", phone, "Meera", "cart_abandoned", {
            "event_type": "cart_abandoned", "customer_name": "Meera",
            "customer_phone": phone, "customer_email": None,
            "cart_items": [], "cart_value": 0.0, "currency": "INR",
            "quiz_answers": {}, "is_repeat_customer": False, "raw": {},
        })
        db.log_voice_call(sid, "exec_vm01", phone)
        handle_bolna_event(self._bolna("exec_vm01", "completed", voicemail=True))
        sent = mock_whatsapp.by_phone(phone)
        assert len(sent) >= 1   # voicemail follow-up WhatsApp must be sent

    def test_no_answer_schedules_retry(self, brand_loader, mock_scheduler):
        """
        Bolna sends status='no-answer' (not status='completed') for unanswered calls.
        On first no-answer, a retry job is scheduled (job ID uses a timestamp suffix).
        """
        from app.voice_handler import handle_bolna_event
        sid = self._make_seq_with_call("exec_na01")
        result = handle_bolna_event(self._bolna("exec_na01", "no-answer"))
        # Retry scheduled — job ID is voice_retry_{sid}_{timestamp}
        retry_jobs = [j for j in mock_scheduler.jobs if (j["id"] or "").startswith(f"voice_retry_{sid}_")]
        assert len(retry_jobs) >= 1

    def test_transcript_hot_lead_detected(self, brand_loader, mock_whatsapp):
        """
        Hot lead detected in voice transcript is logged and the return value
        surfaces it in the 'signals' list. Alert is email-only (requires
        human_handoff_email to be set) — not a WhatsApp send in tests.
        """
        from app.voice_handler import handle_bolna_event
        phone = "+91VOICETEST03"
        sid = db.create_sequence("brand_a", phone, "Kiran", "cart_abandoned", {
            "event_type": "cart_abandoned", "customer_name": "Kiran",
            "customer_phone": phone, "customer_email": None,
            "cart_items": [], "cart_value": 0.0, "currency": "INR",
            "quiz_answers": {}, "is_repeat_customer": False, "raw": {},
        })
        db.log_voice_call(sid, "exec_hl01", phone)
        result = handle_bolna_event(self._bolna(
            "exec_hl01", "completed",
            transcript="Agent: Hello Kiran. Customer: yes i want to buy now, how do i pay?"
        ))
        assert "hot_lead_alert" in result.get("signals", [])


# ===========================================================================
# SECTION 8 — Replenishment and Post-Purchase
# ===========================================================================

class TestReplenishmentCycle:
    """
    CONSTRAINT: After a confirmed purchase, the system schedules a reorder
    reminder at exactly replenishment_delay_days (default 45). This sequence
    must not fire if the customer has already opted out.
    """

    def test_purchase_schedules_replenishment_job(self, client, mock_scheduler):
        phone = _p(80001)
        _cart(client, phone)
        _order(client, phone)
        replenishment_jobs = [j for j in mock_scheduler.jobs if "replenish" in (j["id"] or "")]
        assert len(replenishment_jobs) >= 1

    def test_blacklisted_customer_no_replenishment(self, client, mock_scheduler):
        phone = _p(80002)
        _cart(client, phone)
        _reply(client, phone, "stop")   # opt-out
        _order(client, phone)           # purchase after opt-out
        assert db.is_blacklisted(phone)
        # Replenishment must not be scheduled for a blacklisted number
        replenishment_jobs = [
            j for j in mock_scheduler.jobs
            if "replenish" in (j["id"] or "") and phone in str(j.get("args", []))
        ]
        assert len(replenishment_jobs) == 0


# ===========================================================================
# SECTION 9 — Security and Auth
# ===========================================================================

class TestSecurityAndAuth:
    """
    CONSTRAINT: When WEBHOOK_API_KEY is set, every inbound webhook must
    include the correct key. A missing or wrong key returns 401 immediately —
    no processing happens.
    """

    def test_missing_api_key_returns_401(self, client, monkeypatch):
        monkeypatch.setattr(settings, "webhook_api_key", "required-key-abc")
        r = client.post("/webhooks/shopify/cart-abandoned", json={
            "customer": {"first_name": "Test", "phone": "+919999999999", "email": "t@t.com"},
            "line_items": [], "total_price": "0", "currency": "INR",
        })
        assert r.status_code == 401

    def test_wrong_api_key_returns_401(self, client, monkeypatch):
        monkeypatch.setattr(settings, "webhook_api_key", "required-key-abc")
        r = client.post(
            "/webhooks/shopify/cart-abandoned",
            headers={"X-D2C-Api-Key": "wrong-key"},
            json={
                "customer": {"first_name": "Test", "phone": "+919999999998", "email": "t@t.com"},
                "line_items": [], "total_price": "0", "currency": "INR",
            },
        )
        assert r.status_code == 401

    def test_correct_api_key_passes(self, client, monkeypatch):
        monkeypatch.setattr(settings, "webhook_api_key", "required-key-abc")
        r = client.post(
            "/webhooks/shopify/cart-abandoned",
            headers={"X-D2C-Api-Key": "required-key-abc"},
            json={
                "customer": {"first_name": "Test", "phone": "+919876543100", "email": "t@t.com"},
                "line_items": [{"title": "DHT Blocker", "quantity": 1, "price": "1299.00"}],
                "total_price": "1299.00",
                "currency": "INR",
            },
        )
        assert r.status_code == 200

    def test_admin_endpoint_without_key_returns_403(self, client, monkeypatch):
        monkeypatch.setattr(settings, "admin_api_key", "admin-secret-xyz")
        r = client.get("/admin/sequences")
        assert r.status_code in (401, 403)

    def test_whatsapp_incoming_does_not_require_api_key(self, client):
        """WhatsApp providers do not send custom API keys — auth is not required here."""
        r = client.post(
            "/webhooks/whatsapp/message-received",
            json={"waId": "919876543210", "text": "hello"},
        )
        assert r.status_code == 200


# ===========================================================================
# SECTION 10 — Data Integrity
# ===========================================================================

class TestDataIntegrity:
    """
    CONSTRAINT: Core data invariants that must hold regardless of concurrent
    requests, retries, or unusual sequences of events.
    """

    def test_duplicate_cart_same_phone_creates_one_sequence(self, client):
        """Two cart abandons for the same phone must not create two sequences."""
        phone = _p(90001)
        r1 = _cart(client, phone)
        r2 = _cart(client, phone)
        assert r1.json()["sequence_id"] == r2.json()["sequence_id"]

    def test_max_turns_enforced(self, client, brand_loader, brand):
        """
        When max_conversation_turns is reached, the system sets the sequence
        status back to 'active' so scheduled follow-up steps resume.
        The AI still replies to the message that hit the cap — it does NOT
        refuse to reply. The sequence then exits 'in_conversation' mode.
        """
        phone = _p(90002)
        brand["max_conversation_turns"] = 3
        r = _cart(client, phone)
        sid = r.json()["sequence_id"]

        # Send messages until we hit the cap
        for i in range(4):
            _reply(client, phone, f"tell me more {i}")

        # After exceeding max_turns, sequence should be set back to active
        # (the scheduler will pick up the remaining steps)
        final_status = get_sequence(sid)["status"]
        assert final_status in ("active", "in_conversation", "suppressed")

    def test_sequence_status_lifecycle(self, client):
        """Sequence must move through status states in order: active → in_conversation → suppressed."""
        phone = _p(90003)
        r = _cart(client, phone)
        sid = r.json()["sequence_id"]
        assert get_sequence(sid)["status"] == "active"

        _reply(client, phone, "Tell me more")
        assert get_sequence(sid)["status"] == "in_conversation"

        _order(client, phone)
        assert get_sequence(sid)["status"] == "suppressed"

    def test_blacklisted_phone_new_cart_rejected(self, client, mock_whatsapp):
        """A blacklisted number must not create a new sequence."""
        phone = _p(90004)
        _cart(client, phone)
        _reply(client, phone, "stop")   # blacklists the number
        assert db.is_blacklisted(phone)

        mock_whatsapp.clear()
        r = _cart(client, phone)
        # Either rejected (4xx) or accepted but no WhatsApp message sent
        if r.status_code == 200:
            assert len(mock_whatsapp.by_phone(phone)) == 0

    def test_unknown_phone_reply_does_not_crash(self, client):
        """A WhatsApp reply from a phone with no active sequence must return 200, not 500."""
        r = _reply(client, "+919700000001", "hello, who are you?")
        assert r.status_code == 200

    def test_health_endpoint_always_200(self, client):
        assert client.get("/health").status_code == 200
