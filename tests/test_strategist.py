"""Unit tests for strategist — JSON parsing, LLM fallback, rules engine, instruction formatting."""

import json

import pytest

from app.strategist import (
    STRATEGY_TYPES,
    build_strategy,
    _parse_strategy_json,
    _rules_based_strategy,
    strategy_to_instruction,
)
from app.intent_parser import IntentSignal


# Default valid LLM response we can reuse
_VALID_LLM = {
    "strategy_type": "discovery",
    "reasoning": "First-time visitor",
    "primary_angle": "Curious starter",
    "product_focus": ["DHT Blocker"],
    "cross_sell_products": [],
    "what_to_avoid": [],
    "language_style": "indian_english",
    "urgency": "low",
    "tone": "warm",
    "recommended_steps": 3,
    "opening_hook_idea": "What most people don't know",
}


def _intent(**kw):
    base = dict(
        event_type="cart_abandoned",
        customer_name="Priya",
        customer_phone="+91",
        customer_email=None,
        cart_items=[{"title": "DHT Blocker", "quantity": 1, "price": 1299}],
        cart_value=1299.0,
        currency="INR",
        quiz_answers={},
        is_repeat_customer=False,
    )
    base.update(kw)
    return IntentSignal(**base)


# ---------------------------------------------------------------------------
# _parse_strategy_json
# ---------------------------------------------------------------------------

class TestParseStrategyJSON:
    def test_clean_json(self):
        raw = json.dumps(_VALID_LLM)
        parsed = _parse_strategy_json(raw)
        assert parsed["strategy_type"] == "discovery"

    def test_markdown_fenced_json(self):
        raw = "```json\n" + json.dumps(_VALID_LLM) + "\n```"
        assert _parse_strategy_json(raw)["strategy_type"] == "discovery"

    def test_unfenced_markdown(self):
        raw = "```\n" + json.dumps(_VALID_LLM) + "\n```"
        assert _parse_strategy_json(raw)["strategy_type"] == "discovery"

    def test_json_with_leading_text(self):
        raw = "Here is the strategy:\n" + json.dumps(_VALID_LLM)
        assert _parse_strategy_json(raw) is not None

    def test_invalid_json_returns_none(self):
        assert _parse_strategy_json("not json at all") is None

    def test_no_braces_returns_none(self):
        assert _parse_strategy_json("just text 12345") is None

    def test_missing_required_field(self):
        bad = dict(_VALID_LLM)
        del bad["primary_angle"]
        assert _parse_strategy_json(json.dumps(bad)) is None

    def test_missing_strategy_type(self):
        bad = dict(_VALID_LLM)
        del bad["strategy_type"]
        assert _parse_strategy_json(json.dumps(bad)) is None

    def test_missing_optional_lists_filled_in(self):
        bad = dict(_VALID_LLM)
        del bad["cross_sell_products"]
        del bad["product_focus"]
        del bad["what_to_avoid"]
        parsed = _parse_strategy_json(json.dumps(bad))
        assert parsed["cross_sell_products"] == []
        assert parsed["product_focus"] == []
        assert parsed["what_to_avoid"] == []

    def test_non_list_optional_field_replaced(self):
        bad = dict(_VALID_LLM)
        bad["product_focus"] = "single string instead of list"
        parsed = _parse_strategy_json(json.dumps(bad))
        assert parsed["product_focus"] == []


# ---------------------------------------------------------------------------
# build_strategy — LLM path
# ---------------------------------------------------------------------------

class TestBuildStrategyLLM:
    def test_uses_llm_when_valid(self, mock_groq, brand):
        mock_groq.queue(json.dumps(_VALID_LLM))
        strategy = build_strategy(_intent(), {}, brand)
        assert strategy["source"] == "llm"
        assert strategy["strategy_type"] == "discovery"

    def test_falls_back_when_groq_raises(self, mock_groq, brand):
        mock_groq.raise_exc = RuntimeError("network down")
        strategy = build_strategy(_intent(), {}, brand)
        assert strategy["source"] == "rules"

    def test_falls_back_when_invalid_json(self, mock_groq, brand):
        mock_groq.queue("totally not json")
        strategy = build_strategy(_intent(), {}, brand)
        assert strategy["source"] == "rules"

    def test_falls_back_when_missing_required(self, mock_groq, brand):
        mock_groq.queue(json.dumps({"strategy_type": "x"}))
        strategy = build_strategy(_intent(), {}, brand)
        assert strategy["source"] == "rules"

    def test_falls_back_on_empty_response(self, mock_groq, brand):
        mock_groq.queue("")
        strategy = build_strategy(_intent(), {}, brand)
        assert strategy["source"] == "rules"


# ---------------------------------------------------------------------------
# _rules_based_strategy — type selection
# ---------------------------------------------------------------------------

class TestRulesStrategyType:
    def test_re_engage_when_prior_sessions_no_purchase(self, brand):
        profile = {"total_sessions": 3, "purchase_count": 0}
        s = _rules_based_strategy(_intent(), profile, brand)
        assert s["strategy_type"] == "re_engage"

    def test_resell_when_owns_cart_item(self, brand):
        profile = {"purchase_count": 1, "product_history": ["DHT Blocker"]}
        s = _rules_based_strategy(_intent(), profile, brand)
        assert s["strategy_type"] == "resell"

    def test_routine_completion_when_owns_other_product(self, brand):
        intent = _intent(cart_items=[{"title": "Scalp Serum", "quantity": 1, "price": 899}])
        profile = {"purchase_count": 1, "product_history": ["DHT Blocker"]}
        s = _rules_based_strategy(intent, profile, brand)
        assert s["strategy_type"] == "routine_completion"

    def test_trust_build_when_chronic_skeptic(self, brand):
        profile = {"ghost": {"concern_urgency": "chronic", "skepticism": "high"}}
        s = _rules_based_strategy(_intent(), profile, brand)
        assert s["strategy_type"] == "trust_build"

    def test_bundle_push_high_value(self, brand):
        intent = _intent(cart_value=3000)
        s = _rules_based_strategy(intent, {}, brand)
        assert s["strategy_type"] == "bundle_push"

    def test_bundle_push_three_items(self, brand):
        items = [{"title": f"P{i}", "quantity": 1, "price": 100} for i in range(3)]
        intent = _intent(cart_items=items, cart_value=300)
        s = _rules_based_strategy(intent, {}, brand)
        assert s["strategy_type"] == "bundle_push"

    def test_discovery_default(self, brand):
        s = _rules_based_strategy(_intent(), {}, brand)
        assert s["strategy_type"] == "discovery"

    def test_discovery_for_researcher(self, brand):
        profile = {"ghost": {"decision_style": "researcher"}}
        s = _rules_based_strategy(_intent(), profile, brand)
        assert s["strategy_type"] == "discovery"


class TestRulesStrategySteps:
    def test_trust_build_gets_4_steps(self, brand):
        profile = {"ghost": {"concern_urgency": "chronic", "skepticism": "high"}}
        s = _rules_based_strategy(_intent(), profile, brand)
        assert s["recommended_steps"] == 4

    def test_re_engage_gets_4_steps(self, brand):
        profile = {"total_sessions": 5, "purchase_count": 0}
        s = _rules_based_strategy(_intent(), profile, brand)
        assert s["recommended_steps"] == 4

    def test_repeat_resell_gets_2_steps(self, brand):
        intent = _intent(is_repeat_customer=True)
        profile = {"purchase_count": 1, "product_history": ["DHT Blocker"]}
        s = _rules_based_strategy(intent, profile, brand)
        assert s["recommended_steps"] == 2

    def test_default_3_steps(self, brand):
        s = _rules_based_strategy(_intent(), {}, brand)
        assert s["recommended_steps"] == 3


class TestRulesStrategyUrgency:
    def test_urgency_none_default(self, brand):
        s = _rules_based_strategy(_intent(), {}, brand)
        assert s["urgency"] == "none"

    def test_urgency_low_for_high_purchasing_power(self, brand):
        profile = {"ghost": {"purchasing_power": "high"}}
        s = _rules_based_strategy(_intent(), profile, brand)
        assert s["urgency"] == "low"

    def test_price_objection_kills_urgency(self, brand):
        profile = {
            "ghost": {"purchasing_power": "high"},
            "objections_seen": ["price"],
        }
        s = _rules_based_strategy(_intent(), profile, brand)
        assert s["urgency"] == "none"


class TestRulesStrategyAvoid:
    def test_price_objection_avoids_discounts(self, brand):
        profile = {"objections_seen": ["price"]}
        s = _rules_based_strategy(_intent(), profile, brand)
        assert any("price" in a.lower() or "discount" in a.lower() for a in s["what_to_avoid"])

    def test_resell_avoids_pitching(self, brand):
        profile = {"purchase_count": 1, "product_history": ["DHT Blocker"]}
        s = _rules_based_strategy(_intent(), profile, brand)
        assert any("already know" in a for a in s["what_to_avoid"])

    def test_trust_build_avoids_urgency(self, brand):
        profile = {"ghost": {"concern_urgency": "chronic", "skepticism": "high"}}
        s = _rules_based_strategy(_intent(), profile, brand)
        assert any("urgency" in a.lower() or "scarcity" in a.lower() for a in s["what_to_avoid"])

    def test_owned_products_listed_as_avoid(self, brand):
        profile = {"purchase_count": 1, "product_history": ["Scalp Serum"]}
        intent = _intent(cart_items=[{"title": "DHT Blocker", "quantity": 1, "price": 1299}])
        s = _rules_based_strategy(intent, profile, brand)
        assert any("Scalp Serum" in a for a in s["what_to_avoid"])


class TestRulesStrategyCrossSell:
    def test_pairs_with_added_for_cart_item(self, brand):
        # Cart title must contain the product_graph KEY (substring match, case-insensitive).
        # Graph key is "dht_blocker" so the cart title must contain that exact substring.
        intent = _intent(cart_items=[{"title": "dht_blocker tablet", "quantity": 1, "price": 1299}])
        s = _rules_based_strategy(intent, {}, brand)
        assert "scalp_serum" in s["cross_sell_products"]

    def test_skips_pair_if_already_owned(self, brand):
        intent = _intent(cart_items=[{"title": "dht_blocker tablet", "quantity": 1, "price": 1299}])
        profile = {"product_history": ["scalp_serum"]}
        s = _rules_based_strategy(intent, profile, brand)
        assert "scalp_serum" not in s["cross_sell_products"]


class TestRulesStrategyShape:
    def test_all_required_keys_present(self, brand):
        s = _rules_based_strategy(_intent(), {}, brand)
        for key in ("strategy_type", "reasoning", "primary_angle", "product_focus",
                    "cross_sell_products", "what_to_avoid", "language_style",
                    "urgency", "tone", "recommended_steps", "opening_hook_idea"):
            assert key in s

    def test_strategy_type_is_one_of_known(self, brand):
        s = _rules_based_strategy(_intent(), {}, brand)
        assert s["strategy_type"] in STRATEGY_TYPES


# ---------------------------------------------------------------------------
# strategy_to_instruction
# ---------------------------------------------------------------------------

class TestStrategyToInstruction:
    def test_includes_strategy_type(self):
        out = strategy_to_instruction(_VALID_LLM)
        assert "DISCOVERY" in out

    def test_includes_angle_and_tone(self):
        out = strategy_to_instruction(_VALID_LLM)
        assert _VALID_LLM["primary_angle"] in out
        assert "warm" in out

    def test_avoid_block_only_when_present(self):
        s = dict(_VALID_LLM)
        s["what_to_avoid"] = []
        out = strategy_to_instruction(s)
        assert "STRICTLY AVOID" not in out

    def test_avoid_block_listed(self):
        s = dict(_VALID_LLM)
        s["what_to_avoid"] = ["Don't pitch X", "Don't use scarcity"]
        out = strategy_to_instruction(s)
        assert "STRICTLY AVOID" in out
        assert "Don't pitch X" in out

    def test_cross_sell_appears_only_when_present(self):
        s = dict(_VALID_LLM)
        s["cross_sell_products"] = ["scalp_serum"]
        out = strategy_to_instruction(s)
        assert "scalp_serum" in out

    def test_no_urgency_text_for_none(self):
        s = dict(_VALID_LLM)
        s["urgency"] = "none"
        out = strategy_to_instruction(s)
        assert "do NOT create artificial urgency" in out
