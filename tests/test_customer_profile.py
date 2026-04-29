"""Unit tests for customer_profile — language register, ghost profile, reply enrichment."""

import pytest

from app.customer_profile import (
    detect_language_register,
    register_to_language_instruction,
    build_ghost_profile,
    update_profile_from_reply,
    update_profile_from_purchase,
)
from app.intent_parser import IntentSignal


# ---------------------------------------------------------------------------
# detect_language_register
# ---------------------------------------------------------------------------

class TestDetectLanguageRegister:
    @pytest.mark.parametrize("text", [
        "Yaar this is bahut achha, matlab kya baat hai",
        "arre bhai theek hai, abhi bata",
        "haan yaar bilkul sahi",
    ])
    def test_hinglish_detected(self, text):
        assert detect_language_register(text) == "hinglish"

    @pytest.mark.parametrize("text", [
        "Kindly provide further details regarding the product.",
        "I would like to inquire about the order, please.",
    ])
    def test_formal_english_detected(self, text):
        assert detect_language_register(text) == "formal_english"

    @pytest.mark.parametrize("text", [
        "tbh idk lol gonna pass",
        "ngl this lowkey vibes fr",
        "bruh imo this is legit gonna work",
    ])
    def test_casual_english_detected(self, text):
        assert detect_language_register(text) == "casual_english"

    def test_native_script_devanagari(self):
        assert detect_language_register("नमस्ते, यह बहुत अच्छा है।") == "native_script"

    def test_native_script_tamil(self):
        assert detect_language_register("வணக்கம்") == "native_script"

    def test_hindi_romanised_with_two_markers(self):
        # Need >=2 native romanised markers like "kya hai", "kaise"
        assert detect_language_register("kya hai yeh, kaise milega bhai") == "hindi_romanised"

    def test_default_indian_english(self):
        assert detect_language_register("Hello, can you tell me more?") == "indian_english"

    def test_one_hinglish_marker_falls_through(self):
        # Single marker is below threshold (need >=2) → indian_english
        assert detect_language_register("Hello yaar") == "indian_english"

    def test_empty_string(self):
        assert detect_language_register("") == "indian_english"

    def test_emoji_only(self):
        assert detect_language_register("👍🔥💯") == "indian_english"

    def test_mixed_script_native_wins(self):
        # Devanagari char present → native_script regardless of latin markers
        assert detect_language_register("yaar बहुत") == "native_script"


# ---------------------------------------------------------------------------
# register_to_language_instruction
# ---------------------------------------------------------------------------

class TestRegisterInstruction:
    @pytest.mark.parametrize("register", [
        "native_script", "hindi_romanised", "hinglish",
        "formal_english", "casual_english", "indian_english",
    ])
    def test_all_known_registers_return_string(self, register):
        s = register_to_language_instruction(register)
        assert isinstance(s, str)
        assert len(s) > 10

    def test_unknown_register_falls_back(self):
        s = register_to_language_instruction("klingon")
        assert "Indian English" in s


# ---------------------------------------------------------------------------
# build_ghost_profile
# ---------------------------------------------------------------------------

def _intent(**kw):
    base = dict(
        event_type="cart_abandoned",
        customer_name="X",
        customer_phone="+91",
        customer_email=None,
        cart_items=[],
        cart_value=0.0,
        currency="INR",
        quiz_answers={},
        is_repeat_customer=False,
    )
    base.update(kw)
    return IntentSignal(**base)


class TestGhostProfilePurchasingPower:
    def test_high(self):
        assert build_ghost_profile(_intent(cart_value=3500))["purchasing_power"] == "high"

    def test_medium(self):
        assert build_ghost_profile(_intent(cart_value=2000))["purchasing_power"] == "medium"

    def test_budget(self):
        assert build_ghost_profile(_intent(cart_value=500))["purchasing_power"] == "budget_conscious"

    def test_unknown(self):
        assert build_ghost_profile(_intent(cart_value=0))["purchasing_power"] == "unknown"


class TestGhostProfileDecisionStyle:
    def test_researcher_when_quiz_present(self):
        assert build_ghost_profile(_intent(quiz_answers={"concern": "thinning"}))["decision_style"] == "researcher"

    def test_decisive_with_three_items(self):
        items = [{"title": f"P{i}", "quantity": 1, "price": 100} for i in range(3)]
        assert build_ghost_profile(_intent(cart_items=items))["decision_style"] == "decisive"

    def test_browser_default(self):
        assert build_ghost_profile(_intent())["decision_style"] == "browser"


class TestGhostProfileLifeStage:
    @pytest.mark.parametrize("band,expected", [
        ("under_25", "young_adult"),
        ("25_35",    "working_adult"),
        ("35_45",    "established_adult"),
        ("45_plus",  "mature_adult"),
        ("",         "unknown"),
    ])
    def test_life_stage_mapping(self, band, expected):
        intent = _intent(quiz_answers={"age_band": band})
        assert build_ghost_profile(intent)["life_stage"] == expected


class TestGhostProfileConcernUrgency:
    def test_chronic_year(self):
        intent = _intent(quiz_answers={"duration_of_concern": "2 years"})
        assert build_ghost_profile(intent)["concern_urgency"] == "chronic"

    def test_chronic_long(self):
        intent = _intent(quiz_answers={"duration_of_concern": "long time"})
        assert build_ghost_profile(intent)["concern_urgency"] == "chronic"

    def test_moderate_month(self):
        intent = _intent(quiz_answers={"duration_of_concern": "few months"})
        assert build_ghost_profile(intent)["concern_urgency"] == "moderate"

    def test_recent_default(self):
        assert build_ghost_profile(_intent())["concern_urgency"] == "recent"


class TestGhostProfileTrustAndSkepticism:
    def test_trust_established_for_repeat(self):
        intent = _intent(is_repeat_customer=True)
        assert build_ghost_profile(intent)["trust_level"] == "established"

    def test_trust_cautious_for_researcher(self):
        intent = _intent(quiz_answers={"concern": "x"})
        p = build_ghost_profile(intent)
        assert p["trust_level"] == "cautious"

    def test_trust_neutral_default(self):
        assert build_ghost_profile(_intent())["trust_level"] == "neutral"

    def test_skepticism_high_chronic_first_time(self):
        intent = _intent(quiz_answers={"duration_of_concern": "5 years"})
        assert build_ghost_profile(intent)["skepticism"] == "high"

    def test_skepticism_medium_first_time_non_chronic(self):
        assert build_ghost_profile(_intent())["skepticism"] == "medium"

    def test_skepticism_low_repeat(self):
        intent = _intent(is_repeat_customer=True)
        assert build_ghost_profile(intent)["skepticism"] == "low"


class TestGhostProfileCart:
    def test_item_count_and_titles(self):
        items = [
            {"title": "DHT Blocker", "quantity": 1, "price": 100},
            {"title": "Scalp Serum", "quantity": 1, "price": 200},
        ]
        p = build_ghost_profile(_intent(cart_items=items))
        assert p["cart_item_count"] == 2
        assert "DHT Blocker" in p["cart_product_titles"]
        assert "Scalp Serum" in p["cart_product_titles"]

    def test_empty_cart(self):
        p = build_ghost_profile(_intent())
        assert p["cart_item_count"] == 0
        assert p["cart_product_titles"] == []


# ---------------------------------------------------------------------------
# update_profile_from_reply (integration with DB)
# ---------------------------------------------------------------------------

class TestUpdateProfileFromReply:
    def test_creates_profile_and_sets_register(self, brand_loader):
        update_profile_from_reply("+9199", "demo", "Yaar bhai bahut achha matlab")
        from app.db import get_customer_profile
        prof = get_customer_profile("+9199", "demo")
        assert prof is not None
        assert prof["language_style"] == "hinglish"

    def test_objection_price_detected(self, brand_loader):
        update_profile_from_reply("+9199", "demo", "It is too expensive for me")
        from app.db import get_customer_profile
        prof = get_customer_profile("+9199", "demo")
        assert "price" in prof["objections_seen"]

    def test_objection_efficacy_detected(self, brand_loader):
        update_profile_from_reply("+9199", "demo", "Does it actually work?")
        from app.db import get_customer_profile
        prof = get_customer_profile("+9199", "demo")
        assert "efficacy" in prof["objections_seen"]

    def test_objection_competitor_detected(self, brand_loader):
        update_profile_from_reply("+9199", "demo", "Mamaearth is cheaper than this")
        from app.db import get_customer_profile
        prof = get_customer_profile("+9199", "demo")
        assert "competitor" in prof["objections_seen"]

    def test_sentiment_positive(self, brand_loader):
        update_profile_from_reply("+9199", "demo", "Sounds great, very interested and helpful")
        from app.db import get_customer_profile
        prof = get_customer_profile("+9199", "demo")
        assert prof["sentiment_log"][-1] == "positive"

    def test_sentiment_negative(self, brand_loader):
        update_profile_from_reply("+9199", "demo", "no, this is fake and useless waste of time")
        from app.db import get_customer_profile
        prof = get_customer_profile("+9199", "demo")
        assert prof["sentiment_log"][-1] == "negative"

    def test_multiple_replies_appends_sentiment_log(self, brand_loader):
        update_profile_from_reply("+9199", "demo", "great helpful nice")
        update_profile_from_reply("+9199", "demo", "no fake bad")
        from app.db import get_customer_profile
        prof = get_customer_profile("+9199", "demo")
        assert prof["sentiment_log"][-2:] == ["positive", "negative"]


# ---------------------------------------------------------------------------
# update_profile_from_purchase
# ---------------------------------------------------------------------------

class TestUpdateProfileFromPurchase:
    def test_records_purchase(self, brand_loader):
        update_profile_from_purchase("+9100", "demo", 1299.0,
                                     [{"title": "DHT Blocker"}, {"title": "Scalp Serum"}])
        from app.db import get_customer_profile
        prof = get_customer_profile("+9100", "demo")
        assert prof["purchase_count"] == 1
        assert prof["total_spent"] == 1299.0
        assert "DHT Blocker" in prof["product_history"]
        assert "Scalp Serum" in prof["product_history"]

    def test_purchase_with_empty_titles_skipped(self, brand_loader):
        update_profile_from_purchase("+9100", "demo", 100.0, [{"title": ""}, {"title": "X"}])
        from app.db import get_customer_profile
        prof = get_customer_profile("+9100", "demo")
        # empty titles filtered out
        assert prof["product_history"] == ["X"]
