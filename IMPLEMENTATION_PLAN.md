# Implementation Plan — Production Readiness

Four concrete changes to make the system fully production-deployable.

---

## Change 1 — WhatsApp Template Flow for Step 0

### The Problem

WhatsApp Business API has a hard rule: the **first message** to any customer must be a
pre-approved **template message**. You cannot send a free-form AI-generated paragraph
to someone who hasn't messaged you first. Meta will reject it or suspend the account.

The current system sends a fully AI-generated message as step 0. This works in
development (stubbed) but will fail the moment `send_live = True`.

A **24-hour session window** opens only after the customer replies. Inside that window,
free-form AI messages work fine. Outside it (i.e. every new outreach) — template required.

### How It Works in Reality

```
Cart abandoned
    ↓
Step 0 — send approved WhatsApp template
    e.g. "Hi Priya 👋 You left DHT Blocker Tablet in your cart.
          Still thinking about it? Reply YES and I'll share something useful.
          Reply STOP to unsubscribe."
    ↓
Customer replies "YES" (or anything)
    ↓
24-hour window opens
    ↓
Steps 1-3 — free-form AI messages (fully personalized, no restrictions)
    ↓
If 24h passes with no reply → next step must also be a template
```

### What Needs to Be Built

**1. Brand config — add template IDs**

Each brand configures their approved templates in `configs/brands/{brand_id}.json`:

```json
{
  "whatsapp_templates": {
    "step_0": {
      "campaign_name": "tressalab_cart_recovery_v1",
      "params": ["customer_name", "product_name"]
    },
    "step_1_cold": {
      "campaign_name": "tressalab_followup_day3",
      "params": ["customer_name"]
    }
  }
}
```

Templates are created in AiSensy dashboard, submitted to Meta for approval (usually
1-3 days), then the approved campaign name is dropped into the brand config.

**2. `app/whatsapp_sender.py` — add template send function**

```python
def send_whatsapp_template(phone: str, campaign_name: str,
                            params: list[str], intent_event: str) -> dict:
    """Send a Meta-approved template message via AiSensy."""
    payload = {
        "apiKey": settings.aisensy_api_key,
        "campaignName": campaign_name,
        "destination": phone,
        "userName": "customer",
        "templateParams": params,
    }
    # ... same httpx call, same error handling, same logging
```

The existing `send_whatsapp()` is already close to this — the difference is
`campaignName` is a fixed approved template name, not a campaign wrapping a
free-form message.

**3. `app/main.py` — step 0 uses template, not generator**

Current flow in `_intake()`:
```
generate_recovery_message(intent, brand) → send_whatsapp(phone, message)
```

New flow:
```
template_cfg = brand["whatsapp_templates"]["step_0"]
params = [intent.customer_name, first_cart_item_title]
send_whatsapp_template(phone, template_cfg["campaign_name"], params, "step_0")
```

**4. `app/scheduler.py` — detect whether customer is in session**

Before generating a free-form follow-up message, check if the customer replied
recently (within 24h). If yes → free-form. If no → send template.

```python
# In _send_followup_job(), before message generation:
last_reply = get_last_customer_reply_time(sequence_id)
in_session = last_reply and (now - last_reply).total_seconds() < 86400

if in_session:
    message = generate_followup_message(...)  # free-form AI
else:
    send_whatsapp_template(...)               # template required
    return
```

**5. New DB function needed**

```python
def get_last_customer_reply_time(sequence_id: int) -> datetime | None:
    """Return UTC timestamp of most recent customer message in this sequence."""
```

### What the Brand Does

1. Log into AiSensy → create 2-3 message templates matching your brand voice
2. Submit to Meta for approval
3. Drop the approved campaign names into brand config JSON
4. Done — no code changes needed per brand

---

## Change 2 — Phone Number Validation and Normalisation

### The Problem

Shopify sends phone numbers in inconsistent formats:
- `9876543210` (no country code)
- `09876543210` (leading zero)
- `+91 98765 43210` (spaces)
- `91-9876543210` (dashes)
- `+919876543210` (correct E.164)

All of these should be treated as the same number. Right now they are stored as-is,
which means the same customer could have multiple sequences, multiple profiles,
and messages that fail delivery silently.

### How It Works in Reality

Every phone number entering the system passes through one normalisation function
before being stored or used. Invalid numbers are rejected immediately at the
webhook level — before a sequence is created, before any LLM call is made.

### What Needs to Be Built

**New file: `app/phone.py`**

```python
import re

_INDIAN_MOBILE = re.compile(r"^[6-9]\d{9}$")

def normalise(raw: str | None, default_country_code: str = "91") -> str | None:
    """
    Normalise any phone input to E.164 format (+91XXXXXXXXXX).
    Returns None if the number is clearly invalid.
    """
    if not raw:
        return None

    # Strip everything except digits and leading +
    digits = re.sub(r"[^\d]", "", raw)

    # Handle Indian numbers
    if digits.startswith("0") and len(digits) == 11:
        digits = digits[1:]                    # 09876... → 9876...
    if digits.startswith("91") and len(digits) == 12:
        digits = digits[2:]                    # 919876... → 9876...

    # If it's just 10 digits, prepend default country code
    if len(digits) == 10:
        digits = default_country_code + digits # 9876... → 919876...

    if not _INDIAN_MOBILE.match(digits[-10:]):
        return None                            # landline, invalid length, etc.

    return f"+{digits}"
```

**Where it's called:**

- `app/intent_parser.py` — `parse_shopify_cart_abandoned()`, `parse_quiz_completed()`,
  `parse_woocommerce_cart_abandoned()` — normalise phone before returning IntentSignal
- `app/main.py` — in `_intake()`, if `intent.customer_phone is None` after normalisation,
  log and return early (no sequence created)

**Result in reality:**

- `+91 98765 43210` → `+919876543210` — same as `9876543210` — one profile, one sequence
- `011-2345678` (Delhi landline) → `None` — rejected, no sequence wasted
- `00000000` → `None` — rejected immediately

---

## Change 3 — DND Check Before Voice Calls

### The Problem

India's TRAI mandates that numbers registered on the National DND registry cannot
receive unsolicited commercial calls. Violating this carries financial penalties and,
more practically, risks getting the brand's number blacklisted by telecom operators.

### How It Works in Reality

Before step 4 fires a Retell voice call, the system checks:

1. Does the brand config have `voice_consent_required: true`?
2. If yes — did this customer tick the consent checkbox? (stored on their profile)
3. If consent not required — is the number on DND?

If any check fails → voice step is skipped, system sends WhatsApp fallback instead.

### What Needs to Be Built

**1. `app/config.py` — add DND check toggle**

```python
trai_dnd_api_key: str = ""   # empty = skip DND check
```

**2. New file: `app/dnd_check.py`**

```python
import httpx
from app.config import settings

def is_on_dnd(phone: str) -> bool:
    """
    Check TRAI DND registry via scrubbing API.
    Returns True if number is registered DND (do not call).
    Falls back to False (allow call) if API is unreachable — log the error.

    API: TRAI-licensed DND scrubbing providers (e.g. Kaleyra, Route Mobile)
    Swap the URL below with your licensed provider's endpoint.
    """
    if not settings.trai_dnd_api_key:
        return False   # DND check disabled — consent-checkbox path handles compliance

    try:
        r = httpx.get(
            "https://api.your-dnd-provider.com/check",
            params={"number": phone, "key": settings.trai_dnd_api_key},
            timeout=3.0,
        )
        return r.json().get("dnd", False)
    except Exception:
        return False   # fail open — don't block calls if API is down
```

**3. `app/scheduler.py` — add DND gate before voice call**

In `_send_followup_job()`, inside the `if step == 4:` block:

```python
if step == 4:
    if not brand.get("voice_enabled"):
        return

    # DND gate
    from app.dnd_check import is_on_dnd
    if is_on_dnd(intent.customer_phone or ""):
        print(f"[scheduler] seq {sequence_id} step 4 — DND registered, WhatsApp fallback")
        # Fall through to WhatsApp send instead of voice
        message = generate_followup_message(4, intent, brand, checkout_url, ...)
        dispatch(intent, brand, message, event_tag="voice_dnd_fallback")
        log_message(sequence_id, 4, message, "dnd_fallback", channel="whatsapp")
        return

    script = generate_voice_script(intent, brand)
    result = send_voice(intent.customer_phone, script, sequence_id)
    log_message(sequence_id, 4, script, result["status"], channel="voice")
```

**4. Brand config — optional consent field**

```json
{
  "voice_enabled": true,
  "voice_consent_required": true
}
```

If `voice_consent_required` is true, the system checks `customer_profile.voice_consent`
before calling. This is the cleanest compliance path for brands who want zero legal risk.

---

## Change 4 — Shopify Historical Order Sync

### The Problem

When a brand first integrates, every customer looks like a stranger to the Strategist.
Someone who has bought 5 times in the past is treated as `discovery` instead of
`resell`. The first 3-6 months of data are wasted learning what the brand already knows.

### How It Works in Reality

**One-time sync at onboarding:**

1. Brand provides their Shopify shop domain + Admin API access token
2. System calls the Shopify Admin REST API and paginates through all orders
3. For each order: finds the customer by phone, upserts their profile with real history
4. Takes ~2-10 minutes depending on order volume
5. After sync: the Strategist starts day 1 with real context

**Ongoing sync:**

Already handled automatically — every `order-created` webhook updates the customer
profile going forward. The one-time sync just fills the historical gap.

### What Needs to Be Built

**New file: `app/shopify_sync.py`**

```python
"""
One-time Shopify historical order sync.
Pulls all orders via Shopify Admin API and pre-populates customer profiles.
"""

import httpx
from app.db import upsert_customer_profile, record_customer_purchase
from app.phone import normalise


def sync_shopify_history(shop_domain: str, access_token: str, brand_id: str) -> dict:
    """
    Paginate through all Shopify orders and build customer profiles.
    Returns a summary dict with counts.
    """
    headers = {
        "X-Shopify-Access-Token": access_token,
        "Content-Type": "application/json",
    }
    base_url = f"https://{shop_domain}/admin/api/2024-01"

    customers_synced = 0
    orders_processed = 0
    errors = []

    # Shopify paginates via Link header — fetch until no "next" link
    url = f"{base_url}/orders.json?status=any&limit=250&fields=id,customer,line_items,total_price,created_at"

    with httpx.Client(timeout=30.0, headers=headers) as client:
        while url:
            r = client.get(url)
            r.raise_for_status()
            orders = r.json().get("orders", [])

            for order in orders:
                try:
                    _process_order(order, brand_id)
                    orders_processed += 1
                except Exception as e:
                    errors.append(str(e))

            # Follow Shopify's Link header for next page
            link = r.headers.get("Link", "")
            url = _parse_next_link(link)

    return {
        "orders_processed": orders_processed,
        "errors": len(errors),
        "error_samples": errors[:5],
    }


def _process_order(order: dict, brand_id: str) -> None:
    customer = order.get("customer") or {}
    raw_phone = customer.get("phone") or order.get("billing_address", {}).get("phone")
    phone = normalise(raw_phone)
    if not phone:
        return

    products = [
        item["title"]
        for item in order.get("line_items", [])
        if item.get("title")
    ]
    try:
        value = float(order.get("total_price", 0))
    except (ValueError, TypeError):
        value = 0.0

    if not products:
        return

    upsert_customer_profile(phone, brand_id)
    record_customer_purchase(phone, brand_id, value, products)


def _parse_next_link(link_header: str) -> str | None:
    """Extract the 'next' URL from Shopify's Link header."""
    for part in link_header.split(","):
        if 'rel="next"' in part:
            return part.split(";")[0].strip().strip("<>")
    return None
```

**New endpoint in `app/main.py`**

```python
@app.post("/api/{brand_id}/sync/shopify")
async def sync_shopify(
    brand_id: str,
    payload: dict,
    brand: dict = Depends(require_brand_key),
):
    """
    One-time historical sync. Call once at onboarding.
    Body: {"shop_domain": "brand.myshopify.com", "access_token": "shpat_..."}
    """
    from app.shopify_sync import sync_shopify_history

    shop_domain = payload.get("shop_domain", "").strip()
    access_token = payload.get("access_token", "").strip()

    if not shop_domain or not access_token:
        raise HTTPException(status_code=400, detail="shop_domain and access_token required")

    result = sync_shopify_history(shop_domain, access_token, brand_id)
    return {"status": "done", **result}
```

**What the brand does:**

1. Shopify Admin → Apps → Develop Apps → Create app → give it `read_orders`, `read_customers` permission
2. Copy the generated Admin API access token
3. Call once: `POST /api/{brand_id}/sync/shopify` with domain + token
4. Done — historical context loaded, Strategist has real data from day 1

**What this unlocks immediately:**

| Without sync | With sync |
|---|---|
| Repeat buyer treated as `discovery` | Correctly identified as `resell` or `routine_completion` |
| "You abandoned X" message | "You've bought from us 3 times — here's what pairs with what you own" |
| Generic trust-build for everyone | Trust-build only for genuinely skeptical new customers |
| Strategist takes months to learn | Strategist starts informed on day 1 |

---

---

## Change 5 — Human Advisor Persona

### The Problem

After the template message breaks the ice, the AI conversation engine takes over — but it responds in 0.2 seconds, has no name, and says "I am a trusted brand advisor" in its system prompt. Every signal screams bot.

### What Actually Makes It Feel Human

**A consistent name** — one name per brand, used every session. Customers who return feel like they're speaking to the same person. Builds familiarity.

**Response delay** — a real person takes 3-8 seconds to type a WhatsApp reply. Instant response is the clearest bot signal there is. A random 3-8s delay costs nothing and changes perception significantly.

**Honest about being AI if asked directly** — claiming to be human when challenged destroys trust completely. The better answer: *"I'm TressaLab's AI advisor — but I'm not running a script. I'm here specifically for your situation."* This is more disarming than a lie and earns respect.

**The name does NOT replace the writing quality** — specificity, one question at a time, mirroring language, objection handling — these are already built. The persona is the frame around what already works.

### What Needs to Be Built

**1. Brand config — add advisor identity**

```json
{
  "advisor_name": "Meera",
  "advisor_intro": "Meera here from TressaLab"
}
```

**2. `app/conversation_agent.py` — inject advisor name into system prompt**

The `_SYSTEM_TEMPLATE` currently says:
```
"You are a trusted human brand advisor having a private WhatsApp chat with {customer_name} on behalf of {brand_name}."
```

Updated:
```
"You are {advisor_name}, a trusted advisor having a private WhatsApp chat with {customer_name} on behalf of {brand_name}.
Your name is {advisor_name}. Use it naturally — sign off occasionally, use it if the customer asks who they're speaking to.
If the customer directly asks whether you're a bot or AI, be honest: say you're {brand_name}'s AI advisor, not a human —
but that you're specifically here for their situation and genuinely trying to help."
```

`generate_reply()` gets a new optional parameter `advisor_name: str | None = None`, read from `brand.get("advisor_name")`.

**3. `app/main.py` — add response delay in conversation handler**

In `whatsapp_message_received`, before `send_whatsapp(phone, reply, ...)`:

```python
# Human-feel delay — only in live mode (tests run at full speed)
if settings.send_live:
    import asyncio
    await asyncio.sleep(random.uniform(3, 8))
```

The delay is gated on `send_live` so the test suite is not affected.

---

## Build Order and Timeline

| Change | Files changed | Est. time |
|---|---|---|
| Phone normalisation | `app/phone.py` (new), `app/intent_parser.py` | 2–3 hours |
| WhatsApp template flow | `app/whatsapp_sender.py`, `app/main.py`, `app/scheduler.py`, `app/db.py` | 1 day |
| DND check | `app/dnd_check.py` (new), `app/scheduler.py`, `app/config.py` | 3–4 hours |
| Shopify historical sync | `app/shopify_sync.py` (new), `app/main.py` | 1 day |
| Human advisor persona | `app/conversation_agent.py`, `app/main.py`, brand config JSON | 2–3 hours |

**Recommended order:**
1. Phone normalisation first — everything downstream depends on clean phone numbers
2. Human advisor persona — zero risk, immediate improvement
3. Historical sync — deploy at onboarding before going live
4. WhatsApp template flow — required before setting `send_live = True`
5. DND check — add before voice step is enabled

**Total: 4–5 days of development, then the system is production-ready.**

---

## What Changes in Reality After All Four Are Done

**Before:** Brand installs webhook → cart abandoned → AI sends a free-form message
(rejected by Meta) → nothing happens

**After:**

```
Brand installs webhook (5 min)
    ↓
Brand provides Shopify token → one-time sync runs → 3 years of order history loaded
    ↓
Brand creates 2 WhatsApp templates in AiSensy → Meta approves in 1-3 days
    ↓
send_live = True

--- customer abandons cart ---

Shopify webhook fires
    ↓
Phone normalised to E.164 → validated as real Indian mobile
    ↓
Strategist: reads customer history (3 past purchases) → selects "resell" strategy
    ↓
Step 0: approved WhatsApp template sent
"Hi Priya 👋 You left DHT Blocker in your cart.
 Still thinking? Reply YES and I'll share something useful. Reply STOP to opt out."
    ↓
Priya replies "yes what is it"
    ↓
24-hour session opens → free-form AI conversation begins
    ↓
3 exchanges later: Priya clicks checkout link
    ↓
Shopify order-created fires → sequence suppressed → attribution recorded (step 0, reply)
    ↓
D+45: replenishment message sent ("running low on DHT Blocker?")
```
