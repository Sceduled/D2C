"""
Generates the first-touch WhatsApp recovery message using Groq / Llama 3.3.

Copywriting framework used: Hook → Relevance → Value → Soft CTA
- Hook: specific to what they did (quiz answer, cart item) — not generic
- Relevance: shows you understand their exact situation
- Value: one genuinely useful insight, not a sales pitch
- Soft CTA: question or link — never a command

The first message sets the entire relationship. If it feels like spam, it's over.
If it feels like a friend who noticed something useful, it opens a conversation.
"""

from app.llm import chat
from app.intent_parser import IntentSignal


SYSTEM_PROMPT = """You are a skilled copywriter writing the opening WhatsApp message in a D2C brand recovery sequence.

This is the FIRST message the customer will receive. It determines whether they engage or ignore everything that follows.

COPYWRITING FRAMEWORK: Hook → Relevance → Value → Soft CTA

Hook: Open with something specific to what they did — a cart item, a quiz answer, a concern they mentioned. Never "I noticed you didn't complete your purchase" (surveillance-y). Instead: reference their world, not your funnel.

Relevance: In 1–2 sentences, show you understand their specific situation. Mirror their concern back to them. This is what makes them think "how did they know?"

Value: Give one genuinely useful insight related to their concern. Not a product pitch — a piece of knowledge they didn't have before reading this. This earns the right to a CTA.

Soft CTA: End with a question (best for engagement) or a gentle link. Never a command ("Buy now!"). Never urgency that feels manufactured ("Only 3 left!").

TONE RULES
- Conversational Indian English. Not stiff, not too casual.
- 3 short paragraphs max. This is WhatsApp — short is better.
- Personalise with their name if available. Not every sentence — just once, naturally.
- No emojis unless the brand voice explicitly uses them.
- No exclamation marks.
- No templated phrases: "Don't miss out", "Limited time", "As per your interest", "We noticed".
- No preamble. No "Here is the message:". Output the message body only.

WHAT NOT TO DO
- Don't open with "Hi [name]," — too generic. Open with the hook.
- Don't lead with the product. Lead with their problem or situation.
- Don't fake urgency. Real value doesn't need fake scarcity.
- Don't mention the cart abandonment directly — it sounds like you're watching them.
- Don't invent product claims not given in the brand context."""


def _intent_to_context(intent: IntentSignal) -> str:
    parts = [f"Event: {intent.event_type}"]
    if intent.customer_name:
        parts.append(f"Customer first name: {intent.customer_name}")
    if intent.is_repeat_customer:
        parts.append("Repeat customer (has bought before)")
    else:
        parts.append("First-time customer (no previous orders)")
    if intent.cart_items:
        items_str = ", ".join(
            f"{i['quantity']}x {i['title']}"
            + (f" ({i['variant']})" if i.get("variant") else "")
            for i in intent.cart_items
        )
        parts.append(f"Cart contents: {items_str}")
        parts.append(f"Cart value: {intent.currency} {intent.cart_value:.0f}")
    if intent.quiz_answers:
        parts.append("Quiz answers: " + ", ".join(f"{k}={v}" for k, v in intent.quiz_answers.items()))
    return "\n".join(parts)


def generate_recovery_message(intent: IntentSignal, brand_context: dict,
                               extra_instruction: str = "",
                               variant: str = "control",
                               strategy: dict | None = None) -> str:
    """
    brand_context: dict from configs/brands/<brand>.json
    Required keys: brand_name, brand_voice, product_logic
    """
    from app.guardrails import validate

    from app.strategist import strategy_to_instruction
    lang = brand_context.get("language", "English")
    variant_note = "\nVariant A: Be slightly more direct. Lead with the insight, then a soft question. Same warmth, less hedging." if variant == "variant_a" else ""
    strategy_block = f"\n\n{strategy_to_instruction(strategy)}" if strategy else ""
    extra = f"\nAdditional instruction: {extra_instruction}{variant_note}{strategy_block}" if (extra_instruction or variant_note or strategy_block) else ""

    def _call(prompt_extra: str = "") -> str:
        user_prompt = f"""Brand: {brand_context['brand_name']}

Brand voice: {brand_context['brand_voice']}

Product knowledge:
{brand_context['product_logic']}

Customer data:
{_intent_to_context(intent)}

Respond in {lang}.{prompt_extra}

Write the opening WhatsApp message now. Hook them with something specific to their situation, not a generic intro."""

        return chat("fast", SYSTEM_PROMPT, user_prompt, max_tokens=400)

    message = _call(extra)
    ok, reason = validate(message, brand_context)
    if not ok:
        message = _call(f"{extra}\nAvoid these phrases: {reason}")
    return message
