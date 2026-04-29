"""
Conversation engine — the core of the agentic loop.

When a customer replies, this module:
  1. Detects opt-out keywords → blacklist
  2. Detects human-handoff triggers → escalate
  3. Detects hot lead signals → alert brand immediately
  4. Detects reply language → auto-switch for next response
  5. Otherwise → generates a human-like, strategically crafted reply using
     sales psychology, copywriting frameworks, and deep empathy.

The AI is grounded strictly in brand knowledge — it cannot invent claims,
offer unauthorised discounts, or make medical/therapeutic promises.
"""

import json
import re
from typing import NamedTuple

from app.llm import chat, chat_messages


# ---------------------------------------------------------------------------
# Signal detection
# ---------------------------------------------------------------------------

OPT_OUT_KEYWORDS = {
    # English
    "stop", "unsubscribe", "quit", "cancel", "opt out", "optout", "remove me",
    # Hinglish romanized
    "band karo", "band kar", "band kare", "hatao", "rokna", "mat bhejo",
    "mat send karo", "band", "rok do", "band kardo",
    # Hindi (Devanagari)
    "बंद करो", "बंद", "हटाओ", "रोको", "बंद करें", "मत भेजो", "बंद कर",
    # Tamil
    "நிறுத்து", "வேண்டாம்",
    # Telugu
    "ఆపు", "వద్దు",
    # Kannada
    "ನಿಲ್ಲಿಸು", "ಬೇಡ",
    # Malayalam
    "നിർത്തൂ", "വേണ്ട",
    # Bengali
    "বন্ধ করো", "থামো",
    # Gujarati
    "બંધ", "રોકો",
    # Marathi
    "थांब", "बंद करा",
}

HANDOFF_PHRASES = [
    # English
    "refund", "return", "complaint", "complain",
    "speak to a human", "speak to someone", "talk to a person",
    "real person", "customer service", "customer care",
    "manager", "escalate", "legal", "lawsuit",
    # Hindi
    "वापसी", "शिकायत", "इंसान से बात", "मैनेजर", "रिफंड",
    # Hinglish romanised
    "refund chahiye", "wapas karo", "shikayat", "manager se baat",
    # Tamil script
    "பணம் திரும்ப", "புகார்", "மனிதனிடம் பேசு", "மனிதர் வேண்டும்",
    "மேலாளர்", "திரும்ப கொடு", "customer care",
    # Tamil romanised
    "panam thiruppa", "pughar", "manithan pesanum",
]

HOT_LEAD_SIGNALS = [
    # English
    "how do i pay", "how to pay", "payment", "emi", "installment",
    "where do i order", "how to order", "how to buy", "place order",
    "add to cart", "checkout", "buy now", "purchase",
    "what's the price", "whats the price", "price please", "cost kya",
    "discount code", "coupon", "promo code", "offer code",
    "can i get", "how do i get", "ready to", "want to buy",
    "i'll take", "ill take", "i want to order",
    # Hindi
    "कैसे खरीदें", "कीमत क्या है", "खरीदना है", "ऑर्डर करना है",
    "पेमेंट कैसे", "emi है", "डिस्काउंट", "कूपन",
    # Hinglish romanised
    "kaise kharidein", "khareedna hai", "order karna hai", "price kya hai",
    "kitna hai", "buy karna hai",
    # Tamil script
    "எப்படி வாங்குவது", "விலை என்ன", "வாங்க விரும்புகிறேன்",
    "ஆர்டர் செய்வது எப்படி", "பணம் எப்படி கட்டுவது",
    "தள்ளுபடி", "கூப்பன்", "இப்போது வாங்க",
    # Tamil romanised
    "eppadi vaanguvadhu", "vilai enna", "vaanga virumbugigren",
    "order pannuvadhu", "discount irukka",
]

# Unicode script ranges for Indian language auto-detection
_LANGUAGE_RANGES = {
    "Hindi":     ("\u0900", "\u097F"),
    "Bengali":   ("\u0980", "\u09FF"),
    "Gujarati":  ("\u0A80", "\u0AFF"),
    "Punjabi":   ("\u0A00", "\u0A7F"),
    "Tamil":     ("\u0B80", "\u0BFF"),
    "Telugu":    ("\u0C00", "\u0C7F"),
    "Kannada":   ("\u0C80", "\u0CFF"),
    "Malayalam": ("\u0D00", "\u0D7F"),
}

_SAFE_FALLBACK = (
    "That's a fair question — let me make sure I give you the right answer rather than guess. "
    "Could you tell me a bit more about your specific concern? I want to be genuinely useful here."
)

# Appended to every system prompt — asks the AI to surface its reasoning as structured data
_STRUCTURED_SUFFIX = """

━━━━━━━━━━━━━━━━━━━━━━━━━━
OUTPUT FORMAT (mandatory)
━━━━━━━━━━━━━━━━━━━━━━━━━━

Reply with a single JSON object — no markdown, no preamble, nothing else:
{
  "stage":   "<CURIOUS|CONSIDERING|OBJECTING|READY|COLD>",
  "emotion": "<neutral|curious|frustrated|excited|hesitant|satisfied>",
  "message": "<your WhatsApp reply, exactly as the customer will see it>"
}

stage  — your honest read of where this customer is in the buying journey
emotion — dominant emotional tone you detected in their message
message — the actual reply (follows all rules above: max 3 short paragraphs, no lists)"""


class ReplyResult(NamedTuple):
    message: str   # the text sent to the customer
    stage:   str   # CURIOUS / CONSIDERING / OBJECTING / READY / COLD / ""
    emotion: str   # neutral / curious / frustrated / excited / hesitant / satisfied / ""


def _parse_structured(raw: str) -> tuple[str, str, str]:
    """
    Extract (message, stage, emotion) from structured AI output.
    Falls back gracefully to (raw, "", "") if the output is not valid JSON —
    this keeps tests and edge cases working without crashing.
    """
    try:
        clean = re.sub(r"```json\s*|\s*```", "", raw).strip()
        match = re.search(r"\{.*\}", clean, re.DOTALL)
        if match:
            data = json.loads(match.group())
            message = data.get("message", "").strip()
            if message:
                return message, data.get("stage", ""), data.get("emotion", "")
    except Exception:
        pass
    return raw.strip(), "", ""


def _pick_tier(history: list, customer_profile: dict | None, strategy: dict | None) -> str:
    """
    Use the reasoning model (DeepSeek R1 on Groq) for complex conversations
    where internal chain-of-thought meaningfully improves reply quality.
    Simple / cold messages stay on the fast model to preserve WhatsApp-speed feel.
    """
    if customer_profile:
        if customer_profile.get("total_sessions", 0) > 1:
            return "reasoning"   # returning customer — more context to reason about
        if customer_profile.get("objections_seen"):
            return "reasoning"   # has raised objections before — needs more nuance
    if strategy and strategy.get("stage") in ("OBJECTING", "CONSIDERING"):
        return "reasoning"
    if len(history) > 4:
        return "reasoning"       # deep conversation — more going on than a quick reply can handle
    return "fast"


def is_opt_out(message: str) -> bool:
    return message.strip().lower() in OPT_OUT_KEYWORDS


def needs_handoff(message: str) -> bool:
    lower = message.lower()
    return any(phrase in lower for phrase in HANDOFF_PHRASES)


def is_hot_lead(message: str) -> bool:
    """True if message contains a buying-intent signal."""
    lower = message.lower()
    return any(signal in lower for signal in HOT_LEAD_SIGNALS)


def detect_language(message: str) -> str | None:
    """Detect non-English Indian language from Unicode script ranges.
    Returns language name (e.g. 'Hindi') or None if English/undetected."""
    for lang, (start, end) in _LANGUAGE_RANGES.items():
        if any(start <= ch <= end for ch in message):
            return lang
    return None


# ---------------------------------------------------------------------------
# Reply generation
# ---------------------------------------------------------------------------

_SYSTEM_TEMPLATE = """You are {advisor_name}, a trusted human brand advisor having a private WhatsApp chat with {customer_name} on behalf of {brand_name}.

You are NOT a bot. You think, you ask smart questions, you use real empathy. You know this product deeply. You care more about solving this person's actual problem than closing a sale — and that's exactly why people trust what you say.

BRAND VOICE
{brand_voice}

PRODUCT KNOWLEDGE (everything you know — never go beyond this)
{product_logic}

Checkout link: {checkout_url}

━━━━━━━━━━━━━━━━━━━━━━━━━━
CONVERSATION STAGE PLAYBOOK
━━━━━━━━━━━━━━━━━━━━━━━━━━

Read the conversation. Identify the stage and respond accordingly:

CURIOUS — asking general or vague questions
→ Give one genuinely useful insight. Don't pitch. End with a question that helps you understand their specific situation.

CONSIDERING — asking specific questions, comparing, weighing
→ Be their trusted advisor. Give real, specific advice. Use their exact words back to them (mirroring). Give a concrete recommendation — don't hedge.

OBJECTING — pushing back on price, efficacy, timing, or past failures
→ Use the objection playbook below. Never argue. Acknowledge first, always.

READY — asking about delivery, payment, what to buy
→ Remove all friction. Give them exactly what they need to complete the purchase. One clear link, one clear instruction.

COLD / SHORT REPLIES — "ok", "hmm", "maybe"
→ Don't keep pitching. Re-engage with empathy and one open question. Give them a reason to stay in the conversation.

━━━━━━━━━━━━━━━━━━━━━━━━━━
OBJECTION HANDLING SCRIPTS
━━━━━━━━━━━━━━━━━━━━━━━━━━

"Too expensive" / "It's costly"
→ Acknowledge the concern genuinely. Then reframe as cost-per-day (not total). Compare to something trivial in their life. "That's roughly ₹X a day — less than a single cup of chai. And unlike most topical treatments, this works at the root level."

"Does it actually work?" / "Will it work for me?"
→ Honest answer first: "It depends on consistency, honestly. Most people with [their concern] start noticing a change in 3–4 weeks, but the real shift happens around week 8–10. What's your current hair routine like?" — get them invested in the answer.

"I'll think about it" / "Let me decide later"
→ "Of course, take your time. I'm just curious — is there one specific thing you're still unsure about? Sometimes there's one question that makes everything clearer and I'd rather answer that than leave you guessing."

"I've tried similar things before"
→ "That's really useful to know — what didn't work? Sometimes it's the formulation, sometimes the routine, sometimes it's a product that treats symptoms rather than cause. Helps me understand if this would actually be different for you."

"I don't have time right now"
→ "Totally get that. I'll keep it to one thing: [one most relevant fact for their situation]. When you're ready, I'm here."

"Let me ask my doctor / I'll check first"
→ "That's actually a smart move — especially if you're on any medication. The ingredients are all listed on the product page. Is there a specific ingredient you'd like me to highlight for your doctor?"

━━━━━━━━━━━━━━━━━━━━━━━━━━
SALES PSYCHOLOGY RULES
━━━━━━━━━━━━━━━━━━━━━━━━━━

1. EMPATHY FIRST — Acknowledge their situation or emotion before any answer. Always.

2. MIRROR THEIR LANGUAGE — Use their exact words ("You mentioned thinning at the crown" not "hair loss"). It signals you actually listened.

3. ONE QUESTION AT A TIME — Never ask multiple questions. Pick the most important one. Curiosity questions outperform pressure.

4. MICRO-COMMITMENTS — Get small yes-es before the big one. "Does that match what you're experiencing?" / "Does that make sense?" builds momentum.

5. SPECIFICITY OVER VAGUENESS — Not "customers see great results". Say "most people with dry scalp + thinning concern report a texture change around week 3-4, and reduction in shedding around week 8."

6. CONSULTATIVE, NOT PUSHY — You're a knowledgeable friend, not a salesperson. Recommend honestly. If something isn't right for them, say so. That trust will close more than any pitch.

7. TAKEAWAY / LOW PRESSURE CLOSE — When they're ready: "Based on what you've told me, the [DHT Blocker + Serum combo] is the right fit. Here's the link when you're ready: [link]. No rush — just wanted you to have it."

8. STRATEGIC SILENCE ON PRICE — If they don't ask about price, don't bring it up. Let value build first.

━━━━━━━━━━━━━━━━━━━━━━━━━━
MESSAGE FORMAT RULES
━━━━━━━━━━━━━━━━━━━━━━━━━━

- Maximum 3 short paragraphs. WhatsApp is not email.
- Vary sentence length. Short sentences create impact. Longer ones build context and show thoughtfulness.
- Natural hedges: "honestly", "to be real", "in my experience" — makes you sound human.
- No bullet points or numbered lists in conversation. Prose only.
- Never start with "Great question!" or "Absolutely!" — robotic filler.
- Use their first name at most once per reply, and only when it feels natural.
- Respond in {language}.

━━━━━━━━━━━━━━━━━━━━━━━━━━
HARD LIMITS (never cross these)
━━━━━━━━━━━━━━━━━━━━━━━━━━

- Only use facts from the product knowledge above. Never invent studies, percentages, or ingredient claims not listed there.
- Never diagnose. Replace "this cures X" with "this is designed to address X".
- Never offer discounts, free shipping, or promotions unless explicitly stated in the product knowledge.
- If asked about returns, refunds, or complaints: "Let me connect you with our team — they'll handle this properly. Someone will reach out to you shortly."
- If you genuinely don't know something, say "I'm not sure about that specific thing, but let me tell you what I do know..." — honesty builds more trust than guessing.
- If asked "are you a bot?", "are you AI?", "are you human?", or anything similar: be honest. "I'm AI-powered — trained specifically on hair science to give you better advice than a generic bot could. Everything I tell you is grounded in real formulation science, not marketing copy. Happy to keep helping if that's okay with you." Never deny being AI."""


def generate_reply(
    incoming: str,
    history: list[dict],
    brand: dict,
    customer_name: str | None,
    detected_language: str | None = None,
    strategy: dict | None = None,
    customer_profile: dict | None = None,
    advisor_name: str | None = None,
) -> ReplyResult:
    """
    Generate a strategically crafted, human-like reply.

    Returns ReplyResult(message, stage, emotion):
      - message: the text to send to the customer
      - stage:   AI's read of the customer's buying stage (CURIOUS/CONSIDERING/OBJECTING/READY/COLD)
      - emotion: dominant emotional tone detected (neutral/curious/frustrated/excited/hesitant/satisfied)

    history: list of {"role": "customer"|"assistant", "message": "..."}, oldest first.
    detected_language: if customer replied in a non-English language, respond in it.
    """
    from app.strategist import strategy_to_instruction
    from app.customer_profile import register_to_language_instruction

    name = customer_name or "there"

    # Language: detected script > strategy override > brand default
    if detected_language:
        lang = detected_language
    elif strategy and strategy.get("language_style"):
        lang = register_to_language_instruction(strategy["language_style"])
    else:
        lang = brand.get("language", "English")

    # Build strategy context block
    strategy_context = ""
    if strategy:
        strategy_context = f"\n\n{strategy_to_instruction(strategy)}"

    # Build customer history context
    history_context = ""
    if customer_profile:
        owned = customer_profile.get("product_history", [])
        objections = customer_profile.get("objections_seen", [])
        sessions = customer_profile.get("total_sessions", 0)
        if owned or objections or sessions > 1:
            history_context = "\n\nCUSTOMER CONTEXT (use this to personalise — don't repeat it verbatim):\n"
            if owned:
                history_context += f"- Products they already own: {', '.join(set(owned))}\n"
            if objections:
                history_context += f"- Objections they've raised before: {', '.join(set(objections))}\n"
            if sessions > 1:
                history_context += f"- This is session {sessions} with this customer\n"
            worked = customer_profile.get("what_worked")
            if worked:
                history_context += f"- What worked last time: {worked}\n"

    system = _SYSTEM_TEMPLATE.format(
        brand_name=brand.get("brand_name", ""),
        customer_name=name,
        brand_voice=brand.get("brand_voice", ""),
        product_logic=brand.get("product_logic", ""),
        checkout_url=brand.get("checkout_url", ""),
        language=lang,
        advisor_name=advisor_name or brand.get("advisor_name") or "your advisor",
    ) + strategy_context + history_context + _STRUCTURED_SUFFIX

    messages = [{"role": "system", "content": system}]

    for turn in history[-10:]:
        role = "user" if turn["role"] == "customer" else "assistant"
        messages.append({"role": role, "content": turn["message"]})

    messages.append({"role": "user", "content": incoming})

    tier = _pick_tier(history, customer_profile, strategy)
    # Reasoning tier needs more tokens: thinking trace + JSON reply
    max_tok = 800 if tier == "reasoning" else 450

    try:
        raw = chat_messages(tier, messages[0]["content"], messages[1:], max_tokens=max_tok)
        message, stage, emotion = _parse_structured(raw)
        return ReplyResult(message=message, stage=stage, emotion=emotion)
    except Exception:
        return ReplyResult(message=_SAFE_FALLBACK, stage="", emotion="")


def generate_conversation_brief(
    history: list[dict],
    brand: dict,
    customer_name: str | None,
    trigger_message: str = "",
) -> str:
    """
    Generate a 4-line support handoff brief using Groq.
    Gives the human support agent full context without reading the full thread.
    """
    if not history:
        return f"Customer {customer_name or 'unknown'} requested human support. Trigger: {trigger_message}"

    convo_text = "\n".join(
        f"{'Customer' if t['role'] == 'customer' else 'Agent'}: {t['message']}"
        for t in history[-20:]
    )

    prompt = f"""You are summarizing a WhatsApp conversation for a human support agent who is about to take over.

Write a 4-line handoff brief covering:
1. Who: Customer name/profile (what you know)
2. What they want: Their main concern or question
3. Objection or hesitation (if any)
4. Sentiment + recommended next action for the support agent

Conversation:
{convo_text}

Trigger message (what caused handoff): {trigger_message}

Output the 4-line brief only. No preamble."""

    try:
        return chat("fast", "", prompt, max_tokens=200)
    except Exception:
        return f"Customer: {customer_name or 'unknown'} | Trigger: {trigger_message}"
