# D2C Agentic Recovery Platform — Complete Project Documentation

> Last updated: 2026-04-27  
> Stack: FastAPI · PostgreSQL · APScheduler · WhatsApp (AiSensy/Wati/Meta) · Retell AI · Claude/GPT/Groq · React + Vite + Tailwind v4

---

## Table of Contents

1. [What This System Does](#1-what-this-system-does)
2. [High-Level Architecture](#2-high-level-architecture)
3. [Project Structure (A–Z File Index)](#3-project-structure)
4. [Environment Configuration](#4-environment-configuration)
5. [Database Schema](#5-database-schema)
6. [Core Workflows](#6-core-workflows)
   - 6.1 Cart Abandonment Recovery
   - 6.2 Quiz / Lead Form Intake
   - 6.3 Conversation Engine (Inbound Messages)
   - 6.4 Follow-up Sequence (Scheduler)
   - 6.5 Voice Call (Step 4)
   - 6.6 Purchase Detection & Suppression
   - 6.7 Replenishment (D+45)
   - 6.8 Retry Queue
   - 6.9 Consent Management
   - 6.10 Opt-out / Blacklist
7. [AI Brain — How It Thinks](#7-ai-brain--how-it-thinks)
   - 7.1 LLM Abstraction Layer
   - 7.2 Strategy Builder (Strategist)
   - 7.3 Message Generator (Step 0)
   - 7.4 Follow-up Generator (Steps 1–4)
   - 7.5 Conversation Agent (Inbound)
   - 7.6 Customer Profile & Memory
   - 7.7 Learning Loop
8. [All API Endpoints](#8-all-api-endpoints)
9. [Integrations](#9-integrations)
   - 9.1 WhatsApp (AiSensy / Wati / Meta Cloud API)
   - 9.2 Retell AI (Voice)
   - 9.3 Shopify
   - 9.4 WooCommerce
   - 9.5 CRM (HubSpot / Zoho / Generic Webhook)
   - 9.6 SendGrid (Email)
   - 9.7 Sentry
10. [Safety & Compliance](#10-safety--compliance)
11. [A/B Testing System](#11-ab-testing-system)
12. [Admin UI (React)](#12-admin-ui-react)
13. [Admin UI (Jinja2/HTMX Legacy)](#13-admin-ui-jinja2htmx-legacy)
14. [Running the System](#14-running-the-system)
15. [Configuration Reference](#15-configuration-reference)
16. [Key Design Decisions & Trade-offs](#16-key-design-decisions--trade-offs)

---

## 1. What This System Does

This is an **AI-powered abandoned cart recovery platform** built for D2C (Direct-to-Consumer) brands. When a shopper abandons a cart (or completes a product quiz), the system:

1. Sends an AI-personalised first WhatsApp message within seconds
2. Follows up automatically over the next 8 days (4 scheduled steps)
3. Carries on a full two-way AI conversation if the customer replies
4. Detects buying intent and alerts the brand (hot lead)
5. Escalates to a human when needed (handoff)
6. Makes a voice call on Day 8 as a final touch
7. Suppresses the sequence immediately when the customer buys
8. Schedules a replenishment nudge 45 days after purchase
9. Learns from every outcome to improve future messages

The system serves **multiple brands** from a single deployment, each with its own `brand_id`, voice, product knowledge, and configuration.

---

## 2. High-Level Architecture

```
                        ┌─────────────────────────────────────────────┐
                        │              Ecommerce Platform              │
                        │  (Shopify / WooCommerce / Quiz tool)         │
                        └──────────────────┬──────────────────────────┘
                                           │ Webhooks (HMAC-signed)
                                           ▼
┌──────────────────────────────────────────────────────────────────────────┐
│                         FastAPI Server (port 8000)                       │
│                                                                          │
│  ┌─────────────┐   ┌────────────┐   ┌──────────────┐   ┌─────────────┐ │
│  │  Intake     │   │ Conversation│   │  Scheduler   │   │  Admin API  │ │
│  │  (_intake)  │   │  Engine     │   │  (APScheduler│   │  + UI       │ │
│  └──────┬──────┘   └─────┬──────┘   └──────┬───────┘   └─────────────┘ │
│         │                │                  │                            │
│         ▼                ▼                  ▼                            │
│  ┌─────────────────────────────────────────────────────────────────┐    │
│  │                         AI Brain                                │    │
│  │  Strategist → MessageGenerator → ConversationAgent → Learning  │    │
│  └────────────────────────────┬────────────────────────────────────┘    │
│                               │                                          │
│         ┌─────────────────────┼──────────────────────┐                  │
│         ▼                     ▼                      ▼                  │
│  ┌─────────────┐   ┌──────────────────┐   ┌──────────────────┐         │
│  │ LLM Router  │   │    PostgreSQL     │   │  Channel Layer   │         │
│  │ Claude/GPT/ │   │    (+ SQLite      │   │  WhatsApp/Email/ │         │
│  │ Groq        │   │     fallback)     │   │  Voice (Retell)  │         │
│  └─────────────┘   └──────────────────┘   └──────────────────┘         │
└──────────────────────────────────────────────────────────────────────────┘
                                           │
                                           ▼
                            ┌──────────────────────────┐
                            │     React Admin UI       │
                            │     (port 5173)          │
                            │  Dashboard / Sequences / │
                            │  Conversations / CRM /   │
                            │  Customers / Queue       │
                            └──────────────────────────┘
```

**Data flow summary:**
- Events arrive as webhooks → `_intake()` → Strategist → MessageGenerator → WhatsApp send → DB record → APScheduler jobs queued
- Customer replies → `whatsapp_message_received` → ConversationAgent → AI reply → WhatsApp send
- APScheduler fires scheduled jobs → 5-gate check → FollowupGenerator → WhatsApp/Voice send
- Purchases → suppress all active sequences → update customer profile → schedule replenishment

---

## 3. Project Structure

```
D2c/
├── .env                        # Live secrets (never commit)
├── .env.example                # Template
├── brand.json                  # Brand config: product graph, AB test, CRM, forbidden words
├── whatsapp_templates.json     # Meta-approved template names per step
├── requirements.txt            # Python dependencies
├── manage.py                   # Management CLI (DB migrations, etc.)
├── onboard.py                  # Brand onboarding helper script
├── demo.py                     # Demo runner script
│
├── app/
│   ├── main.py                 # FastAPI app: all webhook + analytics + admin routes
│   ├── config.py               # Pydantic settings (loads from .env)
│   ├── db.py                   # Full database ORM (SQLite + PostgreSQL dual-mode)
│   ├── auth.py                 # X-D2C-Api-Key webhook authentication
│   ├── brand_loader.py         # Brand config loader + cache
│   │
│   │── AI Brain ───────────────────────────────────────────────────────────
│   ├── llm.py                  # LLM abstraction: fast/smart tiers, Claude→GPT→Groq
│   ├── strategist.py           # Pre-message strategy: 8 strategies, segment-aware
│   ├── message_generator.py    # Step-0 first-touch message generation
│   ├── followup_generator.py   # Steps 1–4 follow-up messages + voice script
│   ├── conversation_agent.py   # Inbound reply generation + signal detection
│   ├── customer_profile.py     # Cross-session memory, ghost profiles, language detect
│   ├── learning.py             # Outcome recording, few-shot feedback, strategy scoring
│   │
│   │── Execution ──────────────────────────────────────────────────────────
│   ├── scheduler.py            # APScheduler: 4 follow-up steps + retry processor
│   ├── intent_parser.py        # Webhook payload → IntentSignal dataclass
│   ├── send_window.py          # Timezone-aware send window enforcement
│   ├── replenishment.py        # D+45 reorder nudge scheduler + generator
│   ├── shopify_sync.py         # Historical Shopify order import
│   │
│   │── Channels ───────────────────────────────────────────────────────────
│   ├── whatsapp_sender.py      # WhatsApp send: Wati → Meta → AiSensy → stub
│   ├── voice_handler.py        # Retell AI call event handler
│   ├── voice_sender.py         # Retell AI outbound call initiator
│   ├── channels/
│   │   ├── base.py             # BaseChannel abstract class
│   │   ├── whatsapp.py         # WhatsApp channel implementation
│   │   ├── email.py            # Email channel (SendGrid)
│   │   └── voice.py            # Voice channel (Retell)
│   │
│   │── Safety ─────────────────────────────────────────────────────────────
│   ├── guardrails.py           # Forbidden phrase validation + opt-out footer
│   ├── dnd_check.py            # TRAI DND registry lookup (India compliance)
│   ├── phone.py                # E.164 phone number normalization
│   │
│   │── CRM ────────────────────────────────────────────────────────────────
│   ├── crm/
│   │   ├── dispatcher.py       # CRM event router (fire-and-forget)
│   │   ├── base.py             # BaseCRM abstract class
│   │   ├── hubspot.py          # HubSpot integration
│   │   ├── zoho.py             # Zoho CRM integration
│   │   └── generic_webhook.py  # Generic webhook CRM
│   │
│   │── Admin ──────────────────────────────────────────────────────────────
│   ├── admin.py                # Jinja2/HTMX admin UI routes
│   ├── admin_api.py            # JSON admin API (used by React UI)
│   ├── dashboard.py            # Analytics queries
│   └── templates/              # Jinja2 HTML templates
│       ├── dashboard.html      # Public analytics page
│       └── admin/              # Admin UI templates
│
├── admin-ui/                   # React + Vite + TypeScript frontend
│   ├── src/
│   │   ├── App.tsx             # Routes + QueryClientProvider
│   │   ├── lib/
│   │   │   ├── api.ts          # Axios client (baseURL /admin/api, cookie auth)
│   │   │   └── utils.ts        # cn(), fmt(), shortDate(), shortTs()
│   │   ├── components/
│   │   │   ├── Sidebar.tsx     # Dark gradient nav
│   │   │   ├── PageHeader.tsx  # Top bar with live clock
│   │   │   ├── StatCard.tsx    # Gradient metric card
│   │   │   └── Badge.tsx       # Status badge
│   │   └── pages/
│   │       ├── Login.tsx
│   │       ├── Dashboard.tsx
│   │       ├── Sequences.tsx
│   │       ├── Conversations.tsx
│   │       ├── CRM.tsx
│   │       ├── Customers.tsx
│   │       └── Queue.tsx
│   └── vite.config.ts          # Vite + proxy /admin/api → localhost:8000
│
└── tests/                      # 20+ test files covering all modules
```

---

## 4. Environment Configuration

All configuration is loaded by `app/config.py` using Pydantic Settings from `.env`.

| Variable | Default | Purpose |
|---|---|---|
| `BRAND_ID` | `yourbrand` | Internal slug — used as DB partition key |
| `BRAND_NAME` | `YourBrand` | Display name in messages and admin |
| `BRAND_VOICE` | `Warm and helpful.` | Persona instructions injected into every LLM prompt |
| `ADVISOR_NAME` | `Alex` | The AI advisor's name shown to customers |
| `ADVISOR_INTRO` | `Alex here from YourBrand` | Opening line for messages |
| `CHECKOUT_URL` | _(empty)_ | Cart URL appended to follow-ups with UTM params |
| `PRODUCT_LOGIC` | _(empty)_ | Brand-specific product knowledge injected into prompts |
| `TIMEZONE` | `Asia/Kolkata` | Send window timezone |
| `SEND_WINDOW_START` | `9` | Earliest send hour (24h, local time) |
| `SEND_WINDOW_END` | `21` | Latest send hour (24h, local time) |
| `MAX_MESSAGES_PER_DAY` | `2` | Daily message cap per sequence |
| `MAX_CONVERSATION_TURNS` | `10` | After N turns the AI returns to scheduled mode |
| `REPLENISHMENT_DELAY_DAYS` | `45` | Days after purchase before sending reorder nudge |
| `CONSENT_REQUIRED` | `false` | Block all outreach until explicit consent recorded |
| `VOICE_ENABLED` | `true` | Enable Step 4 voice calls |
| `VOICE_CONSENT_REQUIRED` | `false` | Require separate voice consent |
| `HUMAN_HANDOFF_EMAIL` | _(empty)_ | Email to notify on handoff / hot lead |
| `WEBHOOK_API_KEY` | _(empty)_ | Value expected in `X-D2C-Api-Key` header |
| `ANTHROPIC_API_KEY` | _(empty)_ | Claude (Haiku/Sonnet) — preferred LLM |
| `OPENAI_API_KEY` | _(empty)_ | GPT-4o / 4o-mini — second choice |
| `GROQ_API_KEY` | _(empty)_ | Llama 3.3 — fallback LLM |
| `AISENSY_API_KEY` | _(empty)_ | AiSensy WhatsApp API key |
| `AISENSY_CAMPAIGN_NAME` | `cart_recovery_v1` | AiSensy campaign name for Step 0 template |
| `WATI_API_ENDPOINT` | _(empty)_ | Wati API base URL |
| `WATI_ACCESS_TOKEN` | _(empty)_ | Wati access token |
| `WHATSAPP_PHONE_NUMBER_ID` | _(empty)_ | Meta Cloud API phone number ID |
| `WHATSAPP_ACCESS_TOKEN` | _(empty)_ | Meta Cloud API permanent token |
| `SHOPIFY_WEBHOOK_SECRET` | _(empty)_ | Shopify HMAC secret for signature verification |
| `RETELL_API_KEY` | _(empty)_ | Retell AI API key |
| `RETELL_AGENT_ID` | _(empty)_ | Retell AI agent ID |
| `RETELL_FROM_NUMBER` | _(empty)_ | Caller ID for outbound calls |
| `SENDGRID_API_KEY` | _(empty)_ | SendGrid API key |
| `SENDGRID_FROM_EMAIL` | `noreply@yourbrand.com` | From address for handoff emails |
| `SEND_LIVE` | `false` | `false` = stub mode (logs to file, never sends real messages) |
| `DEMO_FAST_SEQUENCE` | `false` | `true` = steps fire at 10s/20s/30s/40s (demo only) |
| `ADMIN_API_KEY` | _(empty)_ | `X-Admin-Key` for internal admin endpoints |
| `DATABASE_URL` | _(empty)_ | PostgreSQL connection string (falls back to SQLite) |
| `RATE_LIMIT_ENABLED` | `true` | Enable SlowAPI rate limiting |
| `SENTRY_DSN` | _(empty)_ | Sentry error tracking DSN |
| `OPS_ALERT_EMAIL` | _(empty)_ | Dead retry queue alert recipient |

### brand.json

Supplements `.env` with structured data that can't be expressed as flat env vars:

```json
{
  "product_graph": {},         // Cross-sell / up-sell relationships
  "forbidden_words": [],       // Brand-specific phrases guardrails reject
  "ab_test": {
    "enabled": false,
    "variants": ["control"],
    "weights": [100]
  },
  "crm": {
    "provider": null           // "hubspot" | "zoho" | "generic_webhook" | null
  }
}
```

### whatsapp_templates.json

Meta requires pre-approved templates for first-contact outbound messages:

```json
{
  "step_0": {
    "campaign_name": "cart_recovery_intro_v1"
  }
}
```

---

## 5. Database Schema

The system uses **PostgreSQL** in production (with SQLite as local fallback). The `db.py` file handles both transparently — same query syntax, different connection string.

APScheduler also uses the same DB for its job store (so scheduled jobs survive server restarts).

### Table: `sequences`
Primary record for each recovery campaign instance.

| Column | Type | Notes |
|---|---|---|
| `id` | SERIAL PK | Auto-increment |
| `brand_id` | TEXT | Partition key (matches `.env BRAND_ID`) |
| `phone` | TEXT | E.164 format e.g. +919876543210 |
| `name` | TEXT | Customer name (nullable) |
| `intent_event` | TEXT | `shopify_cart_abandoned`, `quiz_completed`, etc. |
| `intent_json` | TEXT | Full `IntentSignal` serialised as JSON |
| `status` | TEXT | `active` → `in_conversation` → `suppressed` / `handed_off` / `opted_out` / `expired` |
| `idempotency_key` | TEXT UNIQUE | SHA-256 of `brand_id+phone+event+cart_hash` — prevents duplicates |
| `variant` | TEXT | `control`, `variant_a`, etc. |
| `preferred_send_hour` | INT | Hour (UTC) when customer last replied — used to time follow-ups |
| `attribution_step` | INT | Which step led to the purchase (nullable) |
| `replenishment_scheduled` | BOOLEAN | Prevents double-scheduling D+45 job |
| `strategy_json` | TEXT | Strategy output from Strategist, stored for follow-up context |
| `created_at` | TIMESTAMP | |

### Table: `messages_sent`
Audit log of every outbound message.

| Column | Type | Notes |
|---|---|---|
| `id` | SERIAL PK | |
| `sequence_id` | INT FK | → sequences |
| `step` | INT | 0 = first touch, 1–4 = follow-ups, -1 = conversation reply |
| `message` | TEXT | Message body |
| `send_status` | TEXT | `sent`, `stubbed`, `error` |
| `channel` | TEXT | `whatsapp`, `whatsapp_reply`, `voice`, `email` |
| `sent_at` | TIMESTAMP | |

### Table: `conversations`
Bidirectional conversation history for the AI agent.

| Column | Type | Notes |
|---|---|---|
| `id` | SERIAL PK | |
| `sequence_id` | INT FK | → sequences |
| `role` | TEXT | `customer` or `assistant` |
| `message` | TEXT | Full message text |
| `created_at` | TIMESTAMP | |

### Table: `blacklist`
Opted-out phone numbers — no messages ever sent to these.

| Column | Type | Notes |
|---|---|---|
| `phone` | TEXT PK | |
| `reason` | TEXT | `opted_out`, `stop_keyword`, `manual` |
| `sequence_id` | INT | Sequence that triggered the opt-out |
| `raw_message` | TEXT | The exact stop message the customer sent |
| `created_at` | TIMESTAMP | |

### Table: `retry_queue`
Failed sends with exponential backoff retry logic.

| Column | Type | Notes |
|---|---|---|
| `id` | SERIAL PK | |
| `sequence_id` | INT | May be NULL for Step 0 failures |
| `step` | INT | |
| `channel` | TEXT | `whatsapp`, `email` |
| `phone` | TEXT | |
| `message` | TEXT | |
| `attempts` | INT | |
| `max_attempts` | INT | 4 |
| `next_retry_at` | TIMESTAMP | 5m → 30m → 2h → dead |
| `status` | TEXT | `pending`, `succeeded`, `dead` |
| `error_log` | TEXT | Last error message |
| `created_at` | TIMESTAMP | |

### Table: `customer_profiles`
Cross-session AI memory. One row per `(phone, brand_id)`.

| Column | Type | Notes |
|---|---|---|
| `phone` | TEXT | Composite PK |
| `brand_id` | TEXT | Composite PK |
| `total_sessions` | INT | Number of recovery sequences started |
| `purchase_count` | INT | Confirmed purchases |
| `total_spent` | FLOAT | Total revenue attributed (₹) |
| `product_history` | JSON | List of product titles purchased / browsed |
| `objections_seen` | JSON | List of objections expressed by this customer |
| `sentiment_log` | JSON | Rolling list of `positive` / `negative` / `neutral` signals |
| `language_style` | TEXT | `hindi_romanised`, `hinglish`, `formal_english`, `casual_english`, `native_script`, etc. |
| `preferred_hour` | INT | Hour (UTC) when customer tends to reply |
| `what_worked` | TEXT | AI summary of successful approaches |
| `what_didnt_work` | TEXT | AI summary of failed approaches |
| `last_session_brief` | TEXT | Summary of the most recent conversation |
| `last_seen_at` | TIMESTAMP | |
| `created_at` | TIMESTAMP | |
| `updated_at` | TIMESTAMP | |

### Table: `voice_calls`
Retell AI call tracking.

| Column | Type | Notes |
|---|---|---|
| `id` | SERIAL PK | |
| `sequence_id` | INT FK | |
| `call_id` | TEXT UNIQUE | Retell's call identifier |
| `phone` | TEXT | |
| `status` | TEXT | `initiated`, `answered`, `no_answer`, `voicemail`, `busy`, `failed` |
| `attempts` | INT | |
| `transcript` | TEXT | Full call transcript (from `call_analyzed` event) |
| `summary` | TEXT | AI-generated call summary |
| `disconnection_reason` | TEXT | Retell's raw disconnection code |
| `created_at` | TIMESTAMP | |
| `updated_at` | TIMESTAMP | |

### Table: `consents`
DPDPA / marketing consent records.

| Column | Type | Notes |
|---|---|---|
| `phone` | TEXT | Composite PK |
| `brand_id` | TEXT | Composite PK |
| `source` | TEXT | `quiz_submit`, `manual_admin`, `whatsapp_optin`, etc. |
| `created_at` | TIMESTAMP | |

### Table: `strategy_outcomes`
AI learning feedback — records what happened after each strategy was used.

| Column | Type | Notes |
|---|---|---|
| `id` | SERIAL PK | |
| `brand_id` | TEXT | |
| `strategy_type` | TEXT | One of 8 strategy types |
| `customer_segment` | TEXT | e.g. `cart_abandoned_price_concern_25_35_repeat` |
| `outcome` | TEXT | `purchase`, `opted_out`, `engaged`, `expired` |
| `attribution_step` | INT | Which message step converted them |
| `sequence_id` | INT | |
| `created_at` | TIMESTAMP | |

### Table: `successful_conversations`
Few-shot examples injected into future prompts.

| Column | Type | Notes |
|---|---|---|
| `id` | SERIAL PK | |
| `brand_id` | TEXT | |
| `strategy_type` | TEXT | |
| `customer_segment` | TEXT | |
| `conversation` | TEXT | Full conversation thread as text |
| `outcome` | TEXT | |
| `created_at` | TIMESTAMP | |

### Table: `handoffs`
Audit trail for every human escalation.

| Column | Type | Notes |
|---|---|---|
| `id` | SERIAL PK | |
| `sequence_id` | INT FK | |
| `trigger_phrase` | TEXT | The customer message that triggered handoff |
| `conversation_brief` | TEXT | AI-generated summary for the support agent |
| `created_at` | TIMESTAMP | |

### Table: `hot_lead_signals`
Detected buying intent signals.

| Column | Type | Notes |
|---|---|---|
| `id` | SERIAL PK | |
| `sequence_id` | INT FK | |
| `signal_text` | TEXT | The customer message containing the signal |
| `source` | TEXT | `whatsapp`, `voice` |
| `detected_at` | TIMESTAMP | |

---

## 6. Core Workflows

### 6.1 Cart Abandonment Recovery

**Trigger:** `POST /webhooks/shopify/cart-abandoned` (or WooCommerce equivalent)

```
Shopify sends webhook
  → HMAC signature verified (if SHOPIFY_WEBHOOK_SECRET set)
  → parse_shopify_cart_abandoned() → IntentSignal
  → _intake(intent):
      ① Check consent gate (if brand requires consent)
      ② Generate idempotency key → deduplicate if already running
      ③ Pick A/B variant
      ④ Upsert customer_profile (increment sessions)
      ⑤ Build ghost profile from intent signals
      ⑥ Strategist → pick strategy type
      ⑦ MessageGenerator → generate Step 0 message
      ⑧ Send via WhatsApp (template if configured, else free-form)
      ⑨ If send fails → add to retry_queue
      ⑩ create_sequence() in DB
      ⑪ save_strategy_to_sequence()
      ⑫ log_message()
      ⑬ add_conversation_msg() (so AI sees what was sent)
      ⑭ schedule_sequence() → queues Steps 1–4 + expire check in APScheduler
      ⑮ push_crm_event("sequence_started")
  → Return {sequence_id, send_result}
```

**Idempotency key** is a SHA-256 hash of `brand_id + phone + event_type + cart_items_hash`. The same cart abandonment can fire the webhook multiple times — the second call returns the existing sequence without creating a duplicate.

---

### 6.2 Quiz / Lead Form Intake

**Trigger:** `POST /webhooks/quiz-completed`

Same as cart abandonment but:
- Parses quiz answers from payload (stored in `IntentSignal.quiz_answers`)
- Automatically records consent (`source = "quiz_submit"`) — because submitting a quiz implies consent
- Quiz answers are used by Strategist and MessageGenerator to personalise the message

---

### 6.3 Conversation Engine (Inbound Messages)

**Trigger:** `POST /webhooks/whatsapp/message-received`

Supports both AiSensy and Wati payload formats.

```
Customer sends message
  → Extract phone + text
  → is_opt_out(text)?
      YES → blacklist + suppress + send confirmation → done
  → needs_handoff(text)?
      YES → set status=handed_off
           → generate_conversation_brief()
           → log_handoff()
           → _notify_handoff() email to brand
           → push_crm_event("sequence_handed_off")
           → send "connecting you with team" reply → done
  → get_sequence_by_phone(phone) — must have an active sequence
  → set status=in_conversation
  → add_conversation_msg(customer, text)
  → set_preferred_send_hour() (so future follow-ups land at this hour)
  → detect_language() — auto-detects script/register
  → update_profile_from_reply() — update sentiment, language style, objections
  → Sentiment check: 3 consecutive negatives → auto-handoff
  → Strategy refresh: at 3rd customer reply, re-evaluate strategy
  → record_sequence_outcome("engaged")
  → generate_reply() — full AI reply with strategy + history + profile context
  → validate() guardrail check → retry once if fails
  → Sleep 3–8s (simulate typing, production only)
  → send_whatsapp(reply)
  → add_conversation_msg(assistant, reply)
  → push_crm_event("conversation_reply")
  → is_hot_lead(text)? → log_hot_lead_signal() + _notify_hot_lead() email
  → Check turn count: if >= max_turns → set status back to active (resume scheduled steps)
```

**Opt-out keywords** (multi-language): stop, unsubscribe, remove me, don't contact, band karo, बंद करो, rokna, roko, நிறுத்து, ఆపు, ನಿಲ್ಲಿಸು, നിർത്തുക (and more)

**Handoff keywords**: refund, complaint, speak to human, human support, real person, escalate, manager, complaint, legal action, consumer forum, frustrated, unacceptable

**Hot lead signals**: how to pay, buy now, place order, ready to buy, how do I purchase, payment link, let's do it, I'll take it, interested in buying

---

### 6.4 Follow-up Sequence (Scheduler)

APScheduler runs in a background thread and fires 4 jobs per sequence plus an expire check.

**Step delays (production):**
- Step 1: 4 hours after Step 0
- Step 2: 3 days after Step 0
- Step 3: 7 days after Step 0
- Step 4: 8 days after Step 0 (voice call)
- Expire check: 24h after Step 4

**Step delays (demo mode, `DEMO_FAST_SEQUENCE=true`):**
- Step 1: 10 seconds
- Step 2: 20 seconds
- Step 3: 30 seconds
- Step 4: 40 seconds
- Expire check: 60 seconds

**5-Gate check before every send:**

```
Gate 1: is_suppressed(sequence_id)?     → skip (customer purchased)
Gate 2: is_blacklisted(phone)?          → skip (customer opted out)
Gate 3: status in (in_conversation,
                   handed_off)?         → skip (human is talking to them)
Gate 4: not is_within_window(brand)?    → reschedule to next window open
                                          (also adjusts to preferred_send_hour)
Gate 5: messages_today >= max_per_day?  → skip (daily cap reached)
```

**WhatsApp session logic:** WhatsApp only allows free-form messages within 24h of the last customer reply. Outside this window, pre-approved templates must be used. The scheduler checks `get_last_customer_reply_time()` and switches to template if outside session, or skips if no template is configured for that step.

**Attribution tracking:** Checkout URL includes UTM params and a `ref=d2c_{sequence_id}_{step}` token so you can track which step converted.

---

### 6.5 Voice Call (Step 4)

**Trigger:** APScheduler fires `_send_followup_job(step=4)`

```
Check voice_enabled flag
  → TRAI DND check (skip if on registry)
  → generate_voice_script() — LLM-generated phone script
  → send_voice(phone, script, sequence_id) — Retell API call
  → log_message(step=4, channel="voice")
```

**Retell AI callback events** at `POST /webhooks/retell/call-status`:

- `call_started` → log only
- `call_ended` → act on `disconnection_reason`:
  - Answered → mark succeeded
  - No answer → retry with WhatsApp fallback message
  - Voicemail → send WhatsApp "tried to call" message
  - Busy → retry later
- `call_analyzed` → extract transcript + summary, store in `voice_calls` table, check for buying signals

---

### 6.6 Purchase Detection & Suppression

**Trigger:** `POST /webhooks/shopify/order-created`

```
Extract phone from customer/billing address
→ get_sequence_by_phone() → record_sequence_outcome("purchase")
→ get_active_sequence_ids_by_phone() → suppress + cancel each
→ push_crm_event("sequence_recovered")
→ update_profile_from_purchase(cart_value, cart_items)
→ _note_converting_sequence() — finds which sequence converted, calls note_what_worked()
→ _trigger_replenishment() — schedules D+45 reorder nudge
```

This suppression is immediate — the customer bought, all scheduled jobs are cancelled, no more messages.

---

### 6.7 Replenishment (D+45)

After every confirmed purchase, a job is scheduled to fire 45 days later (configurable via `REPLENISHMENT_DELAY_DAYS`).

The replenishment message:
- Uses warm, returning-customer tone (not a recovery pitch)
- Generated by `replenishment.py` using the customer's purchase history
- Sent via WhatsApp

The `replenishment_scheduled` flag on the sequence prevents double-scheduling.

---

### 6.8 Retry Queue

Every failed send (WhatsApp API error) is added to `retry_queue`.

**Retry processor** runs every 5 minutes via APScheduler:

```
get_pending_retries() — items where next_retry_at <= now
→ For each item:
    → send_whatsapp()
    → Success → mark_retry_success(item)
    → Failure → advance_retry(item, attempts)
                 attempts >= 4 → item becomes "dead"
→ Dead items → Sentry alert + ops email
```

**Backoff schedule:**
- Attempt 1 → next retry in 5 minutes
- Attempt 2 → next retry in 30 minutes
- Attempt 3 → next retry in 2 hours
- Attempt 4 → status = `dead` (permanent failure, alerting triggered)

---

### 6.9 Consent Management

India's DPDPA requires explicit consent for marketing messages.

- **Record consent:** `POST /webhooks/consent` (external form/quiz) or admin UI
- **Source tracking:** `quiz_submit`, `manual_admin`, `whatsapp_optin`, etc.
- **Gate:** if `CONSENT_REQUIRED=true`, `_intake()` checks `has_consent()` before sending
- **Revoke:** admin UI or `POST /admin/api/consent/revoke`
- Quiz submissions automatically record consent (line: `record_consent(phone, brand_id, "quiz_submit")`)

---

### 6.10 Opt-out / Blacklist

- Customer sends stop keyword → `add_to_blacklist()` + `suppress_by_phone()` + `cancel_sequence()`
- Confirmation message sent: "You've been unsubscribed..."
- `revoke_consent()` also called
- Blacklisted phones are checked at Gate 2 of every scheduled send — they can never be contacted again unless manually removed

---

## 7. AI Brain — How It Thinks

### 7.1 LLM Abstraction Layer (`llm.py`)

Two tiers, each with a provider fallback chain:

| Tier | Purpose | Claude | OpenAI | Groq |
|---|---|---|---|---|
| `fast` | Message generation, replies | `claude-haiku-3` | `gpt-4o-mini` | `llama-3.3-70b-versatile` |
| `smart` | Strategy, analysis | `claude-sonnet-4-5` | `gpt-4o` | `llama-3.3-70b-versatile` |

**Provider priority:** Anthropic → OpenAI → Groq (first key present in `.env` wins)

Functions:
- `chat(tier, system, user)` — simple prompt/response
- `chat_messages(tier, system, messages)` — with conversation history

---

### 7.2 Strategy Builder (`strategist.py`)

Runs before any message is generated. Determines the overall approach.

**8 strategy types:**

| Strategy | When Used | Goal |
|---|---|---|
| `discovery` | New customer, first contact | Understand their situation before pitching |
| `routine_completion` | Health/beauty product, clear use case | Show how product fits their daily routine |
| `resell` | Repeat customer who abandoned again | Leverage prior purchase relationship |
| `trust_build` | Skeptical customer (high objection signals) | Social proof, testimonials, guarantees |
| `re_engage` | Customer went cold after initial engagement | Soft re-entry, no pressure |
| `upgrade` | Current customer browsing higher tier | Show incremental value of upgrade |
| `cross_sell` | Has bought one product, browsed another | Complementary product recommendation |
| `bundle_push` | Multiple items in cart | Bundle discount angle |

**How it decides:**
1. Look at intent signal (cart items, quiz answers, event type)
2. Check customer profile (purchase history, objections, what worked)
3. Build customer segment string: `{event_type}_{primary_concern}_{age_band}_{repeat_customer}`
4. Query `strategy_outcomes` — if segment has ≥ 5 data points, use the highest-performing strategy
5. If insufficient data → LLM (smart tier) picks strategy from context
6. Returns: `{strategy_type, rationale, tone, focus_points, avoid_list}`

---

### 7.3 Message Generator (`message_generator.py`)

Generates the first-touch WhatsApp message (Step 0).

**Copywriting framework injected into prompt:**
```
1. Hook — personalised opener (use name + product if available)
2. Relevance — show you understand what they were looking at
3. Value — one meaningful insight or benefit (not a list)
4. Soft CTA — curious question or gentle nudge, not "BUY NOW"
```

**Context injected:**
- Brand voice + advisor name
- Strategy (from Strategist)
- Cart items / quiz answers
- Customer profile (if repeat customer)
- A/B variant instruction (if variant_a: more social proof, etc.)

After generation: runs through `validate()` guardrails. If it fails, regenerates once with `avoid` instruction.

---

### 7.4 Follow-up Generator (`followup_generator.py`)

Generates Steps 1–3 (WhatsApp) and the voice script (Step 4).

**Per-step psychology:**

| Step | Timing | Psychological Angle |
|---|---|---|
| 1 | 4h | Educational insight — be useful, not salesy. Build trust. |
| 2 | 3d | Social proof + story — someone like them succeeded. |
| 3 | 7d | Honest final check-in — no pressure, genuine curiosity. |
| 4 | 8d | Voice call — personal outreach, human warmth. |

**Additional context provided:**
- Strategy from Strategist
- Customer profile (what worked, what didn't, objections)
- Recent conversation history (last 6 messages)
- Checkout URL with UTM params

---

### 7.5 Conversation Agent (`conversation_agent.py`)

Handles all inbound replies. The full system prompt injected into every reply generation:

**Conversation stage detection:**
- `Curious` → information-seeking, exploring options
- `Considering` → comparing, has some interest
- `Objecting` → raising specific blockers
- `Ready` → asking about payment, ready to buy

**Per-stage playbooks:**
- Curious: educate, build rapport, ask discovery questions
- Considering: reinforce value, address their specific concern
- Objecting: validate the objection, then reframe (never dismiss)
- Ready: remove friction, give clear next step

**Built-in objection scripts:**
- Price: reframe as cost-per-use, compare to alternatives
- Efficacy: ingredients + timeline + specific results
- Ingredients: full transparency, clinical backing if available
- Delivery: exact timelines, tracking, return policy
- Competitor: acknowledge them, differentiate honestly
- Time/Effort: minimum effective dose framing

**Signal detectors:**
- `is_opt_out(text)` — 30+ keywords across 9 languages
- `needs_handoff(text)` — 20+ escalation triggers
- `is_hot_lead(text)` — 15+ buying intent phrases
- `detect_language(text)` — script detection (Devanagari, Bengali, Tamil, Telugu, Kannada, Malayalam) + romanised Hindi patterns

---

### 7.6 Customer Profile & Memory (`customer_profile.py`)

**Ghost profile** — built from `IntentSignal` before any conversation:
- Infers concerns from quiz answers (e.g., "is_price_sensitive", "needs_efficacy_proof")
- Infers intent urgency from event type
- Infers customer stage (new vs repeat)

**Profile updates:**
- `update_profile_from_reply()` — after every customer message:
  - Detect and record sentiment (`positive`, `negative`, `neutral`)
  - Detect and record language style
  - Detect and record objections mentioned
  - Update `last_seen_at`
- `update_profile_from_purchase()` — after confirmed order:
  - Increment `purchase_count`
  - Add to `total_spent`
  - Append to `product_history`
- `note_what_worked()` — after purchase:
  - Looks up the strategy used by the converting sequence
  - Adds to profile's `what_worked` field

**Language styles detected:**
- `hindi_romanised` — Hindi words in Latin script (acha, kya, yaar, etc.)
- `hinglish` — mixed Hindi + English
- `formal_english` — full sentences, standard vocabulary
- `casual_english` — contractions, slang
- `native_script` — Devanagari, Tamil, Telugu, Bengali, etc.
- `indian_english` — Indian English patterns (kindly, do the needful, etc.)

---

### 7.7 Learning Loop (`learning.py`)

After every meaningful outcome, the system records what happened and improves future responses.

**Outcomes recorded:**
- `purchase` — sequence led to a confirmed order
- `opted_out` — customer asked to be removed
- `engaged` — customer replied (shows interest)
- `expired` — no reply after all 4 steps

**What happens on each:**

```
record_sequence_outcome(seq_id, outcome):
  → Derive customer_segment from sequence intent + profile
  → Insert into strategy_outcomes
  → If purchase:
      → Find the strategy used → save as what_worked in profile
      → Save conversation as few-shot example in successful_conversations
  → If opted_out:
      → Save strategy as what_didnt_work in profile
```

**Segment derivation:**
`{event_type}_{primary_concern}_{age_band}_{new_or_repeat}`

Examples:
- `cart_abandoned_price_concern_25_35_new`
- `quiz_completed_efficacy_concern_35_45_repeat`

**Feedback injection:**
When a strategy is chosen for a new sequence, the system queries `successful_conversations` for examples from the same segment and injects them as few-shot examples into the LLM prompt.

---

## 8. All API Endpoints

### Webhook Intake

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/webhooks/shopify/cart-abandoned` | `X-D2C-Api-Key` + HMAC | Shopify cart abandonment |
| POST | `/webhooks/shopify/order-created` | `X-D2C-Api-Key` + HMAC | Shopify order (suppresses sequence) |
| POST | `/webhooks/quiz-completed` | `X-D2C-Api-Key` | Quiz / lead form submission |
| POST | `/webhooks/woocommerce/cart-abandoned` | `X-D2C-Api-Key` | WooCommerce cart abandonment |
| POST | `/webhooks/woocommerce/order-created` | `X-D2C-Api-Key` | WooCommerce order |
| POST | `/webhooks/whatsapp/opted-out` | None (rate limited) | Opt-out from AiSensy/Wati |
| POST | `/webhooks/whatsapp/message-received` | None (rate limited) | Inbound customer reply |
| POST | `/webhooks/retell/call-status` | None | Retell AI call events |
| POST | `/webhooks/consent` | `X-D2C-Api-Key` | Marketing consent recording |

### Analytics / Public

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/dashboard` | None | HTML analytics dashboard |
| GET | `/api/analytics` | None | JSON metrics |
| GET | `/api/analytics/export.csv` | None | CSV export of all sequences |
| GET | `/api/retry-queue` | None | Retry queue summary |
| GET | `/health` | None | Deep health check (LLM, DB, integrations) |

### Internal Admin (X-Admin-Key header)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/admin/sequences` | `X-Admin-Key` | List sequences with status filter |
| POST | `/admin/sequences/{id}/cancel` | `X-Admin-Key` | Cancel a sequence |
| POST | `/admin/phones/{phone}/suppress` | `X-Admin-Key` | Suppress all sequences for a phone |
| POST | `/api/sync/shopify` | `X-D2C-Api-Key` | Import historical Shopify orders |

### Admin UI (Jinja2/HTMX) — Session Cookie Auth

| Method | Path | Purpose |
|---|---|---|
| GET | `/admin/ui/login` | Login page |
| POST | `/admin/ui/login` | Submit credentials |
| GET | `/admin/ui/logout` | Clear session |
| GET | `/admin/ui/dashboard` | Dashboard |
| GET | `/admin/ui/sequences` | Sequences list |
| POST | `/admin/ui/sequences/{id}/cancel` | HTMX cancel |
| GET | `/admin/ui/customers` | Customer lookup |
| POST | `/admin/ui/phones/suppress` | HTMX suppress |
| POST | `/admin/ui/consent/record` | HTMX record consent |
| POST | `/admin/ui/consent/revoke` | HTMX revoke consent |
| GET | `/admin/ui/queue` | Retry queue viewer |
| GET | `/admin/ui/crm` | CRM customer list |
| GET | `/admin/ui/crm/profile` | CRM profile detail |

### Admin JSON API — Session Cookie Auth (used by React UI)

| Method | Path | Purpose |
|---|---|---|
| POST | `/admin/api/login` | Login (sets cookie) |
| POST | `/admin/api/logout` | Logout |
| GET | `/admin/api/me` | Current user info |
| GET | `/admin/api/dashboard` | Metrics JSON |
| GET | `/admin/api/sequences` | Sequences (params: `phone`, `status`) |
| POST | `/admin/api/sequences/{id}/cancel` | Cancel sequence |
| GET | `/admin/api/conversations` | Conversation list (param: `status`) |
| GET | `/admin/api/conversations/{id}/thread` | Full message thread |
| POST | `/admin/api/conversations/{id}/reply` | Admin manual reply |
| GET | `/admin/api/crm` | CRM customer list (param: `search`) |
| GET | `/admin/api/crm/profile` | CRM profile (param: `phone`) |
| GET | `/admin/api/customers/lookup` | Phone lookup (param: `phone`) |
| POST | `/admin/api/phones/suppress` | Suppress phone |
| POST | `/admin/api/consent/record` | Record consent |
| POST | `/admin/api/consent/revoke` | Revoke consent |
| GET | `/admin/api/queue` | Retry queue |

---

## 9. Integrations

### 9.1 WhatsApp

**Provider priority:** Wati → Meta Cloud API → AiSensy → stub (log to file)

The system auto-detects which provider to use based on which keys are configured.

**AiSensy** (`AISENSY_API_KEY`):
- Used for campaign-based template sends
- `send_whatsapp_template()` → AiSensy campaign API
- `send_whatsapp()` → AiSensy session message API

**Wati** (`WATI_API_ENDPOINT` + `WATI_ACCESS_TOKEN`):
- Takes priority over AiSensy
- Session messages for replies within 24h window
- Templates for outbound outside session

**Meta Cloud API** (`WHATSAPP_PHONE_NUMBER_ID` + `WHATSAPP_ACCESS_TOKEN`):
- Direct Meta Graph API
- Full control, no third-party dependency

**Stub mode** (`SEND_LIVE=false`):
- Messages logged to `/logs/whatsapp_sent.jsonl`
- Returns `{"status": "stubbed"}` — no real API calls

All sends are logged to `/logs/whatsapp_sent.jsonl` as JSONL audit trail.

---

### 9.2 Retell AI (Voice)

Used for Step 4 — outbound voice call.

**Outbound call flow:**
1. `send_voice(phone, script, sequence_id)` — POST to Retell API with LLM-generated script
2. Retell calls the customer
3. Three webhook callbacks arrive at `/webhooks/retell/call-status`:
   - `call_started` — logged
   - `call_ended` — act on `disconnection_reason`
   - `call_analyzed` — extract transcript and summary

**Disconnection reasons handled:**
- `user_hangup` / `agent_hangup` → answered, check for signals
- `no_answer` → retry later (or send WhatsApp fallback)
- `voicemail` → send WhatsApp "I tried to call" message
- `busy` → retry

**TRAI DND check** — before initiating a call, the system checks if the number is on India's Do Not Disturb registry. If on DND, the voice call is skipped silently.

---

### 9.3 Shopify

**Webhooks registered in Shopify:**
- `carts/abandoned` → `POST /webhooks/shopify/cart-abandoned`
- `orders/created` → `POST /webhooks/shopify/order-created`

**HMAC verification:** If `SHOPIFY_WEBHOOK_SECRET` is set, every request is verified against the `X-Shopify-Hmac-Sha256` header.

**Historical sync:** `POST /api/sync/shopify` imports all past orders to pre-populate `customer_profiles` table at brand onboarding time.

---

### 9.4 WooCommerce

**Webhooks registered in WooCommerce:**
- Abandoned cart plugin → `POST /webhooks/woocommerce/cart-abandoned`
- Order created → `POST /webhooks/woocommerce/order-created`

Payload parsing handles WooCommerce's different field names (`total` vs `total_price`, `line_items[].name` vs `line_items[].title`).

---

### 9.5 CRM

**Configured via `brand.json`:**
```json
{
  "crm": {
    "provider": "hubspot"
  }
}
```

**Events fired (fire-and-forget, never block main flow):**

| Event | Fired When |
|---|---|
| `sequence_started` | New recovery sequence created |
| `sequence_handed_off` | Customer requested human support |
| `sequence_recovered` | Customer placed an order |
| `conversation_reply` | Customer sent a message |
| `contact_opted_out` | Customer opted out |

**Adapters:**
- `hubspot.py` — creates/updates contact, logs timeline events
- `zoho.py` — creates lead, updates stage
- `generic_webhook.py` — POST to any webhook URL with event payload

---

### 9.6 SendGrid (Email)

Used for two things only:

1. **Human handoff notification** — when `needs_handoff(text)` fires, sends email to `HUMAN_HANDOFF_EMAIL` with:
   - Customer name + phone
   - The trigger message
   - AI-generated conversation brief

2. **Hot lead alert** — when `is_hot_lead(text)` fires, sends email to `HUMAN_HANDOFF_EMAIL` with:
   - Customer name + phone
   - The exact buying signal message
   - "They're ready to buy"

3. **Dead retry alert** — when retry items exhaust 4 attempts, sends to `OPS_ALERT_EMAIL`

---

### 9.7 Sentry

Initialised in the FastAPI lifespan if `SENTRY_DSN` is set.

- `traces_sample_rate = 0.1` (10% of requests traced)
- Environment: `production` when `SEND_LIVE=true`, else `development`
- Dead retry events captured as Sentry error messages

---

## 10. Safety & Compliance

### Message Guardrails (`guardrails.py`)

Every generated message passes through `validate()` before sending. If it fails, the system regenerates once with an `avoid` instruction.

**Universal forbidden phrases:**
- `guaranteed`, `100% effective`, `FDA approved`, `no side effects`
- `instant results`, `miracle`, `cure`, `clinically proven`
- `scientifically proven`, `doctor recommended`, `zero risk`
- `limited time offer`, `act now`, `don't miss out`

**Brand-specific forbidden words:** added to `brand.json → forbidden_words[]`

**Opt-out footer** — automatically appended to all follow-up messages (Steps 1–4):
```
Reply STOP to opt out.
```

### Consent (`consents` table)

- If `CONSENT_REQUIRED=true`, no message is sent until consent is recorded
- Consent is revoked automatically on opt-out
- Admin UI can record or revoke consent manually

### TRAI DND Registry (`dnd_check.py`)

- Checked before every voice call
- If customer is on India's Do Not Disturb list → voice call skipped
- Fail-open: if the DND API is unreachable, the call proceeds (to avoid blocking legitimate outreach)

### Phone Normalization (`phone.py`)

- All phones normalized to E.164 format before storage and use
- `9876543210` → `+919876543210`
- Strips leading zeros, country code duplicates
- Rejects landlines (numbers starting with 0–5 after country code)

### Send Window (`send_window.py`)

- All messages (except conversation replies to opt-out confirmations) respect the send window
- Default: 09:00–21:00 IST
- Jobs fired outside window are rescheduled to `next_window_open()`
- Preferred send hour: if customer replies at 8 PM, future follow-ups are shifted to that hour

### Daily Cap

- `MAX_MESSAGES_PER_DAY=2` by default
- `get_messages_today(sequence_id)` counts sent messages with `sent_at >= today_start`
- Gate 5 in scheduler blocks sends when cap is reached

---

## 11. A/B Testing System

Configured in `brand.json`:

```json
{
  "ab_test": {
    "enabled": true,
    "variants": ["control", "variant_a"],
    "weights": [50, 50]
  }
}
```

**How variants are assigned:**
1. At intake, `_pick_variant(brand)` is called
2. If enough data exists (each variant has ≥ 10 sequences), uses **dynamic weights** based on real conversion rates — automatically shifts traffic toward the winning variant
3. If insufficient data, uses configured static weights
4. Variant is stored on the sequence and used by message/follow-up generators

**What the variant controls:**
- Different copywriting angle in messages (e.g., `variant_a` = more social proof, `variant_b` = urgency-based)
- The generator is told which variant it's writing for and applies the appropriate style

**Conversion tracking:**
- `attribution_step` records which step led to the purchase
- Variant conversion rate calculated from `strategy_outcomes` per variant

---

## 12. Admin UI (React)

**URL:** `http://localhost:5173`  
**Stack:** React 19 + Vite 8 + TypeScript + Tailwind v4 + TanStack Query v5 + React Router v7

The React admin is the primary admin interface. It communicates with the backend via the JSON API at `/admin/api` (proxied by Vite in development, same origin in production).

### Authentication

Cookie-based: login sets a `d2c_admin_session` cookie. The Axios client sends this with every request (`withCredentials: true`). A 401 response triggers an automatic redirect to `/login`.

### Pages

**Dashboard** (`/dashboard`)
- 8 stat cards: Total Sequences, Active, Recovered, Opted Out, Messages Sent, In Conversation, Retry Dead, Retry Pending
- Bar chart: sequence status breakdown (Recharts)
- Dead retry items list
- Auto-refreshes every 30 seconds

**Sequences** (`/sequences`)
- Full table with pagination
- Filter by phone (text input) and status (pill buttons)
- Cancel button: hidden by default, fades in on hover
- Skeleton loading state

**Conversations** (`/conversations`)
- Two-panel layout: conversation list (left) + thread (right)
- Smart polling: only auto-refreshes when user is scrolled to bottom
- Gradient chat bubbles: indigo (AI), teal (admin reply), purple (voice)
- Handed-off conversations show a reply box (admin can respond directly)
- Polling pauses when user scrolls up to read history

**CRM** (`/crm`)
- Left panel: customer list with avatar circles (initials, deterministic gradient per phone)
- Right panel: full profile with gradient hero header, KPI row, and 8+ detail cards:
  - Product History, Objections Seen, What Worked, What Didn't Work
  - Last Session Brief, Sentiment Log, Sequences, Voice Calls
  - Hot Lead Signals, Human Handoffs

**Customers** (`/customers`)
- Phone lookup: shows consent status, blacklist status, active sequence, profile stats
- Suppress phone: cancels all active sequences + blacklists
- Record consent: with source field
- Revoke consent

**Queue** (`/queue`)
- 3 gradient stat cards: Pending, Dead, Succeeded
- Dead items table with phone, channel, step, attempt count, timestamp
- Auto-refreshes every 15 seconds

### Component Library

| Component | Description |
|---|---|
| `Sidebar` | Dark gradient nav (#0f0f23 → #1a1a3e), active state with purple highlight |
| `PageHeader` | Backdrop-blur bar with live UTC clock + pulsing green "Live" indicator |
| `StatCard` | Gradient card with LucideIcon, decorative circles, optional change text |
| `Badge` | Status pill (active=green, in_conversation=blue, handed_off=amber, opted_out=rose) |

### Tech Stack Details

```typescript
// Vite config: proxy /admin/api to FastAPI in dev
server: {
  proxy: {
    '/admin/api': { target: 'http://localhost:8000', changeOrigin: true }
  }
}

// Tailwind v4 (no config file needed)
// @import "tailwindcss" in index.css

// TanStack Query v5
// React Query for data fetching with refetchInterval
```

---

## 13. Admin UI (Jinja2/HTMX Legacy)

**URL:** `http://localhost:8000/admin/ui`  
**Stack:** Jinja2 templates + HTMX for partial updates

This is the original admin UI, still functional. Sessions are shared with the React UI (same cookie).

Pages: login, dashboard, sequences, customers (lookup/suppress/consent), retry queue, CRM, conversations.

---

## 14. Running the System

### Prerequisites

- Python 3.11+
- Node.js 20+
- PostgreSQL (or SQLite for dev)

### Backend

```bash
# Install dependencies
pip install -r requirements.txt

# Set up environment
cp .env.example .env
# Edit .env with your keys

# Start FastAPI server
uvicorn app.main:app --reload --port 8000
```

The server auto-initialises the database on startup (`init_db()`).

### Frontend (React Admin)

```bash
cd admin-ui
npm install
npm run dev   # Starts at http://localhost:5173
```

### Demo Mode

To test the full flow rapidly without waiting hours/days:

```bash
# In .env:
DEMO_FAST_SEQUENCE=true
SEND_LIVE=false
```

Steps fire at 10s / 20s / 30s / 40s. Messages are logged to `/logs/whatsapp_sent.jsonl` instead of sent for real.

### Production Checklist

- [ ] `SEND_LIVE=true`
- [ ] `DEMO_FAST_SEQUENCE=false`
- [ ] `DATABASE_URL` set to PostgreSQL connection string
- [ ] At least one LLM key configured (Anthropic preferred)
- [ ] At least one WhatsApp provider configured
- [ ] `SHOPIFY_WEBHOOK_SECRET` set for HMAC verification
- [ ] `WEBHOOK_API_KEY` set and configured in Shopify/WooCommerce
- [ ] `ADMIN_API_KEY` set
- [ ] `SENTRY_DSN` set for error monitoring
- [ ] `HUMAN_HANDOFF_EMAIL` and `SENDGRID_API_KEY` set for alerts
- [ ] Reverse proxy (nginx/Caddy) in front of FastAPI
- [ ] Process manager (systemd/supervisor) for uvicorn

### Running Tests

```bash
pytest tests/ -v
```

20+ test files covering: smoke tests, E2E flows, conversation agent, guardrails, scheduler, voice, webhooks, customer profiles, intent parsing, purchase detection, send windows.

---

## 15. Configuration Reference

### Sequence Status Values

| Status | Meaning |
|---|---|
| `active` | Sequence created, follow-up steps scheduled, waiting for customer reply |
| `in_conversation` | Customer has replied, AI is handling the conversation |
| `handed_off` | Customer asked for human support, follow-ups cancelled |
| `suppressed` | Customer purchased (or manually suppressed), all steps cancelled |
| `opted_out` | Customer sent stop keyword, blacklisted |
| `expired` | No reply after all 4 steps and 24h grace period |

### Channel Values

| Channel | Meaning |
|---|---|
| `whatsapp` | Outbound WhatsApp (steps 0–3) |
| `whatsapp_reply` | Reply to inbound message |
| `voice` | Retell AI call (step 4) |
| `email` | SendGrid email (fallback or handoff notification) |
| `retry` | Resent via retry processor |

### Strategy Types

`discovery`, `routine_completion`, `resell`, `trust_build`, `re_engage`, `upgrade`, `cross_sell`, `bundle_push`

### Customer Segment Format

`{event_type}_{primary_concern}_{age_band}_{new_or_repeat}`

Example: `cart_abandoned_price_concern_25_35_repeat`

---

## 16. Key Design Decisions & Trade-offs

**1. Single-tenant per deployment, multi-brand via `brand_id`**
All data is partitioned by `brand_id`. One server can serve multiple brands, each with their own `.env` overrides or `brand.json` files. This simplifies ops while allowing brand isolation at the DB level.

**2. APScheduler over Celery/Redis**
APScheduler with a SQLAlchemy job store on PostgreSQL is simpler to operate (no Redis dependency). The trade-off: less visibility into the job queue. Accepted because sequence volumes are modest and retry monitoring is built at the application level.

**3. Dual SQLite/PostgreSQL support**
SQLite for local development (zero setup), PostgreSQL for production (concurrent writes, proper job store). The ORM layer in `db.py` handles both transparently — same Python code, different connection string.

**4. LLM provider fallback chain**
Claude → GPT → Groq in priority order. This means the system works even if only a Groq key is available (free tier). Production deployments should use Claude or GPT for quality.

**5. Fire-and-forget CRM sync**
CRM events never block the main flow. If HubSpot is down, the customer still gets their message. The trade-off: CRM may miss events during outages.

**6. Consent fail-open**
`CONSENT_REQUIRED=false` by default. This allows brands to get started quickly without building a consent collection flow. DPDPA-compliant brands should set this to `true` and build the consent gate.

**7. WhatsApp session gate**
Meta's policy requires templates for outbound messages outside the 24h session window. The scheduler respects this: inside session = free-form, outside session = template or skip. This means Step 2 and Step 3 often need pre-approved templates configured.

**8. Guardrail regeneration (not hard-fail)**
If a message fails guardrails, the system regenerates once with an `avoid` instruction rather than failing the sequence entirely. The second attempt almost always passes. This keeps the sequence moving without manual intervention.

**9. Conversation turn cap**
After `MAX_CONVERSATION_TURNS` exchanges (default 10), the sequence status resets to `active` so the remaining scheduled steps resume. This prevents the AI from talking indefinitely while also not leaving customers who engaged but didn't convert without follow-up.

**10. React + FastAPI split admin**
The original Jinja2/HTMX admin was fast to build but lacked real-time feel and component reuse. The React admin gives full control over UI quality and is the primary interface. Both share the same session cookie so they coexist during transition.

---

*This document covers the complete system as of 2026-04-27. For questions or changes, refer to the source files in `d:\D2c\app\` and `d:\D2c\admin-ui\src\`.*
