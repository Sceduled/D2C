"""
Phase 2 — Strategist Brain Tests (35 tests)

Covers:
  - All 8 strategy types via rules-based path
  - Steps, urgency, avoid-list, cross-sell logic
  - LLM path: valid JSON, markdown fences, missing fields, bad JSON, exception, empty
  - strategy_to_instruction output
  - Data-driven path: learning context injection, derive_segment format
"""
import json
import pytest

from app.strategist import (
    _rules_based_strategy,
    _parse_strategy_json,
    build_strategy,
    strategy_to_instruction,
)
from app.learning import derive_segment


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _profile(**kwargs) -> dict:
    """Minimal customer profile with optional overrides."""
    base = {
        "product_history": [],
        "purchase_count": 0,
        "objections_seen": [],
        "sentiment_log": [],
        "total_sessions": 0,
        "total_spent": 0,
        "language_style": "indian_english",
        "ghost": {},
        "what_worked": None,
        "what_didnt_work": None,
    }
    base.update(kwargs)
    return base


def _valid_strategy_json(**overrides) -> str:
    """Return a valid LLM strategy JSON string."""
    base = {
        "strategy_type": "trust_build",
        "primary_angle": "Honest approach",
        "language_style": "indian_english",
        "product_focus": [],
        "cross_sell_products": [],
        "what_to_avoid": [],
        "urgency": "none",
        "tone": "empathetic",
        "recommended_steps": 4,
        "opening_hook_idea": "Here is why this is different",
        "reasoning": "Customer is skeptical",
    }
    base.update(overrides)
    return json.dumps(base)


# ===========================================================================
# Rules-Based Strategy Selection
# ===========================================================================

class TestRulesBasedStrategy:

    def test_first_timer_gets_discovery(self, make_intent, brand):
        intent = make_intent()
        profile = _profile(total_sessions=0, purchase_count=0)
        result = _rules_based_strategy(intent, profile, brand)
        assert result["strategy_type"] == "discovery"

    def test_cold_lead_gets_re_engage(self, make_intent, brand):
        """Sessions > 1 with zero purchases → re_engage."""
        intent = make_intent()
        profile = _profile(total_sessions=2, purchase_count=0)
        result = _rules_based_strategy(intent, profile, brand)
        assert result["strategy_type"] == "re_engage"

    def test_existing_customer_abandoned_different_product_gets_routine_completion(
        self, make_intent, brand
    ):
        intent = make_intent(
            cart_items=[{"title": "Scalp Serum", "quantity": 1, "price": 899, "variant": None}]
        )
        profile = _profile(purchase_count=1, product_history=["DHT Blocker Tablet"])
        result = _rules_based_strategy(intent, profile, brand)
        assert result["strategy_type"] == "routine_completion"

    def test_existing_customer_abandoned_owned_product_gets_resell(
        self, make_intent, brand
    ):
        """Customer owns DHT Blocker and abandoned it again → restock."""
        intent = make_intent(
            cart_items=[{"title": "DHT Blocker Tablet", "quantity": 1, "price": 1299, "variant": None}]
        )
        profile = _profile(purchase_count=1, product_history=["DHT Blocker Tablet"])
        result = _rules_based_strategy(intent, profile, brand)
        assert result["strategy_type"] == "resell"

    def test_chronic_skeptic_gets_trust_build(self, make_intent, brand):
        intent = make_intent()
        profile = _profile(
            total_sessions=0, purchase_count=0,
            ghost={"concern_urgency": "chronic", "skepticism": "high"},
        )
        result = _rules_based_strategy(intent, profile, brand)
        assert result["strategy_type"] == "trust_build"

    def test_high_cart_value_gets_bundle_push(self, make_intent, brand):
        intent = make_intent(cart_value=2600)
        profile = _profile()
        result = _rules_based_strategy(intent, profile, brand)
        assert result["strategy_type"] == "bundle_push"

    def test_three_cart_items_gets_bundle_push(self, make_intent, brand):
        intent = make_intent(
            cart_items=[
                {"title": "A", "quantity": 1, "price": 500, "variant": None},
                {"title": "B", "quantity": 1, "price": 500, "variant": None},
                {"title": "C", "quantity": 1, "price": 500, "variant": None},
            ],
            cart_value=1500,
        )
        profile = _profile()
        result = _rules_based_strategy(intent, profile, brand)
        assert result["strategy_type"] == "bundle_push"

    def test_researcher_decision_style_gets_discovery(self, make_intent, brand):
        intent = make_intent()
        profile = _profile(ghost={"decision_style": "researcher"})
        result = _rules_based_strategy(intent, profile, brand)
        assert result["strategy_type"] == "discovery"

    # ---- Steps ----

    def test_trust_build_gets_4_steps(self, make_intent, brand):
        intent = make_intent()
        profile = _profile(ghost={"concern_urgency": "chronic", "skepticism": "high"})
        result = _rules_based_strategy(intent, profile, brand)
        assert result["recommended_steps"] == 4

    def test_re_engage_gets_4_steps(self, make_intent, brand):
        intent = make_intent()
        profile = _profile(total_sessions=2, purchase_count=0)
        result = _rules_based_strategy(intent, profile, brand)
        assert result["recommended_steps"] == 4

    def test_resell_repeat_customer_gets_2_steps(self, make_intent, brand):
        intent = make_intent(
            is_repeat_customer=True,
            cart_items=[{"title": "DHT Blocker Tablet", "quantity": 1, "price": 1299, "variant": None}],
        )
        profile = _profile(purchase_count=1, product_history=["DHT Blocker Tablet"])
        result = _rules_based_strategy(intent, profile, brand)
        assert result["recommended_steps"] == 2

    def test_discovery_default_gets_3_steps(self, make_intent, brand):
        intent = make_intent()
        profile = _profile()
        result = _rules_based_strategy(intent, profile, brand)
        assert result["recommended_steps"] == 3

    # ---- Urgency ----

    def test_price_objection_sets_urgency_none(self, make_intent, brand):
        intent = make_intent()
        profile = _profile(
            ghost={"purchasing_power": "high"},
            objections_seen=["price"],
        )
        result = _rules_based_strategy(intent, profile, brand)
        assert result["urgency"] == "none"

    def test_high_purchasing_power_sets_urgency_low(self, make_intent, brand):
        intent = make_intent()
        profile = _profile(ghost={"purchasing_power": "high"})
        result = _rules_based_strategy(intent, profile, brand)
        assert result["urgency"] == "low"

    # ---- Avoid list ----

    def test_price_objection_adds_avoid_item(self, make_intent, brand):
        intent = make_intent()
        profile = _profile(objections_seen=["price"])
        result = _rules_based_strategy(intent, profile, brand)
        avoid_lower = " ".join(result["what_to_avoid"]).lower()
        assert "price" in avoid_lower or "discount" in avoid_lower

    def test_owned_product_appears_in_avoid_list(self, make_intent, brand):
        intent = make_intent(
            cart_items=[{"title": "Scalp Serum", "quantity": 1, "price": 899, "variant": None}]
        )
        profile = _profile(purchase_count=1, product_history=["DHT Blocker Tablet"])
        result = _rules_based_strategy(intent, profile, brand)
        avoid_text = " ".join(result["what_to_avoid"])
        assert "DHT Blocker Tablet" in avoid_text

    # ---- Cross-sell from product_graph ----

    def test_product_graph_cross_sell_populated(self, make_intent, brand):
        """Cart with 'dht_blocker' title matches the graph key → cross-sells scalp_serum."""
        intent = make_intent(
            cart_items=[{"title": "dht_blocker", "quantity": 1, "price": 1299, "variant": None}]
        )
        profile = _profile()
        result = _rules_based_strategy(intent, profile, brand)
        assert "scalp_serum" in result["cross_sell_products"]

    def test_cross_sell_skips_already_owned_product(self, make_intent, brand):
        """Customer already owns scalp_serum → not added to cross-sell."""
        intent = make_intent(
            cart_items=[{"title": "dht_blocker", "quantity": 1, "price": 1299, "variant": None}]
        )
        profile = _profile(product_history=["scalp_serum"])
        result = _rules_based_strategy(intent, profile, brand)
        assert "scalp_serum" not in result["cross_sell_products"]


# ===========================================================================
# LLM Path — build_strategy with mock_groq
# ===========================================================================

class TestLLMPath:

    def test_valid_llm_json_used(self, make_intent, brand, mock_groq):
        mock_groq.queue(_valid_strategy_json(strategy_type="trust_build"))
        profile = _profile()
        result = build_strategy(make_intent(), profile, brand)
        assert result["strategy_type"] == "trust_build"
        assert result["source"] == "llm"

    def test_markdown_wrapped_json_parsed(self, make_intent, brand, mock_groq):
        wrapped = "```json\n" + _valid_strategy_json(strategy_type="re_engage") + "\n```"
        mock_groq.queue(wrapped)
        profile = _profile()
        result = build_strategy(make_intent(), profile, brand)
        assert result["strategy_type"] == "re_engage"
        assert result["source"] == "llm"

    def test_missing_strategy_type_falls_back_to_rules(self, make_intent, brand, mock_groq):
        # Missing required "strategy_type" field
        bad = json.dumps({"primary_angle": "test", "language_style": "indian_english"})
        mock_groq.queue(bad)
        profile = _profile()
        result = build_strategy(make_intent(), profile, brand)
        assert result["source"] == "rules"

    def test_invalid_json_falls_back_to_rules(self, make_intent, brand, mock_groq):
        mock_groq.queue("this is definitely not json {{{")
        profile = _profile()
        result = build_strategy(make_intent(), profile, brand)
        assert result["source"] == "rules"

    def test_llm_exception_falls_back_to_rules(self, make_intent, brand, mock_groq):
        mock_groq.raise_exc = Exception("Groq network error")
        profile = _profile()
        result = build_strategy(make_intent(), profile, brand)
        assert result["source"] == "rules"

    def test_empty_response_falls_back_to_rules(self, make_intent, brand, mock_groq):
        mock_groq.queue("")
        profile = _profile()
        result = build_strategy(make_intent(), profile, brand)
        assert result["source"] == "rules"

    def test_missing_list_fields_defaulted_to_empty(self, make_intent, brand, mock_groq):
        """LLM returns JSON without product_focus etc. → they default to []."""
        no_lists = json.dumps({
            "strategy_type": "discovery",
            "primary_angle": "test angle",
            "language_style": "indian_english",
            "urgency": "none",
            "tone": "warm",
            "recommended_steps": 3,
            "opening_hook_idea": "hook",
            "reasoning": "r",
        })
        mock_groq.queue(no_lists)
        profile = _profile()
        result = build_strategy(make_intent(), profile, brand)
        assert result["source"] == "llm"
        assert isinstance(result["product_focus"], list)
        assert isinstance(result["cross_sell_products"], list)
        assert isinstance(result["what_to_avoid"], list)


# ===========================================================================
# strategy_to_instruction output
# ===========================================================================

class TestStrategyToInstruction:

    def _strat(self, **overrides) -> dict:
        base = {
            "strategy_type": "trust_build",
            "primary_angle": "Honest and direct",
            "tone": "empathetic",
            "urgency": "none",
            "language_style": "indian_english",
            "product_focus": ["DHT Blocker"],
            "cross_sell_products": [],
            "what_to_avoid": ["Don't use urgency"],
            "opening_hook_idea": "Here is why this is different",
        }
        base.update(overrides)
        return base

    def test_output_contains_strategy_type_uppercase(self):
        result = strategy_to_instruction(self._strat(strategy_type="trust_build"))
        assert "TRUST BUILD" in result

    def test_urgency_none_message(self):
        result = strategy_to_instruction(self._strat(urgency="none"))
        assert "do NOT create artificial urgency" in result

    def test_urgency_high_message(self):
        result = strategy_to_instruction(self._strat(urgency="high"))
        assert "use sparingly" in result

    def test_cross_sell_line_present_when_populated(self):
        result = strategy_to_instruction(self._strat(cross_sell_products=["Scalp Serum"]))
        assert "Scalp Serum" in result

    def test_cross_sell_line_absent_when_empty(self):
        result = strategy_to_instruction(self._strat(cross_sell_products=[]))
        assert "Cross-sell" not in result

    def test_avoid_items_appear_under_strictly_avoid(self):
        result = strategy_to_instruction(self._strat(what_to_avoid=["Never mention price"]))
        assert "STRICTLY AVOID" in result
        assert "Never mention price" in result

    def test_opening_hook_idea_appears_in_output(self):
        result = strategy_to_instruction(self._strat(opening_hook_idea="Try this unique hook"))
        assert "Try this unique hook" in result


# ===========================================================================
# Data-Driven Path + derive_segment
# ===========================================================================

class TestDataDrivenPath:

    def test_learning_context_injected_when_brand_id_present(
        self, make_intent, brand, mock_groq, monkeypatch
    ):
        """When brand_id is set, build_learning_context is called and injected into prompt."""
        brand["brand_id"] = "brand_a"

        injected = []

        def _fake_learning_ctx(brand_id, segment, strategy_type, **kwargs):
            ctx = "WHAT HAS WORKED FOR THIS BRAND: trust_build 80%"
            injected.append(ctx)
            return ctx

        monkeypatch.setattr("app.learning.build_learning_context", _fake_learning_ctx)
        monkeypatch.setattr(
            "app.learning.get_best_strategy_for_segment", lambda *a: None
        )

        mock_groq.queue(_valid_strategy_json())
        build_strategy(make_intent(), _profile(), brand)

        # Context was generated
        assert injected, "build_learning_context was never called"
        # And the prompt contained it
        assert "WHAT HAS WORKED" in mock_groq.last_call_user

    def test_llm_still_called_even_with_proven_strategy(
        self, make_intent, brand, mock_groq, monkeypatch
    ):
        """proven strategy is logged but LLM is still called with learning context injected."""
        brand["brand_id"] = "brand_a"

        monkeypatch.setattr(
            "app.learning.get_best_strategy_for_segment",
            lambda brand_id, segment: "trust_build",
        )
        monkeypatch.setattr("app.learning.build_learning_context", lambda *a, **kw: "")

        mock_groq.queue(_valid_strategy_json())
        build_strategy(make_intent(), _profile(), brand)

        assert len(mock_groq.calls) >= 1, "LLM was not called despite proven strategy"

    def test_derive_segment_format(self):
        result = derive_segment(
            {
                "event_type": "cart_abandoned",
                "quiz_answers": {"concern": "thinning", "age_band": "25_35"},
                "is_repeat_customer": False,
            },
            {},
        )
        assert result == "cart-abandoned_thinning_25-35_new"
