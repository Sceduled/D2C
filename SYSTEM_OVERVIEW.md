# D2C Agentic Recovery Platform — System Overview

## What It Is

An   **AI-powered abandoned cart recovery platform** for D2C brands. When a customer abandons their cart, the system automatically contacts them over WhatsApp, has a real conversation, and tries to recover the sale — without any human on the brand's side doing anything.

---

## Two Ways a Sequence Starts

### Entry Point A — Cart Abandoned

The brand's Shopify or WooCommerce store sends a webhook the moment a cart is abandoned:

```
POST /webhooks/{brand_id}/shopify/cart-abandoned
POST /webhooks/{brand_id}/woocommerce/cart-abandoned
```

The system gets: customer name, phone, cart items, cart value, repeat buyer flag.

### Entry Point B — Quiz Completed

Many D2C brands run a hair/skin/health concern quiz on their website before showing products. When a visitor completes it:

```
POST /webhooks/{brand_id}/quiz-completed
```

The system gets: customer name, phone, and their quiz answers — e.g. `concern=thinning`, `age_band=25_35`, `duration_of_concern=2 years`.

**Quiz answers do significantly more work than a cart payload:**

- The Strategist uses them to understand the *root concern*, not just what the customer clicked on
- The ghost profile derives `life_stage` from `age_band`, `concern_urgency` from `duration_of_concern`, and sets `decision_style = researcher` (they took time to fill out a quiz — they're researching, not impulse buying)
- The first message and all follow-ups are personalized to their specific answers
- The replenishment sequence later uses their quiz `concern` to make the reorder message relevant
- A quiz lead with `duration=2 years` is treated as a chronic skeptic → `trust_build` strategy with 4 steps and zero pitch in message 1

In short: a quiz lead gives the AI far more signal to work with than a cold cart abandonment. The messaging is markedly more personalized as a result.

Both entry points flow into the same pipeline from Step 2 onwards.

### When a Customer Does Both (Quiz + Cart)

If the same customer fills the quiz *and then* abandons a cart, the system merges the two signals instead of running two separate sequences:

1. When the cart webhook arrives, the system looks up any prior quiz sequence for that phone
2. The quiz answers (`concern`, `age_band`, `duration_of_concern` etc.) are merged into the cart's intent
3. The quiz sequence is suppressed and its scheduled jobs cancelled — only one sequence continues
4. The result: a single cart recovery sequence that knows both **what they left in the cart** and **why they came to the site** — the most personalized possible combination

Example: Priya filled the quiz (`concern=hairfall`, `age_band=25_35`, `duration=2 years`) and then left DHT Blocker in her cart. Without merging, the cart message would just say "you left DHT Blocker behind." With merging, it says "you mentioned you've been dealing with hairfall for 2 years — DHT Blocker is specifically formulated for that."

---

## How It Works, Step by Step

### Step 1 — Webhook Fires, Data Extracted

The brand's store sends a webhook to the platform:

```
POST /webhooks/{brand_id}/shopify/cart-abandoned
POST /webhooks/{brand_id}/woocommerce/cart-abandoned
POST /webhooks/{brand_id}/quiz-completed
```

The system extracts customer name, phone, cart items, cart value, repeat buyer flag, and quiz answers if present.

**Idempotency:** If the same customer abandons the same cart twice (webhook fires twice), the system detects the duplicate via a SHA-256 key and creates only one recovery sequence. No double-messaging.

---

### Step 2 — AI Strategist Picks the Approach

Before sending anything, the platform runs an LLM call (LLaMA 70B via Groq) to analyze the full customer context and decide *how* to approach this specific person:

| Strategy | When it's used |
|---|---|
| `discovery` | First-timer still exploring — lead with education, zero pitch |
| `routine_completion` | Owns Product A, abandoned Product B — "the missing piece" angle |
| `resell` | Abandoned something they already own — restock/reorder angle |
| `trust_build` | Chronic concern, skeptic, tried-everything profile — proof + honesty first |
| `re_engage` | Had a sequence before, went cold — completely different angle from last time |
| `upgrade` | On basic product, abandoned premium — "ready for next level" |
| `cross_sell` | Abandoned one item but profile suggests they need more |
| `bundle_push` | Multiple items or high-AOV cart — complete kit angle |

The strategy also determines:
- **Tone** (warm / expert / empathetic / direct)
- **Urgency** (none / low / medium / high — never artificial)
- **Language style** (Hinglish / formal English / casual / Hindi romanised / native script)
- **Number of follow-up steps** (2 if decisive repeat buyer → 4 if skeptic/chronic concern)
- **What to explicitly avoid** (don't pitch DHT Blocker to someone who owns it; don't use scarcity on a chronic skeptic — it destroys trust)

If Groq fails or returns unparseable JSON, the system falls back to a deterministic rules engine. No crashes, no silent gaps.

---

### Step 3 — Step 0: First WhatsApp Message Goes Out Immediately

A personalized message is generated and sent via AiSensy (WhatsApp Business API). Every word is shaped by the strategy:

- **Trust-build strategy** → no pitch, just empathy and one honest insight
- **Bundle strategy** → "you picked 3 things that actually work better together"
- **Resell strategy** → "you've seen the results — keep the momentum going"
- **Re-engage strategy** → "no pitch this time, just one honest thing I think is relevant to you"

If the send fails (AiSensy 500, network error, timeout) → the message enters a **retry queue** with exponential backoff:

```
Attempt 1 → retry in 5 min
Attempt 2 → retry in 30 min
Attempt 3 → retry in 2 hours
Attempt 4 → marked dead, logged for review
```

---

### Step 4 — Four Follow-Up Jobs Are Scheduled

Steps 1, 2, 3, and 4 are queued in APScheduler with time delays. Before each step fires, **five gates** are checked in order:

| Gate | What It Checks |
|---|---|
| 1 — Suppressed | Is the sequence already cancelled / completed / suppressed? |
| 2 — Blacklisted | Is this phone on the opt-out blacklist? |
| 3 — Active conversation | Is the customer currently in a live chat or already handed off to a human? |
| 4 — Send window | Is it within the brand's allowed send window? (default: 9am–9pm IST) |
| 5 — Daily cap | Has the daily message cap already been hit for this sequence? |

If any gate fails → the step is skipped or rescheduled to the next window open time. No message goes out.

**Step 4 is a voice call** via Retell AI. A human-like AI voice agent calls the customer. If no answer → retried up to 3 times, then falls back to WhatsApp. If voicemail → immediate WhatsApp fallback. The full call transcript is stored and analyzed for signals.

---

### Step 5 — Customer Replies on WhatsApp

Every inbound reply arrives at:

```
POST /webhooks/{brand_id}/whatsapp/message-received
```

Three signals are checked immediately, in priority order:

**1. Opt-Out** ("STOP", "unsubscribe", "quit", "cancel", "remove me")
→ Phone blacklisted instantly. All scheduled jobs cancelled. Opt-out confirmation sent. Done.

**2. Human Handoff** ("refund", "complaint", "speak to manager", "legal", "lawsuit")
→ Sequence marked `handed_off`. All future jobs cancelled. A 4-line AI-generated handoff brief is sent to the brand's support team so they have full context without reading the whole thread.

**3. Hot Lead** ("how do I pay", "ready to order", "checkout", "buy now", "what's the price")
→ Brand alerted immediately. The AI continues the conversation and removes all friction — one link, one clear instruction.

**If none of the above**, the conversation engine generates a reply:

- Reads the full conversation history (last 10 turns)
- Detects the customer's language from Unicode script ranges (Hindi, Tamil, Bengali, Telugu, Kannada, Malayalam, Gujarati, Punjabi) and mirrors it
- Knows their language style from previous messages (Hinglish, formal, casual, native)
- Knows objections they've raised before (price, efficacy, competitors, delivery, timing)
- Follows the strategy brief — tone, angle, what to avoid
- Uses proven objection scripts:
  - *"Too expensive"* → cost-per-day reframe ("less than a cup of chai")
  - *"Does it work?"* → honest answer + curiosity question, not a claim
  - *"I'll think about it"* → "I'm just curious — is there one specific thing you're unsure about?"
  - *"I've tried things before"* → "what didn't work? helps me understand if this would actually be different"

**Smart Reasoning Tier:** The system automatically selects between two AI tiers per reply:

| Tier | Model | When it's used |
|---|---|---|
| Fast | LLaMA 70B (Groq) | First-time customer, simple questions, conversation ≤ 4 turns |
| Reasoning | DeepSeek R1 (Groq) | Returning customer, prior objections on record, OBJECTING/CONSIDERING stage, conversation > 4 turns |

The reasoning tier uses extended chain-of-thought thinking before generating the reply — handling complex objection sequences, multi-session context, and skeptical customers significantly better. The thinking process is stripped before sending; the customer only receives the final message.

**Structured Output:** Every AI reply returns a JSON object — not just a message string:

```json
{ "stage": "CONSIDERING", "emotion": "skeptical", "message": "Honestly, 2 years is a long time..." }
```

`stage` and `emotion` are logged internally. They feed into future strategy decisions — if a customer is `OBJECTING` across sessions, the Strategist knows to open with trust-building on the next sequence rather than pitch.

The reply is sent back on WhatsApp within seconds. The conversation turn is stored. The preferred send hour is updated from the customer's reply timestamp.

---

### Step 6 — Customer Buys

The Shopify or WooCommerce order webhook fires:

```
POST /webhooks/{brand_id}/shopify/order-created
POST /webhooks/{brand_id}/woocommerce/order-created
```

- All active recovery sequences for that phone are **immediately suppressed**
- Attribution is recorded — which step (0–4) converted them
- Customer profile is updated with the purchase, spend, and products bought
- A **replenishment sequence** is scheduled for D+45 (configurable) — proactively nudging a reorder before the product runs out and the customer lapses to a competitor

---

### Step 7 — Customer Memory Persists Across Sessions

Every interaction enriches the customer profile:

| Signal | What's stored |
|---|---|
| Language style | Detected from their message text |
| Objections raised | Price / efficacy / ingredient / delivery / competitor / timing |
| Sentiment trend | Positive / negative / neutral, last 10 sessions |
| Products owned | Updated on every purchase |
| What worked | Strategy type + step that converted |
| What didn't work | Strategy that failed + reason |

The next time the same customer abandons a cart — even months later — the Strategist reads all of this and picks a completely different angle from whatever didn't work last time.

---

## What the Brand Actually Sees

The brand plugs in a webhook and gets back:

| Capability | How |
|---|---|
| Analytics dashboard | `GET /api/analytics/{brand_id}` |
| CSV export of all sequences | `GET /api/analytics/{brand_id}/export.csv` |
| Retry queue health | `GET /api/retry-queue` |
| System health | `GET /health` (SQLite status, retry counts) |
| Human handoff briefs | Emailed to `human_handoff_email` in brand config |
| Multi-brand isolation | Each brand's data is completely isolated by `brand_id` |

The brand configures everything in a JSON file:

```json
{
  "brand_name": "TressaLab",
  "timezone": "Asia/Kolkata",
  "send_window_start": 9,
  "send_window_end": 21,
  "max_messages_per_day": 2,
  "voice_enabled": true,
  "forbidden_words": ["clinically proven", "cure"],
  "product_graph": { ... },
  "checkout_url": "https://...",
  "human_handoff_email": "support@brand.com"
}
```

---

## Channel Routing

```
WhatsApp (AiSensy)    ← primary channel
    ↓ if no phone
Email (SendGrid)      ← fallback
    ↓ if email also missing
Skip                  ← logged, not crashed

Voice (Retell AI)     ← step 4 only, if voice_enabled = true
    ↓ no answer × 3
WhatsApp fallback
    ↓ voicemail
WhatsApp fallback (immediate)
```

---

## Guardrails (Always On)

Every outbound message — regardless of what the AI generates — is checked before sending:

- **Universal forbidden phrases** blocked across all brands: "clinically proven", "guaranteed results", "cure", "FDA approved", "miracle", and others
- **Brand-specific forbidden words** configured per brand
- **Opt-out footer** appended to every follow-up message (step 1+): "Reply STOP to unsubscribe"
- **No double-footer**: if "STOP" is already in the message, footer is not added again

---

## In One Sentence

> The brand installs a webhook on Shopify → every abandoned cart automatically gets a personalized, strategically crafted 4-step WhatsApp + voice recovery sequence, with a live AI that converses with each customer in their own language until they either buy, opt out, or need a human.
