"""
Generates step-specific follow-up messages and the Bolna voice call script.

Each step has a distinct sales psychology purpose:

  Step 1 (4h)   — Trust-building. Teach them something real. Zero pitch.
                  Framework: Insight → Curiosity hook
                  If we earn their attention here, steps 2 and 3 get read.

  Step 2 (Day 3) — Social proof + story. Show, don't tell.
                   Framework: Mini-story → Specificity → Relevant offer (high-value only)
                   People follow people like them. Make it feel like a case study, not a testimonial.

  Step 3 (Day 7) — Honest final check-in. Low pressure, high integrity.
                   Framework: Acknowledge the silence → Remove friction → Takeaway close
                   If they haven't bought by now, hard selling will kill it. Dignity wins.

  Step 4 (Day 8) — Bolna AI voice call. Opening context for the Bolna agent.
                   Framework: Warm opening → One clear reason for calling → Invitation to chat
"""

from app.llm import chat
from app.intent_parser import IntentSignal


_BASE_FORMAT_RULES = """FORMAT RULES
- Maximum 3 short paragraphs. WhatsApp, not email.
- Short sentences. Vary rhythm — a punchy short line after a longer one lands harder.
- Conversational Indian English. No exclamation marks. No corporate speak.
- No bullet points or lists. Prose only.
- Never start with "Hi [name]," — open with the substance.
- Reference at least one specific detail from their quiz answer, cart item, or stated concern.
- Don't invent product claims not given in the brand context.
- Output the message body only. No preamble."""


STEP_SYSTEM_PROMPTS = {
    1: f"""You are writing a 4-hour follow-up WhatsApp message in a D2C recovery sequence.

PURPOSE: Build trust. Give real value. Say nothing that sounds like sales.

The customer took an action (quiz, cart, browsing) but did not purchase. It's been 4 hours. They're still in the decision zone. Your job: be the most useful thing in their inbox today. Not the most persuasive.

STRATEGY
- Pick ONE thing they're likely wondering about, based on their concern or cart.
- Give them a genuine insight — something most people in their situation don't know.
- End with a question that invites them into a conversation. Not "Are you interested?" — something smarter. "Have you been dealing with this for a while, or is it recent?" / "Is this something that's gotten worse over time?"

WHY THIS WORKS: Curiosity + genuine value triggers reciprocity. They feel helped, not sold to. They reply. The conversation starts.

WHAT NOT TO DO
- Don't mention the product directly. Let them ask.
- Don't say "Just checking in" or "Following up" — filler phrases signal automation.
- No urgency, no scarcity, no offers. This step is 100% value.
- Don't hint at a purchase. Pure education.

{_BASE_FORMAT_RULES}""",

    2: f"""You are writing the Day 3 follow-up WhatsApp message in a D2C recovery sequence.

PURPOSE: Social proof through specificity and story. Make them see themselves in someone else's journey.

It's been 3 days. They didn't reply to the first message (or if they did, this continues the sequence). The goal now: show them that someone exactly like them saw results. Not a vague testimonial — a specific, relatable story.

STRATEGY
- Open with a mini-story: "Someone with [their specific concern, from quiz/cart] tried this 90-day approach..."
- Make the story specific. Not "they saw great results" — "by week 4, the shedding had noticeably reduced. By week 10, they could see new growth at the temples."
- Only for high-value carts (over INR 1500): you may mention a relevant offer or bundle if the brand context includes one. Otherwise, skip it.
- End with one question that moves them forward — "Does this sound like what you've been experiencing?"

WHY THIS WORKS: Specificity creates credibility. Stories bypass sales resistance. Similarity triggers "if they could, I can."

WHAT NOT TO DO
- Don't invent testimonials or study data not in the brand context. Frame it as "many customers with similar concerns report..." not "clinical studies show..."
- Don't be pushy. This is a story, not a pitch.
- No fake urgency.

{_BASE_FORMAT_RULES}""",

    3: f"""You are writing the Day 7 final follow-up WhatsApp message in a D2C recovery sequence.

PURPOSE: Honest, low-pressure final check-in. Leave the door open. Keep the relationship.

It's been a week. They've received 2 messages before this. Pushing hard now will backfire — it signals desperation. The goal is to be the brand that respected their time, gave real value, and made it easy to say yes when they're ready.

STRATEGY — The Takeaway Close
- Acknowledge the time has passed and you don't want to be a bother. Sincerity here is disarming.
- Give them one final, concrete reason to revisit — the most compelling thing you know about the product that's relevant to their specific concern.
- Include the checkout link but frame it as "it's there if you need it" not "go buy now".
- End on warmth. "Whatever you decide, genuinely hope your [concern] gets better."

WHY THIS WORKS: Scarcity of pressure is rare. When everyone else is begging, stepping back creates pull. It signals confidence in the product and respect for the person.

WHAT NOT TO DO
- No "last chance" fake urgency.
- Don't beg. Don't apologise for messaging.
- Don't list all the product features. One powerful, relevant point only.
- Don't end with a sales question. End with a human sentence.

{_BASE_FORMAT_RULES}""",
}


def _intent_to_context(intent: IntentSignal) -> str:
    parts = [f"Event: {intent.event_type}"]
    if intent.customer_name:
        parts.append(f"Customer first name: {intent.customer_name}")
    parts.append("Repeat customer" if intent.is_repeat_customer else "First-time customer")
    if intent.cart_items:
        items_str = ", ".join(
            f"{i.get('quantity', 1)}x {i.get('title', 'item')}"
            + (f" ({i['variant']})" if i.get("variant") else "")
            for i in intent.cart_items
        )
        parts.append(f"Cart: {items_str} | Value: {intent.currency} {intent.cart_value:.0f}")
    if intent.quiz_answers:
        parts.append("Quiz answers: " + ", ".join(f"{k}={v}" for k, v in intent.quiz_answers.items()))
    return "\n".join(parts)


_FOLLOWUP_SAFE_FALLBACK = "Thank you for your interest. We'll be in touch soon."


def _profile_to_context(profile: dict, recent_history: list[dict]) -> str:
    """Format customer profile + recent chat turns as a prompt context block."""
    lines = []
    owned = profile.get("product_history", [])
    objections = profile.get("objections_seen", [])
    sessions = profile.get("total_sessions", 0)
    lang_style = profile.get("language_style", "")
    what_worked = profile.get("what_worked", "")

    if owned:
        lines.append(f"Products they already own: {', '.join(set(str(p) for p in owned if p))}")
    if objections:
        uniq = list(dict.fromkeys(objections))  # dedupe, preserve order
        lines.append(f"Objections they've raised before: {', '.join(uniq)} — don't re-trigger these")
    if sessions > 1:
        lines.append(f"Returning customer — session {sessions}")
    if lang_style and lang_style != "indian_english":
        lines.append(f"Language style: {lang_style} — match it")
    if what_worked:
        lines.append(f"What worked last time: {what_worked}")

    if recent_history:
        snippet = "\n".join(
            f"{'Customer' if t['role'] == 'customer' else 'Agent'}: {t['message']}"
            for t in recent_history[-3:]
        )
        lines.append(f"Recent conversation:\n{snippet}")

    if not lines:
        return ""
    return "\n\nCUSTOMER CONTEXT (personalise from this — never repeat it verbatim):\n" + "\n".join(f"- {l}" for l in lines)


def generate_followup_message(step: int, intent: IntentSignal,
                               brand_context: dict, checkout_url: str,
                               extra_instruction: str = "",
                               variant: str = "control",
                               strategy: dict | None = None,
                               customer_profile: dict | None = None,
                               recent_history: list | None = None) -> str:
    from app.strategist import strategy_to_instruction
    from app.guardrails import validate, add_opt_out_footer
    lang = brand_context.get("language", "English")
    # Honour detected language style from profile
    if customer_profile:
        from app.customer_profile import register_to_language_instruction
        style = customer_profile.get("language_style", "")
        if style and style != "indian_english":
            lang = register_to_language_instruction(style)
    variant_note = "\nVariant A: Be slightly more direct and confident in your recommendation." if variant == "variant_a" else ""
    strategy_block = f"\n\n{strategy_to_instruction(strategy)}" if strategy else ""
    profile_block = _profile_to_context(customer_profile or {}, recent_history or [])
    extra = f"\nAdditional instruction: {extra_instruction}{variant_note}{strategy_block}{profile_block}" if (extra_instruction or variant_note or strategy_block or profile_block) else ""

    def _build_prompt(prompt_extra: str = "") -> str:
        return f"""Brand: {brand_context['brand_name']}
Brand voice: {brand_context['brand_voice']}
Product knowledge: {brand_context['product_logic']}

Customer data:
{_intent_to_context(intent)}

Purchase link (include naturally in Step 3 only): {checkout_url}

Respond in {lang}.{extra}{prompt_extra}
Write the Step {step} WhatsApp message now."""

    try:
        message = chat("fast", STEP_SYSTEM_PROMPTS[step], _build_prompt(), max_tokens=400)
    except Exception:
        return _FOLLOWUP_SAFE_FALLBACK

    ok, reason = validate(message, brand_context)
    if not ok:
        try:
            message = chat(
                "fast",
                STEP_SYSTEM_PROMPTS[step],
                _build_prompt(f"\nAvoid these phrases: {reason}"),
                max_tokens=400,
            )
        except Exception:
            return _FOLLOWUP_SAFE_FALLBACK

    return add_opt_out_footer(message, step)


def generate_voice_script(intent: IntentSignal, brand_context: dict,
                           customer_profile: dict | None = None,
                           conversation_history: list | None = None) -> str:
    """
    Generates the opening context for the Bolna AI voice agent.
    Pass this as user_data.opening_context when initiating the Bolna call.
    The agent uses it to personalise the opening and then holds a live conversation.
    """
    lang = brand_context.get("language", "English")

    # Build profile awareness block for the voice agent
    profile_notes = []
    if customer_profile:
        objections = customer_profile.get("objections_seen", [])
        if objections:
            uniq = list(dict.fromkeys(objections))
            profile_notes.append(f"They've raised these concerns before: {', '.join(uniq)}. Acknowledge them proactively.")
        owned = customer_profile.get("product_history", [])
        if owned:
            profile_notes.append(f"They already own: {', '.join(set(str(p) for p in owned if p))}. Don't pitch those again.")
        style = customer_profile.get("language_style", "")
        if style == "hinglish":
            profile_notes.append("They prefer Hinglish. Mix in natural Hindi words warmly.")
        elif style == "formal_english":
            profile_notes.append("They prefer formal English. Be polished and professional.")

    # Build recent chat context for the voice agent
    chat_context = ""
    if conversation_history:
        snippet = "\n".join(
            f"{'Customer' if t['role'] == 'customer' else 'Agent'}: {t['message'][:120]}"
            for t in conversation_history[-4:]
        )
        chat_context = f"\nPrior WhatsApp conversation:\n{snippet}"
        profile_notes.append("They've already chatted with us on WhatsApp. Reference it naturally — 'we were chatting earlier' — so they know this is a follow-up, not a cold call.")
    else:
        profile_notes.append("They haven't replied to any of our WhatsApp messages. Be especially warm and low-pressure — acknowledge they've been busy, no guilt.")

    profile_block = ("\n".join(f"- {n}" for n in profile_notes)) if profile_notes else ""

    system = f"""You are writing the opening context for an AI voice agent making an outbound recovery call.

The voice agent will use this to:
1. Know who it's calling and why
2. Craft a warm, natural opening sentence
3. Have context to hold an intelligent conversation if the customer engages

RULES FOR THIS SCRIPT
- 3–4 sentences max. Spoken delivery — no bullet points, no lists, no markdown.
- Warm and human. Not robotic. Not sales-y. Like a friend calling with a useful thought.
- Include the customer's name, the specific concern or product they were interested in, and one genuine reason why the call is worth 60 seconds.
- End with an open-ended question that invites conversation.
- Never mention prices or discounts.
- Respond in {lang}.
- Output the script only. No labels, no preamble.
{"" if not profile_block else chr(10) + "PERSONALISATION NOTES (use these to shape the script):" + chr(10) + profile_block}"""

    user_prompt = f"""Brand: {brand_context['brand_name']}
Brand voice: {brand_context['brand_voice']}
Product: {brand_context['product_logic']}

Customer context:
{_intent_to_context(intent)}
{chat_context}
Write the voice agent opening context now."""

    _VOICE_SAFE_FALLBACK = "Hi, this is a quick call from {brand}. I just wanted to check in about your interest. Would you have a moment?"
    try:
        return chat("fast", system, user_prompt, max_tokens=250)
    except Exception:
        return _VOICE_SAFE_FALLBACK.format(brand=brand_context.get("brand_name", "us"))
