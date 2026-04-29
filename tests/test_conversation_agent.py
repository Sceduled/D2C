"""Unit tests for conversation_agent — signal classifiers, language detection, reply generation."""

import pytest

from app.conversation_agent import (
    is_opt_out,
    needs_handoff,
    is_hot_lead,
    detect_language,
    generate_reply,
    generate_conversation_brief,
    OPT_OUT_KEYWORDS,
    HANDOFF_PHRASES,
    HOT_LEAD_SIGNALS,
    _SAFE_FALLBACK,
)


# ---------------------------------------------------------------------------
# is_opt_out — strict equality after strip+lower
# ---------------------------------------------------------------------------

class TestIsOptOut:
    @pytest.mark.parametrize("kw", list(OPT_OUT_KEYWORDS))
    def test_all_keywords_match(self, kw):
        assert is_opt_out(kw) is True

    def test_uppercase_matches(self):
        assert is_opt_out("STOP") is True

    def test_mixed_case_matches(self):
        assert is_opt_out("UnSubScribe") is True

    def test_with_whitespace(self):
        assert is_opt_out("   stop   ") is True

    def test_inside_sentence_does_not_match(self):
        # exact-equality semantics
        assert is_opt_out("please stop sending these") is False

    def test_unrelated_text(self):
        assert is_opt_out("hello") is False

    def test_empty_string(self):
        assert is_opt_out("") is False


# ---------------------------------------------------------------------------
# needs_handoff
# ---------------------------------------------------------------------------

class TestNeedsHandoff:
    @pytest.mark.parametrize("phrase", HANDOFF_PHRASES)
    def test_each_phrase_triggers(self, phrase):
        assert needs_handoff(f"Hi, I want a {phrase} please") is True

    def test_case_insensitive(self):
        assert needs_handoff("I want a REFUND now") is True

    def test_no_handoff_for_normal_message(self):
        assert needs_handoff("Tell me more about the product") is False

    def test_empty_string(self):
        assert needs_handoff("") is False


# ---------------------------------------------------------------------------
# is_hot_lead
# ---------------------------------------------------------------------------

class TestIsHotLead:
    @pytest.mark.parametrize("signal", HOT_LEAD_SIGNALS)
    def test_each_signal_triggers(self, signal):
        assert is_hot_lead(f"Hey {signal} now") is True

    def test_case_insensitive(self):
        assert is_hot_lead("HOW DO I PAY") is True

    def test_no_signal(self):
        assert is_hot_lead("just thinking about it") is False

    def test_question_about_ingredients_not_hot(self):
        assert is_hot_lead("what are the ingredients") is False


# ---------------------------------------------------------------------------
# detect_language — Unicode script ranges
# ---------------------------------------------------------------------------

class TestDetectLanguage:
    def test_hindi(self):
        assert detect_language("नमस्ते") == "Hindi"

    def test_bengali(self):
        assert detect_language("আমি ভালো") == "Bengali"

    def test_tamil(self):
        assert detect_language("வணக்கம்") == "Tamil"

    def test_telugu(self):
        assert detect_language("నమస్కారం") == "Telugu"

    def test_kannada(self):
        assert detect_language("ನಮಸ್ಕಾರ") == "Kannada"

    def test_malayalam(self):
        assert detect_language("നമസ്കാരം") == "Malayalam"

    def test_gujarati(self):
        assert detect_language("નમસ્તે") == "Gujarati"

    def test_english_returns_none(self):
        assert detect_language("Hello there") is None

    def test_empty_returns_none(self):
        assert detect_language("") is None

    def test_emoji_returns_none(self):
        assert detect_language("👍") is None

    def test_mixed_english_and_hindi_detects_hindi(self):
        assert detect_language("Hello नमस्ते") == "Hindi"


# ---------------------------------------------------------------------------
# generate_reply
# ---------------------------------------------------------------------------

class TestGenerateReply:
    def test_returns_groq_response(self, mock_groq, brand):
        mock_groq.queue("Thanks for asking — here's what I'd suggest.")
        result = generate_reply("Tell me more", [], brand, customer_name="Priya")
        assert result.message == "Thanks for asking — here's what I'd suggest."

    def test_falls_back_when_groq_fails(self, mock_groq, brand):
        mock_groq.raise_exc = RuntimeError("api down")
        result = generate_reply("Tell me more", [], brand, customer_name="Priya")
        assert result.message == _SAFE_FALLBACK

    def test_history_truncated_to_last_10(self, mock_groq, brand):
        mock_groq.queue("ok")
        history = [
            {"role": "customer" if i % 2 == 0 else "assistant", "message": f"msg{i}"}
            for i in range(20)
        ]
        generate_reply("now", history, brand, customer_name="X")
        # last_call_messages has 10 history turns + 1 incoming (system is separate)
        msgs = mock_groq.last_call_messages
        assert len(msgs) == 11

    def test_history_role_mapping(self, mock_groq, brand):
        mock_groq.queue("ok")
        history = [
            {"role": "customer",  "message": "hi"},
            {"role": "assistant", "message": "hello"},
        ]
        generate_reply("ready", history, brand, customer_name="X")
        # chat_messages receives [user(hi), assistant(hello), user(ready)]
        msgs = mock_groq.last_call_messages
        assert msgs[0]["role"] == "user"
        assert msgs[0]["content"] == "hi"
        assert msgs[1]["role"] == "assistant"
        assert msgs[1]["content"] == "hello"
        assert msgs[-1]["content"] == "ready"

    def test_detected_language_used_in_system_prompt(self, mock_groq, brand):
        mock_groq.queue("ok")
        generate_reply("hi", [], brand, customer_name="X", detected_language="Hindi")
        assert "Hindi" in mock_groq.last_call_system

    def test_strategy_block_injected(self, mock_groq, brand):
        mock_groq.queue("ok")
        strategy = {
            "strategy_type": "trust_build",
            "primary_angle": "Honest about why this is different",
            "language_style": "indian_english",
            "tone": "empathetic",
            "urgency": "none",
            "product_focus": [],
            "cross_sell_products": [],
            "what_to_avoid": ["Don't pitch hard"],
            "opening_hook_idea": "honest start",
        }
        generate_reply("hi", [], brand, customer_name="X", strategy=strategy)
        assert "TRUST BUILD" in mock_groq.last_call_system
        assert "Don't pitch hard" in mock_groq.last_call_system

    def test_customer_profile_history_block_injected(self, mock_groq, brand):
        mock_groq.queue("ok")
        profile = {
            "product_history": ["DHT Blocker"],
            "objections_seen": ["price"],
            "total_sessions": 3,
            "what_worked": "honest tone",
        }
        generate_reply("hi", [], brand, customer_name="X", customer_profile=profile)
        assert "DHT Blocker" in mock_groq.last_call_system
        assert "price" in mock_groq.last_call_system
        assert "session 3" in mock_groq.last_call_system
        assert "honest tone" in mock_groq.last_call_system

    def test_no_profile_block_for_first_session_no_history(self, mock_groq, brand):
        mock_groq.queue("ok")
        profile = {"total_sessions": 1, "product_history": [], "objections_seen": []}
        generate_reply("hi", [], brand, customer_name="X", customer_profile=profile)
        assert "CUSTOMER CONTEXT" not in mock_groq.last_call_system

    def test_default_name_when_none(self, mock_groq, brand):
        mock_groq.queue("ok")
        generate_reply("hi", [], brand, customer_name=None)
        assert "there" in mock_groq.last_call_system


# ---------------------------------------------------------------------------
# generate_conversation_brief
# ---------------------------------------------------------------------------

class TestGenerateBrief:
    def test_empty_history_static_string(self, brand):
        out = generate_conversation_brief([], brand, customer_name="Priya", trigger_message="refund")
        assert "Priya" in out
        assert "refund" in out

    def test_groq_response_used(self, mock_groq, brand):
        mock_groq.queue("Brief: customer wants refund.")
        history = [{"role": "customer", "message": "I want a refund now"}]
        out = generate_conversation_brief(history, brand, customer_name="Priya", trigger_message="refund")
        assert out == "Brief: customer wants refund."

    def test_groq_failure_returns_fallback(self, mock_groq, brand):
        mock_groq.raise_exc = RuntimeError("down")
        history = [{"role": "customer", "message": "need help"}]
        out = generate_conversation_brief(history, brand, customer_name="Raj", trigger_message="manager")
        assert "Raj" in out
        assert "manager" in out

    def test_history_capped_at_20(self, mock_groq, brand):
        mock_groq.queue("brief")
        history = [{"role": "customer", "message": f"m{i}"} for i in range(50)]
        generate_conversation_brief(history, brand, customer_name="X", trigger_message="x")
        # generate_conversation_brief uses chat("fast", "", prompt) — prompt is last_call_user
        prompt = mock_groq.last_call_user
        # Only last 20 should appear: m30..m49 in the prompt
        assert "m49" in prompt
        assert "m29" not in prompt
