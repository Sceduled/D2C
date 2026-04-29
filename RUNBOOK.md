# D2C Agent — Run & Admin Guide

## Requirements

| Tool | Version |
|------|---------|
| Python | 3.11+ |
| uvicorn | 0.32+ |
| FastAPI | 0.115+ |
| PostgreSQL | 14+ |

---

## 1. One-time setup

```bash
# Install dependencies
pip install -r requirements.txt

# Create the database (run once)
python -c "from app.db import init_db; init_db()"
```

---

## 2. Configure `.env`

Open `.env` in the project root and fill in the required values:

```env
# Brand identity
BRAND_ID=brand_a           # must match brand_id in your DB
BRAND_NAME=YourBrand
ADVISOR_NAME=Alex

# PostgreSQL
DATABASE_URL=postgresql://postgres:<password>@localhost:5432/d2c_agent

# LLM — at least one required
GROQ_API_KEY=...
# ANTHROPIC_API_KEY=...   # recommended for production
# OPENAI_API_KEY=...

# WhatsApp provider — fill Wati OR AiSensy
WATI_API_ENDPOINT=...
WATI_ACCESS_TOKEN=...

# Admin dashboard
ADMIN_API_KEY=<strong-random-string>

# Set true only when ready to send real messages
SEND_LIVE=false
```

---

## 3. Start the server

### Development (auto-reload on file changes)

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

### Production (multiple workers, no reload)

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 4
```

### Background (Windows, keep terminal free)

```powershell
Start-Process -NoNewWindow python -ArgumentList "-m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload"
```

---

## 4. Admin dashboard

Once the server is running, open your browser:

```
http://localhost:8000/admin/ui/login
```

Enter the `ADMIN_API_KEY` value from your `.env` to log in.

### Pages

| Page | URL | What it shows |
|------|-----|---------------|
| Overview | `/admin/ui/dashboard` | KPI cards, retry queue status |
| Sequences | `/admin/ui/sequences` | All recovery sequences, cancel/filter |
| Conversations | `/admin/ui/conversations` | Live chat threads, reply to customers |
| CRM | `/admin/ui/crm` | Full customer profiles, purchase history, voice calls |
| Customers | `/admin/ui/customers` | Phone lookup, consent management |
| Retry Queue | `/admin/ui/queue` | Failed message retries |

---

## 5. Health check

```bash
curl http://localhost:8000/health
# → {"status":"ok"}
```

---

## 6. Stop the server

```powershell
# Find the PID on port 8000
Get-NetTCPConnection -LocalPort 8000 -State Listen | Select-Object -ExpandProperty OwningProcess

# Kill it
Stop-Process -Id <PID> -Force
```

Or just press `Ctrl+C` in the terminal where uvicorn is running.

---

## 7. Demo / fast-sequence mode

In `.env`, set:

```env
DEMO_FAST_SEQUENCE=true
```

This replaces the real 4h / 3d / 7d delays with 10s / 20s / 30s delays so you can watch the full sequence fire in under a minute. Set back to `false` before going live.

---

## 8. Webhook URLs (for Shopify / WooCommerce)

Point your store's webhooks to:

| Event | URL |
|-------|-----|
| Cart abandoned | `POST https://<your-domain>/webhooks/shopify/cart-abandoned` |
| Order created | `POST https://<your-domain>/webhooks/shopify/order-created` |
| WooCommerce cart | `POST https://<your-domain>/webhooks/woocommerce/cart-abandoned` |
| WooCommerce order | `POST https://<your-domain>/webhooks/woocommerce/order-created` |
| WhatsApp inbound | `POST https://<your-domain>/webhooks/whatsapp/message-received` |

All webhooks accept the `X-D2C-Api-Key` header for authentication (set `WEBHOOK_API_KEY` in `.env`).
