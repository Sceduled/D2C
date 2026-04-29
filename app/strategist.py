"""
AI Strategist — the decision brain that runs before any message is generated.

Instead of every customer getting the same framework (Hook→Relevance→Value→CTA),
the Strategist analyzes the full customer context and decides:

  WHAT strategy to use:
    discovery          — first-timer exploring, lead with education
    routine_completion — owns Product A, abandoned Product B that completes their kit
    resell             — abandoned something they already own (restock)
    trust_build        — chronic concern, skeptical, tried-everything profile
    re_engage          — had a sequence before, went cold, different angle needed
    upgrade            — on basic product, abandoned premium version
    cross_sell         — single product abandoned but profile suggests they need more
    bundle_push        — multiple items or high-AOV opportunity detected

  WHAT ANGLE to use:
    "complete your routine" | "the missing piece" | "what changed for people like you"
    "honest about why this works differently" | "your results so far + next level" ...

  WHAT LANGUAGE STYLE:
    Derived from customer profile language_style, quiz signals, name, phone region.

  HOW MANY STEPS:
    2 if customer is ready/decisive
    4 if skeptical/chronic concern
    3 for most cases

  WHAT TO AVOID:
    Don't pitch DHT Blocker to someone who already owns it.
    Don't use urgency on a chronic skeptic — it backfires.
    Don't go scientific on someone who prefers casual conversation.

The output Strategy dict flows into message_generator, followup_generator,
and conversation_agent — shaping every word the AI writes.
"""

import json
import re

from app.llm import chat
from app.intent_parser import IntentSignal


# ---------------------------------------------------------------------------
# Strategy type definitions
# ---------------------------------------------------------------------------

STRATEGY_TYPES = {
    "discovery":          "First-time customer still exploring. Lead with education, zero pitch.",
    "routine_completion": "Customer owns Product A, abandoned Product B. 'The missing piece' angle.",
    "resell":             "Abandoned something they already own. Restock/reorder angle.",
    "trust_build":        "Chronic concern, skeptic, tried-everything profile. Proof + honesty first.",
    "re_engage":          "Had a sequence before, went cold. Different angle from what failed last time.",
    "upgrade":            "On basic tier, abandoned premium. 'Ready for the next level' angle.",
    "cross_sell":         "Abandoned one product but profile suggests they need complementary products.",
    "bundle_push":        "Multiple items or high-AOV opportunity. Complete kit angle.",
}


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def build_strategy(
    intent: IntentSignal,
    customer_profile: dict,
    brand: dict,
) -> dict:
    """
    Decide the full approach for this customer's sequence.
    Injects learning context (what worked before) into the prompt.
    Falls back to rules-based strategy if LLM fails.
    """
    from app.learning import derive_segment, build_learning_context, get_best_strategy_for_segment

    brand_id = getattr(intent, "brand_id", None) or brand.get("brand_id", "")
    segment  = derive_segment(
        {"event_type": intent.event_type,
         "quiz_answers": intent.quiz_answers,
         "is_repeat_customer": intent.is_repeat_customer},
        customer_profile,
    )

    # If we have enough data, short-circuit to proven best strategy
    proven = get_best_strategy_for_segment(brand_id, segment) if brand_id else None
    if proven:
        print(f"[strategist] Data-driven strategy for segment '{segment}': {proven}")

    # Inject learning context into prompt (includes previous session brief for this customer)
    learning_ctx = build_learning_context(brand_id, segment, proven or "discovery",
                                          customer_profile=customer_profile) if brand_id else ""
    prompt = _build_prompt(intent, customer_profile, brand, learning_ctx=learning_ctx)
    try:
        raw = chat(
            "smart",
            (
                "You are a senior D2C growth strategist. "
                "Analyze the customer data and output a JSON strategy object. "
                "Be specific and decisive. No hedging. "
                "Output valid JSON only — no explanation outside the JSON block."
            ),
            prompt,
            max_tokens=600,
        )
        strategy = _parse_strategy_json(raw)
        if strategy:
            strategy["source"] = "llm"
            print(f"[strategist] LLM strategy: {strategy['strategy_type']} | {strategy['primary_angle']}")
            return strategy
    except Exception as e:
        print(f"[strategist] LLM call failed ({e}), using rules-based fallback")

    fallback = _rules_based_strategy(intent, customer_profile, brand)
    fallback["source"] = "rules"
    print(f"[strategist] Rules strategy: {fallback['strategy_type']} | {fallback['primary_angle']}")
    return fallback


# ---------------------------------------------------------------------------
# Prompt builder
# ---------------------------------------------------------------------------

def _build_prompt(intent: IntentSignal, customer_profile: dict, brand: dict,
                  learning_ctx: str = "") -> str:
    # Cart summary
    cart_summary = "No cart items"
    if intent.cart_items:
        cart_summary = ", ".join(
            f"{i.get('quantity', 1)}x {i.get('title', '?')} (₹{i.get('price', 0):.0f})"
            for i in intent.cart_items
        )

    # Product history
    product_history = customer_profile.get("product_history", [])
    products_owned = ", ".join(set(product_history)) if product_history else "none"

    # Previous objections
    objections = customer_profile.get("objections_seen", [])
    objections_str = ", ".join(set(objections)) if objections else "none recorded"

    # Sentiment trend
    sentiments = customer_profile.get("sentiment_log", [])
    sentiment_trend = " → ".join(sentiments[-5:]) if sentiments else "unknown"

    # What worked / didn't last time
    what_worked     = customer_profile.get("what_worked")     or "no history"
    what_didnt_work = customer_profile.get("what_didnt_work") or "no history"

    # Product graph (relationships between products)
    product_graph = brand.get("product_graph", {})
    product_graph_str = json.dumps(product_graph, indent=2) if product_graph else "not configured"

    # Quiz answers
    quiz_str = (
        ", ".join(f"{k}={v}" for k, v in intent.quiz_answers.items())
        if intent.quiz_answers
        else "none"
    )

    learning_section = (
        "\n━━━━ LEARNING FROM PAST RESULTS ━━━━\n" + learning_ctx + "\n"
        if learning_ctx else ""
    )

    return f"""Analyze this D2C customer and decide the exact recovery sequence strategy.

━━━━ BRAND ━━━━
Brand: {brand.get('brand_name')}
Product logic: {brand.get('product_logic', '')}
Product graph (relationships):
{product_graph_str}

━━━━ CUSTOMER ━━━━
Name: {intent.customer_name or 'unknown'}
Event: {intent.event_type}
Cart: {cart_summary}
Cart value: ₹{intent.cart_value:.0f}
Quiz answers: {quiz_str}
Repeat customer: {intent.is_repeat_customer}

━━━━ CUSTOMER HISTORY ━━━━
Products already owned/bought: {products_owned}
Total sessions: {customer_profile.get('total_sessions', 0)}
Total purchases: {customer_profile.get('purchase_count', 0)}
Total spent: ₹{customer_profile.get('total_spent', 0):.0f}
Previous objections raised: {objections_str}
Sentiment trend: {sentiment_trend}
What worked last time: {what_worked}
What didn't work: {what_didnt_work}
Language style: {customer_profile.get('language_style', 'indian_english')}

━━━━ GHOST PROFILE SIGNALS ━━━━
{json.dumps(customer_profile.get('ghost', {}), indent=2)}

━━━━ STRATEGY TYPES AVAILABLE ━━━━
{json.dumps(STRATEGY_TYPES, indent=2)}
{learning_section}
━━━━ OUTPUT FORMAT ━━━━
Return ONLY this JSON (no markdown, no explanation):
{{
  "strategy_type": "<one of the strategy types above>",
  "reasoning": "<2-3 sentences: WHY this strategy for THIS customer>",
  "primary_angle": "<the core hook — one sharp sentence>",
  "product_focus": ["<product name>", ...],
  "cross_sell_products": ["<product name>", ...],
  "what_to_avoid": ["<specific thing to avoid>", ...],
  "language_style": "<indian_english|hinglish|hindi_romanised|formal_english|casual_english|native_script>",
  "urgency": "<high|medium|low|none>",
  "tone": "<warm|expert|peer|empathetic|direct>",
  "recommended_steps": <2|3|4>,
  "opening_hook_idea": "<specific first-line idea for the opening message>"
}}"""


# ---------------------------------------------------------------------------
# JSON parser (handles LLM that sometimes wraps in markdown)
# ---------------------------------------------------------------------------

def _parse_strategy_json(raw: str) -> dict | None:
    # Strip markdown code fences if present
    cleaned = re.sub(r"```(?:json)?", "", raw).strip().strip("`").strip()
    # Extract first JSON object
    match = re.search(r"\{.*\}", cleaned, re.DOTALL)
    if not match:
        return None
    try:
        data = json.loads(match.group())
        required = {"strategy_type", "primary_angle", "language_style"}
        if not required.issubset(data.keys()):
            return None
        # Ensure lists exist
        for k in ("product_focus", "cross_sell_products", "what_to_avoid"):
            if not isinstance(data.get(k), list):
                data[k] = []
        return data
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Rules-based fallback — no LLM required, always works
# ---------------------------------------------------------------------------

def _rules_based_strategy(
    intent: IntentSignal,
    customer_profile: dict,
    brand: dict,
) -> dict:
    """
    Deterministic strategy based on customer signals.
    Used when Groq is unavailable or returns unparseable output.
    """
    product_history = customer_profile.get("product_history", [])
    purchase_count  = customer_profile.get("purchase_count", 0)
    objections      = set(customer_profile.get("objections_seen", []))
    sessions        = customer_profile.get("total_sessions", 0)
    ghost           = customer_profile.get("ghost", {})

    cart_titles = [i.get("title", "").lower() for i in (intent.cart_items or [])]
    owned_lower = [p.lower() for p in product_history]

    # --- Determine strategy type ---
    strategy_type = "discovery"

    if sessions > 1 and purchase_count == 0:
        strategy_type = "re_engage"

    elif purchase_count > 0:
        # Check if abandoned item is something they own (restock)
        if any(ct in owned_lower for ct in cart_titles):
            strategy_type = "resell"
        else:
            # They own something, abandoned something else → routine completion
            strategy_type = "routine_completion"

    elif ghost.get("concern_urgency") == "chronic" and ghost.get("skepticism") == "high":
        strategy_type = "trust_build"

    elif len(intent.cart_items or []) >= 3 or intent.cart_value >= 2500:
        strategy_type = "bundle_push"

    elif ghost.get("decision_style") == "researcher":
        strategy_type = "discovery"

    # --- Language style ---
    lang_style = customer_profile.get("language_style", "indian_english")

    # --- Urgency ---
    urgency = "none"
    if ghost.get("purchasing_power") == "high":
        urgency = "low"
    if "price" in objections:
        urgency = "none"   # urgency backfires on price-sensitive customers

    # --- Steps ---
    if strategy_type in ("trust_build", "re_engage"):
        steps = 4
    elif strategy_type in ("resell", "bundle_push") and intent.is_repeat_customer:
        steps = 2
    else:
        steps = 3

    # --- Angles per strategy ---
    angles = {
        "discovery":          "What most people with your concern don't know — and why it matters",
        "routine_completion": "You already have the foundation. This is the missing piece.",
        "resell":             "You've seen the results. Keep the momentum going.",
        "trust_build":        "Here's why this is different from what you've tried before",
        "re_engage":          "No pitch this time — just one honest thing I think is relevant to you",
        "upgrade":            "You're ready for the next level — here's what changes",
        "cross_sell":         "This works well on its own. It works 40% better with one addition.",
        "bundle_push":        "The complete approach — why doing all three together matters",
    }

    # --- What to avoid ---
    avoid = []
    if "price" in objections:
        avoid.append("Don't lead with price or discounts")
    if strategy_type == "resell":
        avoid.append("Don't sell them on why they need the product — they already know")
    if strategy_type == "trust_build":
        avoid.append("Don't use urgency or scarcity — it will destroy trust")
    if purchase_count > 0:
        avoid.extend([f"Don't pitch {p} — they already own it" for p in product_history[:3]])

    # --- Product focus ---
    product_focus = [i.get("title", "") for i in (intent.cart_items or [])]
    cross_sell: list[str] = []

    # Check product graph for cross-sell opportunities
    product_graph = brand.get("product_graph", {})
    for product_key, product_data in product_graph.items():
        if any(product_key.lower() in ct for ct in cart_titles):
            pairs = product_data.get("pairs_with", [])
            for pair in pairs:
                if pair.lower() not in owned_lower:
                    cross_sell.append(pair)

    return {
        "strategy_type":      strategy_type,
        "reasoning":          f"Rules-based: {STRATEGY_TYPES.get(strategy_type, '')}",
        "primary_angle":      angles.get(strategy_type, "Personalized approach"),
        "product_focus":      product_focus,
        "cross_sell_products": cross_sell,
        "what_to_avoid":      avoid,
        "language_style":     lang_style,
        "urgency":            urgency,
        "tone":               "empathetic" if strategy_type == "trust_build" else "warm",
        "recommended_steps":  steps,
        "opening_hook_idea":  angles.get(strategy_type, ""),
    }


# ---------------------------------------------------------------------------
# Strategy → prompt injection helper
# ---------------------------------------------------------------------------

def strategy_to_instruction(strategy: dict) -> str:
    """
    Convert strategy dict into a concrete instruction block for LLM prompts.
    Injected into message_generator and followup_generator system prompts.
    """
    from app.customer_profile import register_to_language_instruction

    lines = [
        "━━━━━━━━━━━━━━━━━━━━━━━━━━",
        "STRATEGIC BRIEF (follow this precisely)",
        "━━━━━━━━━━━━━━━━━━━━━━━━━━",
        f"Strategy: {strategy.get('strategy_type', '').upper().replace('_', ' ')}",
        f"Core angle: {strategy.get('primary_angle', '')}",
        f"Tone: {strategy.get('tone', 'warm')}",
        f"Urgency: {strategy.get('urgency', 'none')} — {'use sparingly' if strategy.get('urgency') != 'none' else 'do NOT create artificial urgency'}",
        "",
        "Language instruction:",
        register_to_language_instruction(strategy.get("language_style", "indian_english")),
        "",
    ]

    if strategy.get("product_focus"):
        lines.append(f"Focus on these products: {', '.join(strategy['product_focus'])}")

    if strategy.get("cross_sell_products"):
        lines.append(f"Cross-sell opportunity (mention naturally only if relevant): {', '.join(strategy['cross_sell_products'])}")

    if strategy.get("what_to_avoid"):
        lines.append("\nSTRICTLY AVOID:")
        for item in strategy["what_to_avoid"]:
            lines.append(f"  - {item}")

    if strategy.get("opening_hook_idea"):
        lines.append(f"\nOpening hook idea: {strategy['opening_hook_idea']}")

    lines.append("━━━━━━━━━━━━━━━━━━━━━━━━━━")
    return "\n".join(lines)
