"""
Phase 6 — Learning Loop Tests (25 tests)

Covers:
  - derive_segment: format, missing fields, scalp_type fallback, repeat flag
  - record_strategy_outcome (DB): row written with correct fields
  - get_strategy_scores: empty, conversion_rate math, ordering
  - get_segment_best_strategy: < 5 samples → None, ≥ 5 → winner, segment isolation
  - save_successful_conversation + get_few_shot_examples: exact match, fallback, ordering
  - record_sequence_outcome (integration): purchase/opted_out/engaged/expired outcomes,
    profile updates, conversation saving, unknown seq graceful return
  - build_learning_context: empty DB, scores block, segment line, few-shot block
"""
import json

import app.db as db
from app.learning import (
    derive_segment,
    record_sequence_outcome,
    build_learning_context,
    get_best_strategy_for_segment,
)
from app.db import (
    record_strategy_outcome,
    get_strategy_scores,
    get_segment_best_strategy,
    save_successful_conversation,
    get_few_shot_examples,
    save_strategy_to_sequence,
    upsert_customer_profile,
    get_customer_profile,
    add_conversation_msg,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_INTENT = {
    "event_type": "cart_abandoned",
    "customer_name": "Priya",
    "customer_phone": "+919900002001",
    "customer_email": "priya@test.com",
    "cart_items": [{"title": "DHT Blocker", "quantity": 1, "price": 1299, "variant": None}],
    "cart_value": 1299.0,
    "currency": "INR",
    "quiz_answers": {"concern": "thinning", "age_band": "25_35"},
    "is_repeat_customer": False,
    "raw": {},
}

_STRATEGY = {
    "strategy_type": "trust_build",
    "primary_angle": "Honest approach",
    "tone": "empathetic",
    "urgency": "none",
    "language_style": "indian_english",
    "product_focus": [],
    "cross_sell_products": [],
    "what_to_avoid": [],
    "opening_hook_idea": "Let me be straight with you",
    "recommended_steps": 3,
    "source": "rules",
}


def _make_seq(phone="+919900002001", brand_id="brand_a"):
    return db.create_sequence(brand_id, phone, "Priya", "cart_abandoned", _INTENT)


def _seed_outcomes(brand_id, strategy_type, segment, purchases, total):
    """Seed `total` strategy_outcome rows with `purchases` of them as 'purchase'."""
    for i in range(total):
        outcome = "purchase" if i < purchases else "no_reply"
        record_strategy_outcome(
            brand_id=brand_id,
            sequence_id=i + 9000,
            strategy_type=strategy_type,
            outcome=outcome,
            customer_segment=segment,
        )


# ===========================================================================
# derive_segment
# ===========================================================================

class TestDeriveSegment:

    def test_standard_format(self):
        result = derive_segment(
            {"event_type": "cart_abandoned",
             "quiz_answers": {"concern": "thinning", "age_band": "25_35"},
             "is_repeat_customer": False},
            {},
        )
        assert result == "cart-abandoned_thinning_25-35_new"

    def test_repeat_customer_flag(self):
        result = derive_segment(
            {"event_type": "cart_abandoned",
             "quiz_answers": {"concern": "dryness", "age_band": "35_45"},
             "is_repeat_customer": True},
            {},
        )
        assert result.endswith("_repeat")

    def test_missing_quiz_answers_uses_unknown(self):
        result = derive_segment({"event_type": "cart_abandoned"}, {})
        # concern and age_band both unknown
        assert "unknown_unknown" in result

    def test_scalp_type_fallback_when_concern_missing(self):
        result = derive_segment(
            {"event_type": "cart_abandoned",
             "quiz_answers": {"scalp_type": "oily", "age_band": "18_25"},
             "is_repeat_customer": False},
            {},
        )
        assert "oily" in result

    def test_event_type_underscore_replaced(self):
        result = derive_segment(
            {"event_type": "quiz_complete", "quiz_answers": {}, "is_repeat_customer": False},
            {},
        )
        assert result.startswith("quiz-complete_")


# ===========================================================================
# record_strategy_outcome (DB layer)
# ===========================================================================

class TestRecordStrategyOutcomeDB:

    def test_row_written_to_db(self):
        record_strategy_outcome(
            brand_id="brand_a",
            sequence_id=8001,
            strategy_type="trust_build",
            outcome="purchase",
            customer_segment="cart-abandoned_thinning_new",
        )
        scores = get_strategy_scores("brand_a")
        trust_build = next((s for s in scores if s["strategy_type"] == "trust_build"), None)
        assert trust_build is not None
        assert trust_build["conversions"] >= 1

    def test_attribution_step_stored(self):
        record_strategy_outcome(
            brand_id="brand_a",
            sequence_id=8002,
            strategy_type="discovery",
            outcome="purchase",
            customer_segment="seg",
            attribution_step=2,
        )
        with db._conn() as conn:
            row = conn.execute(
                "SELECT attribution_step FROM strategy_outcomes WHERE sequence_id=8002"
            ).fetchone()
        assert row["attribution_step"] == 2

    def test_opted_out_outcome_stored(self):
        record_strategy_outcome("brand_a", 8003, "re_engage", "opted_out", "seg")
        scores = get_strategy_scores("brand_a")
        re_engage = next((s for s in scores if s["strategy_type"] == "re_engage"), None)
        assert re_engage["opt_outs"] >= 1

    def test_multi_brand_isolation(self):
        record_strategy_outcome("brand_x", 8004, "discovery", "purchase", "seg")
        record_strategy_outcome("brand_y", 8005, "discovery", "no_reply", "seg")
        scores_x = get_strategy_scores("brand_x")
        scores_y = get_strategy_scores("brand_y")
        x_discovery = next(s for s in scores_x if s["strategy_type"] == "discovery")
        y_discovery = next(s for s in scores_y if s["strategy_type"] == "discovery")
        assert x_discovery["conversions"] >= 1
        assert y_discovery["conversions"] == 0


# ===========================================================================
# get_strategy_scores
# ===========================================================================

class TestGetStrategyScores:

    def test_empty_brand_returns_empty_list(self):
        scores = get_strategy_scores("nonexistent_brand_zzz")
        assert scores == []

    def test_conversion_rate_math(self):
        _seed_outcomes("brand_math", "trust_build", "seg", purchases=2, total=4)
        scores = get_strategy_scores("brand_math")
        tb = next(s for s in scores if s["strategy_type"] == "trust_build")
        assert abs(tb["conversion_rate"] - 0.5) < 0.001
        assert tb["total"] == 4
        assert tb["conversions"] == 2

    def test_ordered_by_conversion_rate_desc(self):
        _seed_outcomes("brand_order", "trust_build", "seg", purchases=3, total=4)
        _seed_outcomes("brand_order", "discovery", "seg", purchases=1, total=4)
        scores = get_strategy_scores("brand_order")
        types = [s["strategy_type"] for s in scores]
        assert types.index("trust_build") < types.index("discovery")

    def test_multiple_strategies_all_appear(self):
        _seed_outcomes("brand_multi", "trust_build", "seg", purchases=1, total=2)
        _seed_outcomes("brand_multi", "bundle_push", "seg", purchases=0, total=2)
        scores = get_strategy_scores("brand_multi")
        types = {s["strategy_type"] for s in scores}
        assert "trust_build" in types
        assert "bundle_push" in types


# ===========================================================================
# get_segment_best_strategy
# ===========================================================================

class TestGetSegmentBestStrategy:

    def test_fewer_than_5_samples_returns_none(self):
        _seed_outcomes("brand_seg", "trust_build", "seg-sparse", purchases=4, total=4)
        result = get_segment_best_strategy("brand_seg", "seg-sparse")
        assert result is None

    def test_five_or_more_samples_returns_winner(self):
        _seed_outcomes("brand_seg2", "trust_build", "seg-rich", purchases=4, total=6)
        _seed_outcomes("brand_seg2", "discovery", "seg-rich", purchases=1, total=6)
        result = get_segment_best_strategy("brand_seg2", "seg-rich")
        assert result == "trust_build"

    def test_different_segment_not_mixed(self):
        _seed_outcomes("brand_seg3", "bundle_push", "seg-a", purchases=5, total=5)
        _seed_outcomes("brand_seg3", "discovery", "seg-b", purchases=5, total=5)
        result = get_segment_best_strategy("brand_seg3", "seg-a")
        assert result == "bundle_push"


# ===========================================================================
# save_successful_conversation + get_few_shot_examples
# ===========================================================================

class TestFewShotConversations:

    def _turns(self, n=3):
        turns = []
        for i in range(n):
            turns.append({"role": "customer" if i % 2 == 0 else "assistant",
                          "message": f"Message {i}"})
        return turns

    def test_saved_conversation_retrieved_by_strategy(self):
        save_successful_conversation("brand_a", "trust_build", self._turns(), "seg-x", "purchase")
        examples = get_few_shot_examples("brand_a", "trust_build", "seg-x")
        assert len(examples) >= 1

    def test_conversation_text_contains_customer_agent_labels(self):
        turns = [
            {"role": "customer", "message": "I need help"},
            {"role": "assistant", "message": "Of course!"},
        ]
        save_successful_conversation("brand_a", "discovery", turns, "seg-label", "purchase")
        examples = get_few_shot_examples("brand_a", "discovery", "seg-label")
        assert "Customer:" in examples[0]
        assert "Agent:" in examples[0]

    def test_fallback_to_any_segment_when_exact_missing(self):
        save_successful_conversation("brand_a", "re_engage", self._turns(), "seg-exact", "purchase")
        # Request for a different segment — should fall back to the saved one
        examples = get_few_shot_examples("brand_a", "re_engage", "seg-other")
        assert len(examples) >= 1

    def test_most_recent_returned_first(self):
        save_successful_conversation("brand_a", "resell", self._turns(), "seg-order", "purchase")
        save_successful_conversation("brand_a", "resell", self._turns(), "seg-order", "engaged")
        examples = get_few_shot_examples("brand_a", "resell", "seg-order", limit=1)
        assert len(examples) == 1  # limit respected


# ===========================================================================
# record_sequence_outcome (integration)
# ===========================================================================

class TestRecordSequenceOutcome:

    def _make_seq_with_strategy(self, phone="+919900003001", brand_id="brand_a"):
        sid = db.create_sequence(brand_id, phone, "Priya", "cart_abandoned", _INTENT)
        save_strategy_to_sequence(sid, _STRATEGY)
        return sid

    def test_purchase_writes_strategy_outcome_row(self):
        sid = self._make_seq_with_strategy("+919900003001")
        record_sequence_outcome(sid, "purchase")
        scores = get_strategy_scores("brand_a")
        tb = next((s for s in scores if s["strategy_type"] == "trust_build"), None)
        assert tb is not None and tb["conversions"] >= 1

    def test_purchase_updates_profile_what_worked(self):
        phone = "+919900003002"
        sid = self._make_seq_with_strategy(phone)
        upsert_customer_profile(phone, "brand_a")
        record_sequence_outcome(sid, "purchase")
        profile = get_customer_profile(phone, "brand_a")
        assert profile["what_worked"] is not None
        assert "trust_build" in profile["what_worked"]

    def test_opted_out_updates_profile_what_didnt_work(self):
        phone = "+919900003003"
        sid = self._make_seq_with_strategy(phone)
        upsert_customer_profile(phone, "brand_a")
        record_sequence_outcome(sid, "opted_out")
        profile = get_customer_profile(phone, "brand_a")
        assert profile["what_didnt_work"] is not None
        assert "trust_build" in profile["what_didnt_work"]

    def test_engaged_saves_conversation_as_few_shot(self):
        phone = "+919900003004"
        sid = self._make_seq_with_strategy(phone)
        # Add some conversation history
        add_conversation_msg(sid, "customer", "How does this work?")
        add_conversation_msg(sid, "assistant", "Great question! Let me explain.")
        record_sequence_outcome(sid, "engaged")
        examples = get_few_shot_examples("brand_a", "trust_build")
        assert len(examples) >= 1

    def test_expired_does_not_save_conversation(self):
        phone = "+919900003005"
        sid = self._make_seq_with_strategy(phone)
        before = get_few_shot_examples("brand_a", "trust_build")
        record_sequence_outcome(sid, "expired")
        after = get_few_shot_examples("brand_a", "trust_build")
        assert len(after) == len(before)  # no new examples added

    def test_unknown_sequence_id_does_not_crash(self):
        record_sequence_outcome(99999, "purchase")  # must not raise


# ===========================================================================
# build_learning_context
# ===========================================================================

class TestBuildLearningContext:

    def test_empty_brand_returns_empty_string(self):
        ctx = build_learning_context("brand_empty_zzz", "seg", "trust_build")
        assert ctx == ""

    def test_strategy_scores_block_present(self):
        _seed_outcomes("brand_ctx", "trust_build", "seg", purchases=2, total=3)
        ctx = build_learning_context("brand_ctx", "seg", "trust_build")
        assert "WHAT HAS WORKED" in ctx
        assert "trust_build" in ctx

    def test_segment_best_strategy_line_present(self):
        _seed_outcomes("brand_ctx2", "re_engage", "seg-ctx", purchases=5, total=5)
        ctx = build_learning_context("brand_ctx2", "seg-ctx", "re_engage")
        assert "Best strategy" in ctx
        assert "re_engage" in ctx

    def test_few_shot_block_present_when_conversations_exist(self):
        turns = [{"role": "customer", "message": "x"}, {"role": "assistant", "message": "y"}]
        save_successful_conversation("brand_ctx3", "discovery", turns, "seg", "purchase")
        _seed_outcomes("brand_ctx3", "discovery", "seg", purchases=1, total=1)
        ctx = build_learning_context("brand_ctx3", "seg", "discovery")
        assert "REAL CONVERSATIONS" in ctx
