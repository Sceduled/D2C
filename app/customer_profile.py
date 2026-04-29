"""
Customer Profile — persistent, cross-session memory per phone+brand.

Builds a rich understanding of each customer over time:
  - What they've bought (product history)
  - How they communicate (language style, register)
  - What objections they raise
  - Their sentiment across sessions
  - What messaging worked vs didn't
  - Behavioral signals (ghost profile) when no history exists

This context is fed into the Strategist to make smarter decisions
on every new sequence, instead of treating every session as a fresh start.
"""

import re
from app.intent_parser import IntentSignal


# ---------------------------------------------------------------------------
# Language register detection — goes beyond script to actual communication style
# ---------------------------------------------------------------------------

# Hinglish markers: Indian English slang, common code-switching patterns
_HINGLISH_MARKERS = [
    "yaar", "bhai", "arre", "achha", "theek", "kya", "nahi", "haan",
    "bilkul", "matlab", "pata", "thoda", "bahut", "bohot", "acha",
    "haa", "nai", "phir", "abhi", "zaroor", "sahi", "mujhe", "tum",
]

# Formal English markers
_FORMAL_MARKERS = [
    "kindly", "please be advised", "i would like", "could you please",
    "regarding", "with respect to", "furthermore", "additionally",
    "i am writing", "as per", "enclosed", "herewith",
]

# Gen Z / casual English
_CASUAL_MARKERS = [
    "tbh", "ngl", "lol", "omg", "lmao", "fr", "nah", "yeah",
    "gonna", "wanna", "gotta", "kinda", "sorta", "idk", "imo",
    "legit", "lowkey", "highkey", "vibe", "bruh", "bro",
]

# Hindi / full native markers (non-ASCII handled by Unicode ranges in conversation_agent)
_NATIVE_HINDI_ROMANISED = [
    "kya hai", "kaise", "theek hai", "aap", "mera", "humara",
    "chahiye", "milega", "kitna", "kab", "kyun", "kaun", "kahan",
]


def detect_language_register(text: str) -> str:
    """
    Detect communication register from message text.
    Returns one of: indian_english | hinglish | formal_english |
                    casual_english | hindi_romanised | native_script
    """
    from app.conversation_agent import detect_language as detect_script
    # Check non-Latin script first
    if detect_script(text):
        return "native_script"

    lower = text.lower()

    # Count markers
    hinglish_score = sum(1 for m in _HINGLISH_MARKERS if re.search(r'\b' + m + r'\b', lower))
    formal_score   = sum(1 for m in _FORMAL_MARKERS   if m in lower)
    casual_score   = sum(1 for m in _CASUAL_MARKERS   if re.search(r'\b' + m + r'\b', lower))
    hindi_roman    = sum(1 for m in _NATIVE_HINDI_ROMANISED if m in lower)

    if hindi_roman >= 2:
        return "hindi_romanised"
    if hinglish_score >= 2:
        return "hinglish"
    if formal_score >= 1:
        return "formal_english"
    if casual_score >= 2:
        return "casual_english"
    return "indian_english"


def register_to_language_instruction(register: str) -> str:
    """Convert register to a concrete writing instruction for the LLM."""
    return {
        "native_script":   "Respond in the customer's native language (Hindi/Tamil/etc). Match their script exactly.",
        "hindi_romanised": "Respond in Hinglish — mix Hindi words naturally into English sentences. E.g. 'Yaar, honestly this is the right call for you.'",
        "hinglish":        "Respond in warm Hinglish. Use 'yaar', 'bhai', 'achha' naturally. Don't force it — blend casually.",
        "formal_english":  "Respond in polished, professional English. No slang. Complete sentences. Respectful tone.",
        "casual_english":  "Respond in relaxed, conversational English. Short sentences. Contractions fine. Match their energy.",
        "indian_english":  "Respond in warm, conversational Indian English. Natural and friendly.",
    }.get(register, "Respond in warm, conversational Indian English.")


# ---------------------------------------------------------------------------
# Ghost profile — derive customer signals from intent alone (no history needed)
# ---------------------------------------------------------------------------

def build_ghost_profile(intent: IntentSignal) -> dict:
    """
    Derives a behavioral profile purely from the intake signals.
    Used when a customer has no history in our system yet.
    Every field here is a reasoned inference, not a fact.
    """
    profile: dict = {}

    # --- Purchasing power ---
    if intent.cart_value >= 3000:
        profile["purchasing_power"] = "high"
    elif intent.cart_value >= 1500:
        profile["purchasing_power"] = "medium"
    elif intent.cart_value > 0:
        profile["purchasing_power"] = "budget_conscious"
    else:
        profile["purchasing_power"] = "unknown"

    # --- Decision style ---
    if intent.quiz_answers:
        # Took time to fill a quiz → researching, not impulsive
        profile["decision_style"] = "researcher"
    elif len(intent.cart_items) > 2:
        # Multiple items in cart → knows what they want
        profile["decision_style"] = "decisive"
    else:
        profile["decision_style"] = "browser"

    # --- Life stage (from quiz if available) ---
    age_band = (intent.quiz_answers or {}).get("age_band", "")
    profile["life_stage"] = {
        "under_25": "young_adult",
        "25_35":    "working_adult",
        "35_45":    "established_adult",
        "45_plus":  "mature_adult",
    }.get(age_band, "unknown")

    # --- Concern urgency (how long they've had the problem) ---
    duration = (intent.quiz_answers or {}).get("duration_of_concern", "")
    if "year" in duration or "long" in duration:
        profile["concern_urgency"] = "chronic"      # tried everything, skeptical
    elif "month" in duration:
        profile["concern_urgency"] = "moderate"
    else:
        profile["concern_urgency"] = "recent"       # new problem, more open

    # --- Trust baseline ---
    if intent.is_repeat_customer:
        profile["trust_level"] = "established"
    elif profile["decision_style"] == "researcher":
        profile["trust_level"] = "cautious"         # researching = not fully trusting yet
    else:
        profile["trust_level"] = "neutral"

    # --- Skepticism ---
    chronic = profile["concern_urgency"] == "chronic"
    first_time = not intent.is_repeat_customer
    profile["skepticism"] = "high" if (chronic and first_time) else \
                            "medium" if first_time else "low"

    # --- Cart composition signal ---
    items = intent.cart_items or []
    profile["cart_item_count"] = len(items)
    profile["cart_product_titles"] = [i.get("title", "") for i in items]

    return profile


# ---------------------------------------------------------------------------
# Profile enrichment — called after events to keep profile current
# ---------------------------------------------------------------------------

def update_profile_from_reply(phone: str, brand_id: str, customer_text: str) -> None:
    """
    Called every time a customer sends a WhatsApp reply.
    Updates: language_style, objections_seen, sentiment_log.
    """
    from app.db import (
        upsert_customer_profile, update_customer_profile,
        append_customer_profile_list,
    )
    from app.conversation_agent import is_hot_lead, needs_handoff

    upsert_customer_profile(phone, brand_id)

    # Detect and store language register
    register = detect_language_register(customer_text)
    update_customer_profile(phone, brand_id, language_style=register)

    # Detect objections
    lower = customer_text.lower()
    objection_map = {
        "price":       ["expensive", "costly", "price", "afford", "kitna", "pricey"],
        "efficacy":    ["work", "effective", "results", "proof", "trust", "fake"],
        "ingredients": ["ingredient", "side effect", "safe", "natural", "chemical"],
        "delivery":    ["delivery", "shipping", "days", "when", "arrive"],
        "competitor":  ["amazon", "flipkart", "mamaearth", "cheaper", "other brand"],
        "time":        ["busy", "later", "think", "not now", "decide"],
    }
    for category, keywords in objection_map.items():
        if any(kw in lower for kw in keywords):
            append_customer_profile_list(phone, brand_id, "objections_seen", category)

    # Rough sentiment signal
    positive_words = ["great", "good", "interested", "nice", "helpful", "sure", "ok"]
    negative_words = ["no", "not interested", "stop", "waste", "fake", "bad", "useless"]
    pos = sum(1 for w in positive_words if w in lower)
    neg = sum(1 for w in negative_words if w in lower)
    sentiment = "positive" if pos > neg else "negative" if neg > pos else "neutral"
    append_customer_profile_list(phone, brand_id, "sentiment_log", sentiment, max_len=10)


def update_profile_from_purchase(phone: str, brand_id: str,
                                  order_value: float, cart_items: list[dict]) -> None:
    """Called when a purchase is confirmed. Updates product history + spend."""
    from app.db import upsert_customer_profile, record_customer_purchase
    upsert_customer_profile(phone, brand_id)
    products = [i.get("title", "") for i in cart_items if i.get("title")]
    record_customer_purchase(phone, brand_id, order_value, products)


def note_what_worked(phone: str, brand_id: str, sequence_id: int) -> None:
    """
    When a sequence converts (purchase), note what step and strategy worked.
    Stored in what_worked field for future session context.
    """
    from app.db import get_sequence, get_strategy_from_sequence, update_customer_profile
    seq = get_sequence(sequence_id)
    if not seq:
        return
    strategy = get_strategy_from_sequence(sequence_id) or {}
    step = seq.get("attribution_step")
    note = f"Step {step} converted | Strategy: {strategy.get('strategy_type', 'unknown')} | Angle: {strategy.get('primary_angle', '')}"
    update_customer_profile(phone, brand_id, what_worked=note)


def note_what_didnt_work(phone: str, brand_id: str, sequence_id: int, reason: str) -> None:
    """When a sequence ends without conversion, note the strategy that failed."""
    from app.db import get_strategy_from_sequence, update_customer_profile
    strategy = get_strategy_from_sequence(sequence_id) or {}
    note = f"No conversion | Strategy: {strategy.get('strategy_type', 'unknown')} | Reason: {reason}"
    update_customer_profile(phone, brand_id, what_didnt_work=note)
