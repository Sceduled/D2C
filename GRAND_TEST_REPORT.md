# Grand Test Report — D2C Recovery Agent
**Total: 890 tests · 0 failures · 0 errors**
*All external I/O intercepted — no real API calls needed to run tests*

---

## How to run

```bash
python -m pytest tests/                  # full suite (890 tests, ~5 min)
python -m pytest tests/test_grand_e2e.py # grand test only (78 tests, ~30s)
python -m pytest tests/ -q               # silent mode, results only
```

---

## Grand Test Suite — 10 Sections, 78 Tests

---

### Section 1 · Signal Detection — All 9 Languages
**File:** `tests/test_grand_e2e.py::TestSignalDetectionAllLanguages`
**Tests:** 14 · **All passed**

These functions run on every incoming WhatsApp message **before the LLM is called**. They are pure deterministic code — keyword matching. 100% reliable regardless of LLM availability or cost.

| Test | What it verifies | Runtime constraint |
|---|---|---|
| `test_english_opt_out` | "stop", "STOP", "unsubscribe", "quit" all detected | Case-insensitive, trims whitespace |
| `test_hinglish_opt_out` | "band karo", "mat bhejo", "rok do", "band" | Romanised Hindi opt-out works |
| `test_hindi_devanagari_opt_out` | बंद करो, बंद, हटाओ, मत भेजो | Script-accurate matching |
| `test_tamil_opt_out` | நிறுத்து, வேண்டாம் | Tamil script exact match |
| `test_telugu_opt_out` | ఆపు, వద్దు | Telugu script |
| `test_kannada_opt_out` | ನಿಲ್ಲಿಸು, ಬೇಡ | Kannada script |
| `test_malayalam_opt_out` | നിർത്തൂ, വേണ്ട | Malayalam script |
| `test_bengali_opt_out` | বন্ধ করো, থামো | Bengali script |
| `test_gujarati_marathi_opt_out` | બંધ, थांब, बंद करा | Gujarati + Marathi |
| `test_partial_word_does_not_trigger_opt_out` | "stopping by" ≠ opt-out | Only exact keyword match triggers |
| `test_tamil_handoff_phrases` | பணம் திரும்ப, pughar, customer care | Tamil complaint/refund routing |
| `test_tamil_hot_lead_signals` | எப்படி வாங்குவது, vilai enna, discount irukka | Tamil buying intent |
| `test_hinglish_hot_lead` | kaise kharidein, price kya hai, buy karna hai | Romanised Hindi buying intent |
| `test_english_hot_lead_buying_intent` | "how do i pay", "add to cart", "checkout link" | English purchase signals |

**Key finding during testing:** All signals must be lowercase in the constant lists because `is_hot_lead()` and `needs_handoff()` call `message.lower()` on the incoming text but NOT on the signal list. Mixed-case signals would never match.

---

### Section 2 · Structured Output Parsing
**File:** `tests/test_grand_e2e.py::TestStructuredOutputParsing`
**Tests:** 9 · **All passed**

The AI now returns `{"stage": "...", "emotion": "...", "message": "..."}` on every reply. `_parse_structured()` must never crash — the customer always gets a message.

| Test | What it verifies | Runtime constraint |
|---|---|---|
| `test_valid_json_extracts_all_fields` | Clean JSON → stage, emotion, message extracted | Normal production path |
| `test_json_in_markdown_code_block` | Model wraps JSON in ` ```json ` fences — stripped and parsed | Models often add fences despite instructions |
| `test_json_embedded_in_surrounding_text` | JSON buried after preamble text — regex finds it | Model adds intro text before JSON |
| `test_completely_invalid_json_falls_back_to_raw` | Non-JSON → raw text returned as message | Fallback path — customer still receives reply |
| `test_json_missing_message_field_falls_back` | JSON without "message" key → fallback | Malformed but valid JSON |
| `test_empty_message_value_falls_back` | `"message": "   "` → fallback | Model returns empty string |
| `test_generate_reply_surfaces_structured_metadata` | `ReplyResult.stage` and `.emotion` populated | Learning loop reads these |
| `test_generate_reply_falls_back_when_model_returns_plain_text` | Plain text → `stage=""`, `emotion=""` | Tests and edge cases produce plain text |
| `test_generate_reply_fallback_on_llm_exception` | Exception → `ReplyResult(message=SAFE_FALLBACK)` | LLM failure never crashes conversation |

---

### Section 3 · Reasoning Tier Selection
**File:** `tests/test_grand_e2e.py::TestReasoningTierSelection`
**Tests:** 8 · **All passed**

`_pick_tier()` decides whether to use DeepSeek R1 (slower, deeper reasoning) or Llama 3.3 70B (fast). The goal is speed for simple messages and quality for complex ones.

| Test | Scenario | Tier selected |
|---|---|---|
| `test_fresh_first_time_customer_uses_fast_tier` | No history, no profile, no strategy | `fast` |
| `test_short_history_no_profile_uses_fast_tier` | 2-turn conversation, cold customer | `fast` |
| `test_returning_customer_uses_reasoning_tier` | Session 2+ | `reasoning` |
| `test_customer_with_prior_objections_uses_reasoning_tier` | Has raised objections before | `reasoning` |
| `test_objecting_stage_uses_reasoning_tier` | AI read OBJECTING stage from strategy | `reasoning` |
| `test_considering_stage_uses_reasoning_tier` | AI read CONSIDERING stage | `reasoning` |
| `test_deep_conversation_uses_reasoning_tier` | 5+ turn conversation | `reasoning` |
| `test_ready_stage_uses_fast_tier` | READY — customer wants to buy, don't slow it down | `fast` |

**Why this matters:** In a real conversation, a READY customer asking "how do I pay?" must get a checkout link within 2 seconds. Spinning up DeepSeek R1 thinking for 4 seconds at that moment would lose the sale.

---

### Section 4 · Thinking Strip (DeepSeek R1)
**File:** `tests/test_grand_e2e.py::TestThinkingStrip`
**Tests:** 4 · **All passed**

DeepSeek R1 outputs reasoning inside `<think>...</think>` before the actual reply. These blocks are stripped before the reply reaches the customer.

| Test | Input | Output |
|---|---|---|
| `test_strips_think_block_from_output` | `<think>reasoning</think>Reply` | `Reply` |
| `test_strips_multiline_thinking` | Multi-line `<think>` block | Just the reply |
| `test_no_think_block_returns_unchanged` | Normal text | Unchanged |
| `test_strips_think_block_leaving_json` | `<think>...</think>{"stage":...}` | Parseable JSON |

**Runtime constraint:** If stripping fails (malformed think block), the raw text including the `<think>` block would reach the customer. The regex uses `re.DOTALL` to handle multi-line blocks reliably.

---

### Section 5 · Language Detection
**File:** `tests/test_grand_e2e.py::TestLanguageDetection`
**Tests:** 10 · **All passed**

Unicode range detection from script characters. Runs before every AI reply call to select the response language.

| Language | Unicode range | Detection test |
|---|---|---|
| Hindi | U+0900–U+097F | ✓ |
| Tamil | U+0B80–U+0BFF | ✓ |
| Telugu | U+0C00–U+0C7F | ✓ |
| Kannada | U+0C80–U+0CFF | ✓ |
| Malayalam | U+0D00–U+0D7F | ✓ |
| Bengali | U+0980–U+09FF | ✓ |
| Gujarati | U+0A80–U+0AFF | ✓ |
| English | (no script range) | → `None` (uses brand default) |
| Hinglish (romanised) | (no script range) | → `None` (brand default) |
| Mixed Tamil+English | Contains Tamil char | → `Tamil` |

**Runtime constraint:** Romanised Hinglish ("kaise kharidein") returns `None` — the language falls back to the brand's default language setting. For brands targeting Hindi-speaking customers, setting `language: "Hinglish"` in brand config handles this.

---

### Section 6 · Full Customer Journeys
**File:** `tests/test_grand_e2e.py::TestHappyPath, TestOptOut, TestHandoff, TestHotLead`
**Tests:** 10 · **All passed**

End-to-end flows via HTTP. Every test uses a fresh isolated SQLite DB and intercepted external calls.

#### Happy Path (TestHappyPathJourney)
```
POST /webhooks/shopify/cart-abandoned
  → sequence created (status: active)
  → step 0 WhatsApp sent immediately
  → follow-up jobs scheduled in APScheduler

POST /webhooks/whatsapp/message-received (text: "What is in this product?")
  → AI generates reply (fast tier, new customer)
  → sequence status → in_conversation

POST /webhooks/shopify/order-created
  → sequence status → suppressed
  → follow-up jobs cancelled
  → conversion recorded in strategy_outcomes
```

#### Opt-Out Mid-Conversation (TestOptOutMidConversation)
```
Customer engages for 2 turns, then sends "band karo" (Hindi opt-out)

System response:
  → action: opted_out
  → phone added to blacklist
  → sequence status → suppressed
  → ALL pending scheduler jobs removed
  → EXACTLY ONE message sent: opt_out_confirm ("You've been unsubscribed...")
  → No AI reply — opt-out is deterministic, not AI-routed
```
**Key finding:** The system sends 1 confirmation message on opt-out. Tests that expect 0 messages after opt-out are wrong — the confirmation IS a message.

#### Human Handoff (TestHandoffJourney)
```
"I want a refund please" / "शिकायत है मुझे" / "புகார் இருக்கு customer care கொடு"

System response:
  → action: handed_off
  → sequence status → handed_off
  → ALL pending scheduler jobs removed
  → Support brief generated and sent to ops
```

#### Hot Lead (TestHotLeadJourney)
```
"how do i pay for this right now?" / "eppadi vaanguvadhu? order pannanum"

System response:
  → action: replied (AI still converses — doesn't hand off)
  → response JSON includes "hot_lead": true
  → Brand alerted via EMAIL (SendGrid) — requires human_handoff_email + sendgrid_api_key
  → AI WhatsApp reply sent immediately
```
**Key finding:** Hot lead alerts go via email, NOT WhatsApp. In tests without `human_handoff_email` set, the alert is silently skipped. Check `response.json()["hot_lead"]` to verify detection.

---

### Section 7 · Failure Scenarios
**File:** `tests/test_grand_e2e.py::TestLLMFailureSafety, TestWhatsAppDeliveryFailure`
**Tests:** 4 · **All passed**

| Failure | System response | Customer experience |
|---|---|---|
| LLM goes down | `ReplyResult(message=_SAFE_FALLBACK)` | Safe fallback message sent |
| WhatsApp delivery error | Reply saved to retry queue | Sequence stays active, retry attempted later |
| WhatsApp error | Sequence stays `in_conversation` | Not suppressed — delivery failure ≠ opt-out |

**Safe fallback message:** *"That's a fair question — let me make sure I give you the right answer rather than guess. Could you tell me a bit more about your specific concern?"* — this is empathetic and asks a question, so even on LLM failure the conversation can continue.

---

### Section 8 · Send Window and Rate Limits
**File:** `tests/test_grand_e2e.py::TestSendWindow, TestMaxMessagesPerDay`
**Tests:** 4 · **All passed**

| Test | Time | Result |
|---|---|---|
| `test_outside_window_returns_false` | 03:30 IST (21:30 UTC) | `is_within_window → False` |
| `test_inside_window_returns_true` | 14:00 IST (08:30 UTC) | `is_within_window → True` |
| `test_boundary_exactly_at_window_start_is_allowed` | 09:00 IST (03:30 UTC) | `is_within_window → True` |
| `test_third_message_same_day_is_blocked` | After 2 messages today | `get_messages_today ≥ 2 → skip` |

**Implementation note for send window tests:** `_fire_step()` helper sets `demo_fast_sequence=True` which bypasses the window check. Tests that need to verify the window gate must call `_send_followup_job()` directly and patch `demo_fast_sequence=False`, OR test `is_within_window()` directly (cleaner).

**Implementation note for daily cap tests:** `_fire_step()` deletes `messages_sent` before firing, which resets the daily count to 0 on each call. Tests verifying the cap must either (a) call `_send_followup_job()` directly without the delete, or (b) manually insert rows into `messages_sent` to simulate messages already sent.

---

### Section 9 · Voice Call Lifecycle
**File:** `tests/test_grand_e2e.py::TestVoiceCallLifecycle`
**Tests:** 4 · **All passed**

Bolna AI sends webhook events to `/webhooks/bolna/call-status`. Each status triggers a different path.

| Bolna status | What it means | System action |
|---|---|---|
| `completed` (not voicemail) | Human answered, AI conversation happened | Transcript stored, profile updated, signals scanned |
| `completed` (voicemail=true) | Machine answered | WhatsApp follow-up sent, no retry |
| `no-answer` (< 2 attempts) | Phone rang, no pickup | Retry job scheduled (timestamp-based ID) |
| `no-answer` (2+ attempts) | Exhausted retries | WhatsApp fallback sent |
| `busy` | Line busy | Retry scheduled with 1h delay |
| `failed` / `canceled` | Call infrastructure error | Status updated, no retry |

**Key finding for no-answer retry test:** Bolna sends `status: "no-answer"` as the top-level field — NOT `status: "completed"` with `hangup_reason: "no_answer"`. The voice handler routes on the top-level status field at line 87. Passing the wrong status silently falls to `_handle_completed` instead.

**Retry job ID format:** `voice_retry_{sequence_id}_{unix_timestamp}` — timestamp changes every second. Tests must use `startswith(f"voice_retry_{sid}_")` to find the job.

---

### Section 10 · Replenishment and Post-Purchase
**File:** `tests/test_grand_e2e.py::TestReplenishmentCycle`
**Tests:** 2 · **All passed**

| Test | Constraint |
|---|---|
| `test_purchase_schedules_replenishment_job` | Confirmed purchase → replenishment job added to scheduler at `replenishment_delay_days` (default 45) |
| `test_blacklisted_customer_no_replenishment` | Opt-out before purchase → no replenishment job created (respects blacklist) |

---

### Section 11 · Security and Auth
**File:** `tests/test_grand_e2e.py::TestSecurityAndAuth`
**Tests:** 5 · **All passed**

| Endpoint | Auth required | Key header |
|---|---|---|
| `/webhooks/shopify/*` | Only when `WEBHOOK_API_KEY` is set | `X-D2C-Api-Key` |
| `/webhooks/whatsapp/message-received` | Never | WhatsApp providers don't send custom keys |
| `/admin/*` | When `ADMIN_API_KEY` is set | `X-Admin-Api-Key` |

**Runtime constraint:** Auth is disabled by default (`WEBHOOK_API_KEY=""` → bypass). In production, set both `WEBHOOK_API_KEY` (for store webhooks) and `ADMIN_API_KEY` (for dashboard access). Missing or wrong key returns `401`.

---

### Section 12 · Data Integrity
**File:** `tests/test_grand_e2e.py::TestDataIntegrity`
**Tests:** 6 · **All passed**

| Test | Invariant verified |
|---|---|
| `test_duplicate_cart_same_phone_creates_one_sequence` | Two cart events for same phone → same `sequence_id` returned |
| `test_max_turns_enforced` | After `max_conversation_turns`, status set back to `active` (scheduler resumes steps) |
| `test_sequence_status_lifecycle` | `active → in_conversation → suppressed` — exact order |
| `test_blacklisted_phone_new_cart_rejected` | After opt-out, no new messages sent even if new cart event arrives |
| `test_unknown_phone_reply_does_not_crash` | WhatsApp reply from unknown phone → 200 OK, not 500 |
| `test_health_endpoint_always_200` | `/health` never returns 4xx/5xx |

**Key finding about max_turns:** The `max_conversation_turns` setting does NOT make the AI refuse to reply at the cap. It sets the sequence status back to `active` so the scheduler's remaining follow-up steps can resume. There is no hard reply ceiling — the guard is about resuming the scheduled sequence, not silencing the AI.

---

## Real Runtime Constraints Summary

These are the hard rules the production system enforces regardless of AI state:

### Always deterministic (code, not AI)
1. Opt-out in 9 languages → immediate blacklist + suppress. No AI involvement.
2. Handoff phrases (complaint, refund, legal) → immediate status change. No AI reply.
3. Send window (09:00–21:00 local time) → messages held, not dropped.
4. Max messages per day → scheduler skips excess sends.
5. Blacklist → no message sent to any blacklisted number, ever.
6. Duplicate sequences → deduplicated by phone number.

### AI-assisted but code-enforced
7. Hot lead detection → AI reply still sent + email alert triggered. Alert silently skipped if `human_handoff_email` not configured.
8. Language detection → Unicode range check in code, AI responds in detected language.
9. Guardrail filter → AI output filtered post-generation; retry with modified prompt if rejected.

### AI-controlled (prompt-guided, not code-enforced)
10. Stage assessment (CURIOUS/CONSIDERING/OBJECTING/READY/COLD) — surfaced in `ReplyResult.stage`
11. Emotion detection — surfaced in `ReplyResult.emotion`
12. Which objection script to apply
13. Response language selection (after code detects the script)

### Infrastructure failure modes
14. LLM failure → safe fallback message sent (customer never sees an error)
15. WhatsApp delivery error → retry queue (sequence stays active)
16. Voice call no-answer → retry up to 2x, then WhatsApp fallback
17. Voice voicemail → WhatsApp follow-up, no retry

---

## What is NOT tested (by design)

| Excluded | Reason |
|---|---|
| Real WhatsApp message delivery | Requires live AiSensy/Wati account |
| Real LLM response quality | Groq/Anthropic API — non-deterministic |
| Real Bolna voice call | Requires live Bolna + phone number |
| Email delivery (hot lead / handoff) | Requires SendGrid + `human_handoff_email` |
| TRAI DND registry lookup | Requires paid API key |
| PostgreSQL-specific queries | SQLite used in all tests |

All of the above are abstracted by `conftest.py` fixtures so the full 890-test suite runs in ~5 minutes with zero external dependencies and zero API costs.
