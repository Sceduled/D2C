# D2C Recovery Agent

An AI-powered abandoned cart recovery system for D2C brands. When a customer abandons their cart, it fires a multi-step WhatsApp sequence, converses in real-time using sales psychology and brand knowledge, escalates hot leads instantly, and follows up with an outbound AI voice call if the customer never replies.

## What it does

1. **Cart abandoned** → Shopify/WooCommerce webhook received → AI drafts a personalised WhatsApp message
2. **Customer replies** → AI converses back, detecting language (English / Hindi / Tamil / 8 Indian languages), handling objections, routing hot leads to brand alert
3. **No reply after 3 WhatsApp messages** → Bolna AI places an outbound voice call
4. **Customer buys** → Sequence cancelled, replenishment loop scheduled
5. **Dashboard** → Real-time analytics at `/admin/dashboard`

## Requirements

- Python 3.11+
- Node.js 18+ (only for the admin UI — optional)
- A Groq API key (free — [console.groq.com](https://console.groq.com))

For production you also need WhatsApp access (AiSensy or Wati) and optionally Bolna AI for voice.

## Local setup

```bash
# 1. Clone
git clone https://github.com/adithyab252005-tech/D2C_workflow.git
cd D2C_workflow

# 2. Create virtual environment
python -m venv .venv

# Windows
.venv\Scripts\activate

# macOS / Linux
source .venv/bin/activate

# 3. Install Python dependencies
pip install -r requirements.txt

# 4. Configure environment
cp .env.example .env
# Open .env and set at minimum: GROQ_API_KEY
```

## Running the server

```bash
uvicorn app.main:app --reload --port 8000
```

Server starts at `http://localhost:8000`. Interactive API docs at `http://localhost:8000/docs`.

## Running tests

All 800+ tests run entirely offline — no real API keys needed.

```bash
pytest
```

## Project structure

```
app/
  main.py                  FastAPI server — all endpoints
  config.py                Env vars via pydantic-settings
  brand_loader.py          Loads brand config from configs/brands/ or .env
  conversation_agent.py    Signal detection + AI reply generation
  message_generator.py     Initial outreach message (step 0)
  followup_generator.py    Steps 1-3 follow-up + voice script
  strategist.py            Decides tone, language, offer per customer
  learning.py              Records outcomes → improves future strategy
  scheduler.py             APScheduler — fires follow-up steps on time
  db.py                    SQLite / PostgreSQL via SQLAlchemy
  voice_handler.py         Bolna AI webhook handler
  voice_sender.py          Bolna API client
  whatsapp_sender.py       AiSensy / Wati / Meta Cloud API adapter
  replenishment.py         Post-purchase reorder reminders
  guardrails.py            Forbidden word filter + safety checks
  customer_profile.py      Per-customer memory (objections, products)
  llm.py                   Groq / OpenAI / Anthropic client (auto-selects)
  intent_parser.py         Shopify / WooCommerce / quiz → IntentSignal
  auth.py                  API key auth for webhooks and admin
  dashboard.py             Analytics queries
  admin_api.py             Admin REST endpoints
  channels/                WhatsApp / Email / Voice channel adapters
  crm/                     HubSpot / Zoho / webhook CRM sync

configs/
  brands/
    demo_haircare.json     Example brand config (TressaLab hair care)

tests/                     Full test suite — 800+ tests, all offline
admin-ui/                  React + Vite dashboard (optional)
```

## Brand configuration

Edit `configs/brands/demo_haircare.json` to set your brand name, voice, product knowledge, checkout URL, and WhatsApp templates. Or set all values via `.env` — both work.

The `product_logic` field is free-form text injected into the AI prompt as the advisor's knowledge base. Keep it factual; the AI cannot invent claims beyond what you write here.

## Webhook endpoints

| Method | Path | Purpose |
|--------|------|---------|
| POST | `/webhooks/shopify/cart-abandoned` | Shopify cart webhook |
| POST | `/webhooks/shopify/order-paid` | Purchase confirmation |
| POST | `/webhooks/woocommerce/order` | WooCommerce order |
| POST | `/webhooks/quiz-completed` | Quiz funnel lead |
| POST | `/webhooks/consent` | Explicit consent opt-in |
| POST | `/webhooks/whatsapp/incoming` | Customer WhatsApp reply |
| POST | `/webhooks/bolna/call-status` | Bolna voice call events |
| GET  | `/admin/dashboard` | Analytics dashboard |
| GET  | `/admin/sequences` | All active sequences |

Secure incoming webhooks by setting `WEBHOOK_API_KEY` in `.env`. Send it as the `X-D2C-Api-Key` header from your store.

## Going live checklist

- [ ] Set `GROQ_API_KEY` (free at console.groq.com)
- [ ] Set `AISENSY_API_KEY` or `WATI_API_ENDPOINT` + `WATI_ACCESS_TOKEN`
- [ ] Get a Meta-approved WhatsApp template through your BSP
- [ ] Set `WEBHOOK_API_KEY` and configure your store to send it
- [ ] Set `SEND_LIVE=true`
- [ ] Point your store's webhook URLs at your server
- [ ] (Optional) Set `BOLNA_API_KEY` + `BOLNA_AGENT_ID` + `BOLNA_FROM_NUMBER` for voice
- [ ] (Optional) Set `DATABASE_URL` to PostgreSQL for production persistence

## Admin UI (optional)

```bash
cd admin-ui
npm install
npm run dev        # dev server at http://localhost:5173
npm run build      # production build → admin-ui/dist/
```

The UI talks to the API at `http://localhost:8000` by default. Set `VITE_API_URL` to override.

## Environment variables

See `.env.example` for the full list with descriptions. Minimum required:

| Variable | Required | Description |
|----------|----------|-------------|
| `GROQ_API_KEY` | Yes | LLM provider (free tier available) |
| `AISENSY_API_KEY` | For WhatsApp | AiSensy BSP key |
| `WATI_API_ENDPOINT` + `WATI_ACCESS_TOKEN` | Alt WhatsApp | Wati instead of AiSensy |
| `BOLNA_API_KEY` | For voice | Bolna AI voice calls |
| `SEND_LIVE` | — | `true` to send real messages (default: `false`) |
| `DATABASE_URL` | — | PostgreSQL URL (default: local SQLite) |
