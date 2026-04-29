"""
Learning layer — closes the feedback loop between outcomes and future decisions.

Three mechanisms:
  1. Outcome recording  — when a sequence ends (purchase/opt-out/expired),
                          record what strategy was used and what happened.
  2. Profile updating   — update what_worked / what_didnt_work on the customer profile
                          so the strategist learns per-customer.
  3. Few-shot injection — inject past successful conversations into the strategist
                          and message generator prompts.

Customer segments are derived from quiz answers + cart signals — used to group
customers so the system learns "trust_build works for 35-45 dry-scalp first-timers"
rather than just "trust_build works" (too broad).
"""

import json
from app.db import (
    get_sequence, get_conversation_history, get_strategy_from_sequence,
    get_customer_profile, update_customer_profile,
    record_strategy_outcome, save_successful_conversation,
    get_strategy_scores, get_few_shot_examples, get_segment_best_strategy,
    save_session_brief,
)


# ---------------------------------------------------------------------------
# Segment derivation
# ---------------------------------------------------------------------------

def derive_segment(intent_dict: dict, customer_profile: dict) -> str:
    """
    Derive a customer segment string from intent + profile signals.
    Used to group similar customers for learning.

    Format: {event_type}_{concern}_{age_band}_{repeat}
    Example: "cart_abandoned_thinning_25_35_new"
    """
    parts = []

    event = intent_dict.get("event_type", "unknown")
    parts.append(event.replace("_", "-"))

    quiz = intent_dict.get("quiz_answers") or {}
    concern = quiz.get("concern") or quiz.get("scalp_type") or "unknown"
    parts.append(concern.replace("_", "-"))

    age_band = quiz.get("age_band", "unknown")
    parts.append(age_band.replace("_", "-"))

    is_repeat = intent_dict.get("is_repeat_customer", False)
    parts.append("repeat" if is_repeat else "new")

    return "_".join(parts)


# ---------------------------------------------------------------------------
# Core: record what happened at end of a sequence
# ---------------------------------------------------------------------------

def record_sequence_outcome(sequence_id: int, outcome: str) -> None:
    """
    Call this when a sequence ends:
      outcome = "purchase"  — customer bought (order-created webhook)
      outcome = "opted_out" — customer sent STOP
      outcome = "engaged"   — customer replied but didn't buy (conversation happened)
      outcome = "expired"   — sequence finished with no response

    This is the main entry point for the learning layer.
    """
    seq = get_sequence(sequence_id)
    if not seq:
        return

    brand_id = seq["brand_id"]
    phone    = seq.get("phone") or ""

    # Get what strategy was used
    strategy = get_strategy_from_sequence(sequence_id)
    strategy_type = strategy.get("strategy_type", "unknown") if strategy else "unknown"

    # Derive customer segment
    try:
        intent_dict = json.loads(seq.get("intent_json") or "{}")
    except Exception:
        intent_dict = {}
    profile = get_customer_profile(phone, brand_id) or {}
    segment = derive_segment(intent_dict, profile)

    # Record the outcome
    record_strategy_outcome(
        brand_id=brand_id,
        sequence_id=sequence_id,
        strategy_type=strategy_type,
        outcome=outcome,
        customer_segment=segment,
        attribution_step=seq.get("attribution_step"),
    )

    # Update customer profile with what worked / didn't
    _update_profile_from_outcome(phone, brand_id, strategy, outcome, seq)

    # Save successful conversations as few-shot examples
    if outcome in ("purchase", "engaged"):
        history = get_conversation_history(sequence_id, limit=20)
        if history:
            save_successful_conversation(
                brand_id=brand_id,
                strategy_type=strategy_type,
                conversation=history,
                customer_segment=segment,
                outcome=outcome,
            )

    # Generate and persist a narrative brief for the next session's strategist
    if outcome in ("purchase", "opted_out", "expired") and phone:
        brief = _generate_session_brief(sequence_id, outcome, strategy)
        save_session_brief(phone, brand_id, brief)

    print(f"[learning] seq {sequence_id} — outcome={outcome} "
          f"strategy={strategy_type} segment={segment}")


def _generate_session_brief(sequence_id: int, outcome: str,
                             strategy: dict | None) -> str:
    """
    Generate a 3-line narrative brief of this sequence for the next session's strategist.
    Stored in customer_profiles.last_session_brief so future strategy prompts have
    full context: what was tried, what moved the customer, what to do differently.
    """
    from app.llm import chat

    history = get_conversation_history(sequence_id, limit=20)
    seq     = get_sequence(sequence_id)
    strategy_type = (strategy or {}).get("strategy_type", "unknown")

    if not history or not seq:
        return f"Outcome: {outcome} | Strategy: {strategy_type}"

    # Filter out auto-logged step headers to keep the brief grounded in real conversation
    real_turns = [
        t for t in history
        if not t["message"].startswith("[step ") and not t["message"].startswith("[voice]")
    ]
    convo_text = "\n".join(
        f"{'Customer' if t['role'] == 'customer' else 'Agent'}: {t['message'][:120]}"
        for t in real_turns
    )[:2000]

    prompt = f"""Summarize this customer recovery conversation in exactly 3 lines for future session planning.

Line 1 — Engagement: what the customer actually said (concerns, objections, interest level)
Line 2 — What worked / didn't: which angle or step moved them, what fell flat
Line 3 — Next session recommendation: one specific thing to do differently or double down on

Outcome: {outcome}
Strategy used: {strategy_type}
Attribution step: {seq.get('attribution_step') or 'none'}

Conversation:
{convo_text}

Output 3 lines only. No headings, no labels, no preamble."""

    try:
        return chat("fast", "", prompt, max_tokens=130)
    except Exception:
        return f"Outcome: {outcome} | Strategy: {strategy_type}"


def _update_profile_from_outcome(
    phone: str, brand_id: str, strategy: dict | None,
    outcome: str, seq: dict,
) -> None:
    if not phone or not strategy:
        return

    strategy_type = strategy.get("strategy_type", "unknown")
    angle         = strategy.get("primary_angle", "")
    tone          = strategy.get("tone", "")
    summary       = f"{strategy_type} / {tone} / {angle[:60]}"

    if outcome == "purchase":
        update_customer_profile(
            phone, brand_id,
            what_worked=summary,
        )
    elif outcome == "opted_out":
        update_customer_profile(
            phone, brand_id,
            what_didnt_work=summary,
        )


# ---------------------------------------------------------------------------
# Strategist enhancement — inject learning signals into strategy prompt
# ---------------------------------------------------------------------------

def build_learning_context(brand_id: str, segment: str, strategy_type: str,
                            customer_profile: dict | None = None) -> str:
    """
    Build a learning context block to inject into the strategist prompt.
    Tells the LLM what has and hasn't worked for this brand/segment,
    and includes the previous session narrative brief for this specific customer.
    """
    lines = []

    # Previous session narrative for this specific customer (highest priority)
    if customer_profile:
        brief = customer_profile.get("last_session_brief", "")
        if brief:
            lines.append("━━━━ PREVIOUS SESSION WITH THIS CUSTOMER ━━━━")
            lines.append(brief)

    # Strategy scores across the brand
    scores = get_strategy_scores(brand_id)
    if scores:
        lines.append("\n━━━━ WHAT HAS WORKED FOR THIS BRAND ━━━━")
        for s in scores[:5]:
            rate = f"{s['conversion_rate']*100:.1f}%" if s.get("conversion_rate") else "—"
            lines.append(
                f"  {s['strategy_type']}: {rate} conversion "
                f"({s['conversions']}/{s['total']} sequences)"
            )

    # Segment-specific best strategy
    best = get_segment_best_strategy(brand_id, segment)
    if best:
        lines.append(f"\n  Best strategy for '{segment}' customers: {best}")

    # Few-shot examples
    examples = get_few_shot_examples(brand_id, strategy_type, segment, limit=2)
    if examples:
        lines.append("\n━━━━ REAL CONVERSATIONS THAT CONVERTED ━━━━")
        for i, ex in enumerate(examples, 1):
            lines.append(f"\nExample {i}:\n{ex[:600]}...")

    return "\n".join(lines) if lines else ""


def get_best_strategy_for_segment(brand_id: str, segment: str) -> str | None:
    """
    If we have enough data, return the proven best strategy for this segment.
    Returns None if insufficient data — strategist uses LLM judgment instead.
    """
    return get_segment_best_strategy(brand_id, segment)
