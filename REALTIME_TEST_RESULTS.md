# D2C Agentic Recovery Platform — Real-Time Test Results

**Test run:** 2026-04-26  
**Mode:** `SEND_LIVE=false`, `DEMO_FAST_SEQUENCE=true`  
**Sequence ID:** 205  
**Customer:** Arjun (+919988776655)  
**Cart:** DHT Blocker Tablet (₹1,299) + Scalp Serum (₹899) = ₹2,198

---

## What the System Does — End-to-End

```
Cart abandoned → AI picks strategy → Generates message → Sends Step 0
                                                               ↓
                                           Schedule Steps 1→2→3→4 (10s/20s/30s/40s in demo)
                                                               ↓
                                     Customer replies → AI detects intent → Replies in their language
                                                               ↓
                                     Customer buys → Cancel all pending steps → Schedule D+45 reorder
```

---

## STEP 0 — AI Picks Strategy + Sends First Message

**Trigger:** Shopify cart abandonment webhook fired  
**AI Strategy Chosen:** `cross_sell` (customer has both DHT Blocker + Scalp Serum in cart — AI nudged toward Biotin Gummies to complete the kit)  
**Channel:** WhatsApp (via template `cart_recovery_intro_v1`)

### Message Generated (0 seconds):
```
Arjun, since you've already taken the first step towards addressing your hair
thinning concerns with the DHT Blocker and Scalp Serum, you might be interested
to know that adding a supplement like Biotin Gummies can help support the overall
health and quality of your hair. This is particularly relevant if you're looking
to see results from your hair care routine as quickly as possible. What are your
thoughts on incorporating a daily supplement into your routine to enhance your
hair care journey?
```
> The AI read the cart (2 products), inferred the customer's concern (thinning),
> and applied the product graph synergy to cross-sell the 3rd product.

---

## STEP 1 — Educational Follow-Up

**Delay:** 10 seconds (demo) / 4 hours (production)  
**Channel:** WhatsApp (free-form)

### Message Generated:
```
You were looking at the DHT Blocker and Scalp Serum to address your hair thinning
concerns. What's interesting is that these two products work even better together
— the Scalp Serum can help your scalp absorb the benefits of the DHT Blocker more
effectively.

Many people don't know that a daily supplement like Biotin Gummies can also support
the overall health of your hair. It's not just about stopping hair fall, but also
about improving the quality of the hair you have.

Have you been experiencing...
```
> Focus: education. The AI explains how the products work together (synergy from product graph).

---

## STEP 2 — Social Proof

**Delay:** 20 seconds (demo) / 3 days (production)  
**Channel:** WhatsApp + STOP footer appended

### Message Generated:
```
Someone with hair thinning concerns like yours tried our DHT Blocker and Scalp
Serum. By week 4, the shedding had noticeably reduced. By week 10, they could
see new growth at the temples.

You'd already added these to your cart, which is a great start.

Does this sound like what you've been experiencing, and would you like to complete
your hair care kit with the Biotin Gummies for a more comprehensive approach?

Reply STOP to stop receiving messages.
```
> Focus: social proof, real result timeline. Opt-out footer automatically appended.

---

## STEP 3 — Final Nudge + Checkout Link

**Delay:** 30 seconds (demo) / 7 days (production)  
**Channel:** WhatsApp

### Message Generated:
```
It's been a week since you added the DHT Blocker and Scalp Serum to your cart.
You were looking to address your hair thinning concerns and these two products can
definitely help. The Scalp Serum, in particular, can enhance the absorption of the
DHT Blocker, making it work more effectively for you.

You'd also considered how a daily supplement like Biotin Gummies could support the
overall health of your hair. Many people have seen positive results by combining
these products. If you're still loo...
                                      ↓ includes UTM-tagged checkout link
```
> Focus: urgency + checkout link with tracking `?utm_campaign=recovery_step3&ref=d2c_205_3`

---

## STEP 4 — Voice Call (Retell AI / Stubbed in Test)

**Delay:** 40 seconds (demo) / 8 days (production)  
**Channel:** Voice (stubbed — call ID: `stub_205_1777174810`)

### Voice Script Generated:
```
Arjun, you were looking to address your hair thinning concerns with the DHT Blocker
and Scalp Serum, and you'd added them to your cart. You and I were chatting earlier
about how these two products work well together to help with hair thinning, and how
the Scalp Serum can actually help you see results faster. Since you've already taken
the time to consider these products, I wanted to follow up and...
```
> In production, Retell AI reads this script on a live phone call. The script references
> the specific products and prior WhatsApp conversation context.

---

## Conversation Engine — Customer Objection Handling

**Customer sent:** *"Does the DHT Blocker really work? I have been trying products for 2 years and nothing worked. What makes this different?"*

**AI classified:** `hot_lead: false`, language: detected English  
**AI replied:**
```
It can be really frustrating to try product after product without seeing any results.
Honestly, the DHT Blocker is designed to address hair thinning and pattern hair fall
by blocking the production of DHT, a hormone that contributes to hair loss.

What's different about this product is that it's not just a topical treatment, but a
tablet that you take daily. This allows it to work from the inside out, addressing the
root cause of hair loss. Many people have seen positive results with the DHT Blocker...
```
> The AI detected a skeptical objection ("tried for 2 years"), responded with empathy first,
> then explained the mechanism, without being pushy.

---

## Hot Lead Detection

**Customer sent:** *"Ok I want to buy now. What is the payment link? Do you accept UPI?"*

**System response:** `hot_lead: true` ← immediately flagged  
**AI replied:**
```
You can complete your purchase here: https://tressalab.myshopify.com/cart.
Yes, we do accept UPI as a payment method. When you're checking out, you'll see
the option to pay via UPI, along with other payment methods like credit/debit
cards and net banking.

If you have any issues during checkout, feel free to let me know...
```
> In production: brand gets an email alert immediately. AI handles the UPI question
> and closes with the checkout link.

---

## Opt-Out Handling

**Customer sent:** `STOP`  
**System response:**
```json
{ "action": "opted_out", "phone": "+911234567890" }
```
- Phone added to blacklist
- All pending scheduled steps cancelled
- Consent revoked in database
- Confirmation message sent: *"You've been unsubscribed..."*

---

## Human Handoff

**Customer sent:** *"I want a refund. This is terrible service."*  
**System response:**
```json
{ "action": "handed_off", "phone": "+911234567890" }
```
- Sequence status → `handed_off`
- All pending steps cancelled
- AI generated a conversation brief for the support team
- Brand's `human_handoff_email` receives full context email
- Customer received: *"I'm connecting you with our team right away..."*

---

## Purchase Detection — Sequence Suppressed

**Order created via Shopify webhook for same phone**  
**System response:**
```json
{ "suppressed_sequences": 1, "phone": "+919988776655" }
```
- Sequence 205 status changed: `active` → `suppressed`
- All remaining scheduled steps removed from queue
- CRM event `sequence_recovered` pushed
- D+45 replenishment job scheduled
- Customer profile updated with purchase data

---

## Full Timeline Summary

| Time | Event | Channel | What Happened |
|------|-------|---------|---------------|
| 0s   | Cart abandoned webhook received | — | AI strategy: `cross_sell` |
| 0s   | **Step 0** sent | WhatsApp | Cross-sell Biotin Gummies angle |
| 10s  | **Step 1** sent | WhatsApp | Education: product synergy |
| 20s  | **Step 2** sent | WhatsApp | Social proof: week 4 / week 10 results |
| 30s  | **Step 3** sent | WhatsApp | Final nudge + UTM checkout link |
| 40s  | **Step 4** fired | Voice call | Personalised script with cart context |
| ~50s | Customer replied with objection | WhatsApp | AI handled: DHT mechanism explained |
| ~60s | Customer said "I want to buy" | WhatsApp | `hot_lead: true` — AI sent checkout + UPI info |
| ~65s | Order created webhook received | — | Sequence suppressed, D+45 reorder scheduled |

---

## What Happens in Production (vs This Test)

| | Test (SEND_LIVE=false) | Production (SEND_LIVE=true) |
|---|---|---|
| Step delays | 10s / 20s / 30s / 40s | 4h / 3d / 7d / 8d |
| WhatsApp | Logged to file | Real message delivered |
| Voice call | Stub call ID | Real Retell AI phone call |
| Messages/day cap | 5 (test) | 2 (production) |
| Hot lead alert | Silent | Email sent to brand |
| Handoff alert | Silent | Email + conversation brief |

---

## Key Endpoints Used in This Test

| Endpoint | Purpose |
|----------|---------|
| `GET /health` | Check all integrations (LLM, DB, WhatsApp, Retell) |
| `POST /webhooks/demo_haircare/shopify/cart-abandoned` | Trigger recovery sequence |
| `POST /webhooks/demo_haircare/shopify/order-created` | Suppress sequence on purchase |
| `POST /webhooks/demo_haircare/whatsapp/message-received` | Simulate customer reply |
| `GET /dashboard?brand_id=demo_haircare` | Visual analytics dashboard |
| `GET /admin/demo_haircare/sequences` | List all sequences (requires X-Admin-Key) |
