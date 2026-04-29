"""
LLM abstraction layer — swap providers without touching prompt logic.

Priority order (first configured wins):
  1. Anthropic Claude  — ANTHROPIC_API_KEY
  2. OpenAI            — OPENAI_API_KEY
  3. Groq / LLaMA      — GROQ_API_KEY  (current default)

Each provider maps to three tiers:
  "fast"      — cheap, low-latency model  (message gen, replies, voice scripts)
  "smart"     — best reasoning model      (strategy building only)
  "reasoning" — model with extended thinking before answering
                Groq → DeepSeek R1 (strips <think> blocks automatically)
                Anthropic/OpenAI → falls back to smart model

Usage:
  from app.llm import chat
  response = chat("smart",     system_prompt, user_prompt)
  response = chat("fast",      system_prompt, user_prompt)
  response = chat("reasoning", system_prompt, user_prompt)
"""

import re

from app.config import settings


# ---------------------------------------------------------------------------
# Model routing table
# ---------------------------------------------------------------------------

_MODELS = {
    "anthropic": {
        "fast":      "claude-haiku-4-5-20251001",
        "smart":     "claude-sonnet-4-6",
        "reasoning": "claude-sonnet-4-6",   # Sonnet reasons well natively
    },
    "openai": {
        "fast":      "gpt-4o-mini",
        "smart":     "gpt-4o",
        "reasoning": "gpt-4o",
    },
    "groq": {
        "fast":      "llama-3.3-70b-versatile",
        "smart":     "llama-3.3-70b-versatile",
        "reasoning": "deepseek-r1-distill-llama-70b",   # thinks before replying
    },
}


def _strip_thinking(text: str) -> str:
    """Remove DeepSeek R1 <think>...</think> reasoning trace from output."""
    return re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()


def _active_provider() -> str:
    if settings.anthropic_api_key:
        return "anthropic"
    if settings.openai_api_key:
        return "openai"
    if settings.groq_api_key:
        return "groq"
    raise RuntimeError(
        "No LLM API key configured. Set ANTHROPIC_API_KEY, OPENAI_API_KEY, or GROQ_API_KEY."
    )


def chat(tier: str, system: str, user: str, max_tokens: int = 600) -> str:
    """Single-turn chat. tier: 'fast', 'smart', or 'reasoning'."""
    provider = _active_provider()
    model = _MODELS[provider][tier]
    messages = [{"role": "user", "content": user}]
    if provider == "anthropic":
        result = _anthropic(model, system, messages, max_tokens)
    elif provider == "openai":
        result = _openai(model, system, messages, max_tokens)
    else:
        result = _groq(model, system, messages, max_tokens)
    if tier == "reasoning" and provider == "groq":
        result = _strip_thinking(result)
    return result


def chat_messages(tier: str, system: str, messages: list[dict], max_tokens: int = 600) -> str:
    """
    Multi-turn chat — pass the full messages list (role/content dicts).
    Used by conversation_agent where history turns are included.
    tier: 'fast', 'smart', or 'reasoning'
    """
    provider = _active_provider()
    model = _MODELS[provider][tier]
    if provider == "anthropic":
        result = _anthropic(model, system, messages, max_tokens)
    elif provider == "openai":
        result = _openai(model, system, messages, max_tokens)
    else:
        result = _groq(model, system, messages, max_tokens)
    if tier == "reasoning" and provider == "groq":
        result = _strip_thinking(result)
    return result


# ---------------------------------------------------------------------------
# Provider implementations  (messages = list of {"role":..., "content":...})
# ---------------------------------------------------------------------------

def _anthropic(model: str, system: str, messages: list[dict], max_tokens: int) -> str:
    import anthropic
    client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
    msg = client.messages.create(
        model=model,
        max_tokens=max_tokens,
        system=system,
        messages=messages,
    )
    return msg.content[0].text.strip()


def _openai(model: str, system: str, messages: list[dict], max_tokens: int) -> str:
    try:
        import openai
    except ImportError:
        raise RuntimeError("openai package not installed. Run: pip install openai")
    client = openai.OpenAI(api_key=settings.openai_api_key)
    full = ([{"role": "system", "content": system}] if system else []) + messages
    resp = client.chat.completions.create(
        model=model,
        max_tokens=max_tokens,
        messages=full,
    )
    return resp.choices[0].message.content.strip()


def _groq(model: str, system: str, messages: list[dict], max_tokens: int) -> str:
    from groq import Groq
    client = Groq(api_key=settings.groq_api_key)
    full = ([{"role": "system", "content": system}] if system else []) + messages
    resp = client.chat.completions.create(
        model=model,
        max_tokens=max_tokens,
        messages=full,
    )
    return resp.choices[0].message.content.strip()
