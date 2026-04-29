# D2C Brain Testing — Phase-by-Phase Implementation Guide

Run phases **in order**. Each prompt is self-contained — paste it at the start of a
fresh Claude Code session. The session will read the relevant files itself before
writing anything.

After every phase: run the test command shown at the bottom of that phase's prompt
and confirm everything passes before moving to the next phase.

---

## Phase 1 — Production Fixes

**What this fixes:**
- `suppress_by_phone` leaves ghost jobs in APScheduler after a purchase or opt-out.
  This phase makes the system actively cancel those jobs instead of relying on gate checks.
- Adds a small helper `get_active_sequence_ids_by_phone` to `db.py`.
- No new tests — runs existing 545 tests to confirm nothing broke.

**Paste this prompt:**

```
We are in d:\D2c. Read app/db.py and app/main.py before making any changes.

Make the following production fixes:

1. In app/db.py — add this function just before suppress_by_phone:

def get_active_sequence_ids_by_phone(phone: str) -> list[int]:
    """Return IDs of all active/in_conversation sequences for this phone."""
    with _conn() as conn:
        rows = conn.execute(
            "SELECT id FROM sequences WHERE phone = ? AND status IN ('active', 'in_conversation')",
            (phone,),
        ).fetchall()
        return [row["id"] for row in rows]

2. In app/main.py — add get_active_sequence_ids_by_phone to the existing
   "from app.db import (...)" block.

3. In shopify_order_created — before suppress_by_phone(phone) add:
     _seq_ids = get_active_sequence_ids_by_phone(phone) if phone else []
   After suppress_by_phone(phone) add:
     from app.scheduler import cancel_sequence as _cancel_seq
     for _sid in _seq_ids:
         _cancel_seq(_sid)
   Apply the exact same pattern to woocommerce_order_created.

4. In whatsapp_opted_out — there is already "seq = get_sequence_by_phone(phone)".
   After suppress_by_phone(phone) add:
     if seq:
         from app.scheduler import cancel_sequence as _cancel_seq
         _cancel_seq(seq["id"])

5. In whatsapp_message_received, inside the "if is_opt_out(text):" block,
   before suppress_by_phone(phone) add:
     _opt_seq = get_sequence_by_phone(phone)
   After suppress_by_phone(phone) add:
     if _opt_seq:
         from app.scheduler import cancel_sequence as _cancel_seq
         _cancel_seq(_opt_seq["id"])

After all changes run:
  .venv/Scripts/python.exe -m pytest -q

All 545 existing tests must still pass. Report the final count.
```

---

## Phase 2 — Strategist Brain Tests

**What this covers:**
All 8 strategy types via rules-based fallback, the LLM path (valid JSON, markdown-wrapped
JSON, missing fields, network errors), `strategy_to_instruction` output, and the
data-driven learning path where a proven segment strategy short-circuits the LLM.
~35 tests in `tests/test_brain_strategist_deep.py`.

**Paste this prompt:**

```
We are in d:\D2c. Read app/strategist.py, app/learning.py, and tests/conftest.py
before writing any code.

Create tests/test_brain_strategist_deep.py with the following 35 tests.
All LLM calls use the existing mock_groq autouse fixture from conftest.py.
All DB operations use the isolated_db autouse fixture.
Use make_intent and brand fixtures from conftest.py.

RULES-BASED STRATEGY SELECTION
(import _rules_based_strategy directly from app.strategist)

1.  First-timer (sessions=0, purchase_count=0)                    -> strategy_type="discovery"
2.  Cold lead (sessions=2, purchase_count=0)                      -> "re_engage"
3.  Existing customer abandons different product                   -> "routine_completion"
4.  Existing customer abandons product they already own            -> "resell"
5.  ghost.concern_urgency="chronic" + ghost.skepticism="high"      -> "trust_build"
6.  cart_value >= 2500                                             -> "bundle_push"
7.  3+ cart items                                                  -> "bundle_push"
8.  ghost.decision_style="researcher"                             -> "discovery"
9.  trust_build strategy                                           -> recommended_steps=4
10. re_engage strategy                                             -> recommended_steps=4
11. resell + is_repeat_customer=True                               -> recommended_steps=2
12. discovery (default)                                            -> recommended_steps=3
13. "price" in objections_seen                                     -> urgency="none"
14. ghost.purchasing_power="high"                                  -> urgency="low"
15. "price" in objections_seen                                     -> avoid list contains "Don't lead with price"
16. owned product in product_history                               -> avoid list contains "they already own it"
17. product_graph cross-sell match on cart item                    -> cross_sell_products populated
18. cross-sell skips products customer already owns

LLM PATH (test build_strategy — mock_groq controls the response)

19. Valid JSON response                      -> source="llm", strategy_type used from LLM
20. JSON wrapped in ```json fences           -> parsed correctly, source="llm"
21. JSON missing "strategy_type" field       -> falls back to rules, source="rules"
22. LLM returns invalid JSON                 -> falls back to rules
23. LLM raises an exception                  -> falls back to rules
24. LLM returns empty string ""              -> falls back to rules
25. Lists (product_focus etc.) absent from LLM JSON -> default to []

STRATEGY_TO_INSTRUCTION
(import strategy_to_instruction from app.strategist)

26. Output contains strategy_type in UPPERCASE
27. urgency="none"   -> output contains "do NOT create artificial urgency"
28. urgency="high"   -> output contains "use sparingly"
29. cross_sell_products non-empty -> cross-sell line present in output
30. cross_sell_products=[]        -> no cross-sell line
31. what_to_avoid items appear under "STRICTLY AVOID"
32. opening_hook_idea appears in output

DATA-DRIVEN PATH

33. Monkeypatch app.learning.get_best_strategy_for_segment to return "trust_build".
    Call build_strategy. Check mock_groq.last_call_user contains learning context.
34. Even when proven strategy exists, LLM is still called (learning context is injected,
    not a bypass — confirm mock_groq.calls has at least 1 entry).
35. derive_segment({"event_type": "cart_abandoned", "quiz_answers": {"concern": "thinning",
    "age_band": "25_35"}, "is_repeat_customer": False}, {})
    -> "cart-abandoned_thinning_25-35_new"

After writing the file run:
  .venv/Scripts/python.exe -m pytest tests/test_brain_strategist_deep.py -v --tb=short

All tests must pass. Fix any failures before reporting done.
```

---

## Phase 3 — Message Generator Tests

**What this covers:**
Guardrails (`validate`, `add_opt_out_footer`), all four step generators, strategy
injection into prompts, voice script generation, LLM failure fallbacks, and the
guardrail-retry loop where a forbidden phrase triggers a second LLM call.
~25 tests in `tests/test_brain_message_generator.py`.

**Paste this prompt:**

```
We are in d:\D2c. Read app/followup_generator.py, app/message_generator.py,
app/guardrails.py, and tests/conftest.py before writing any code.

Create tests/test_brain_message_generator.py with 25 tests.
Use mock_groq, make_intent, brand fixtures from conftest.py.

GUARDRAILS (import validate and add_opt_out_footer from app.guardrails)

1.  "guaranteed results" in message          -> validate returns (False, reason containing "guaranteed results")
2.  "clinically proven" in message           -> validate fails
3.  "cure" in message                        -> validate fails
4.  Brand forbidden_words match              -> validate fails with "brand forbidden: ..."
5.  Clean message                            -> validate returns (True, "")
6.  add_opt_out_footer(msg, step=1)          -> "Reply STOP" appended
7.  add_opt_out_footer(msg, step=3)          -> "Reply STOP" appended
8.  add_opt_out_footer(msg, step=0)          -> nothing appended (step 0 = first-touch)
9.  Message already contains "STOP"         -> footer not added again (no duplicate)

FOLLOWUP GENERATOR (import generate_followup_message from app.followup_generator)

10. Step 1 -> LLM called, mock response returned, opt-out footer in result
11. Step 2 -> LLM called, footer in result
12. Step 3 -> LLM called, footer in result
13. strategy dict passed -> mock_groq.last_call_system or last_call_user contains
    the strategy_type string (strategy_to_instruction was injected)
14. extra_instruction="Avoid X" passed -> "Avoid X" appears in the prompt
15. LLM raises exception on step 1 -> safe fallback string returned, no crash
16. variant="control"    -> no crash
17. variant="variant_a"  -> no crash

VOICE SCRIPT (import generate_voice_script from app.followup_generator)

18. generate_voice_script -> LLM called, mock response returned
19. LLM exception in voice script -> safe fallback string returned, no crash

FIRST-TOUCH MESSAGE (import generate_recovery_message from app.message_generator)

20. Returns mock_groq.default_text
21. LLM exception -> safe fallback string returned
22. strategy dict passed -> strategy fields present in mock_groq.last_call_system

GUARDRAIL RETRY LOOP
(test via generate_followup_message — it calls validate internally and retries once)

23. Queue: mock_groq.queue("clinically proven results") then mock_groq.queue("Clean message").
    Call generate_followup_message for step 1. First response fails validate.
    Returned text should be the clean second response (not the forbidden one).
24. Queue: mock_groq.queue("guaranteed results") then mock_groq.queue("safe text").
    Same pattern — safe text returned.
25. Two consecutive calls both return forbidden text -> first retry also fails ->
    second (forbidden) response is returned anyway (one retry max, no infinite loop).

After writing the file run:
  .venv/Scripts/python.exe -m pytest tests/test_brain_message_generator.py -v --tb=short

All tests must pass.
```

---

## Phase 4 — Conversation Flow Tests

**What this covers:**
Signal detection (opt-out, handoff, hot lead, language detection) as unit tests, then
the full conversation state machine via the HTTP client: status transitions, scheduler
job cancellation, history growth, preferred_send_hour, and the generate_reply history
truncation at 10 turns.
~30 tests in `tests/test_brain_conversation_flow.py`.

**Paste this prompt:**

```
We are in d:\D2c. Read app/conversation_agent.py, the whatsapp_message_received handler
in app/main.py, and tests/conftest.py before writing any code.

Create tests/test_brain_conversation_flow.py with 30 tests.

Helpers to define at the top of the file:
  HEADERS = {"X-D2C-Api-Key": "test-key-123"}
  def _p(n): return f"+9199000{n:05d}"

  def _cart(client, phone, brand="brand_a"):
      payload = {
          "customer": {"first_name": "Priya", "phone": phone, "email": "p@test.com"},
          "line_items": [{"title": "DHT Blocker", "quantity": 1, "price": "1299.00"}],
          "total_price": "1299.00", "currency": "INR",
      }
      r = client.post(f"/webhooks/{brand}/shopify/cart-abandoned",
                      json=payload, headers=HEADERS)
      assert r.status_code == 200
      return r

  def _reply(client, phone, text, brand="brand_a"):
      digits = phone.lstrip("+")
      return client.post(f"/webhooks/{brand}/whatsapp/message-received",
                         json={"waId": digits, "text": text})

SIGNAL DETECTION UNIT TESTS
(import is_opt_out, needs_handoff, is_hot_lead, detect_language from app.conversation_agent)

1.  is_opt_out("stop")                              -> True
2.  is_opt_out("STOP")                              -> True
3.  is_opt_out("band karo")                         -> True
4.  is_opt_out("बंद")                               -> True
5.  is_opt_out("ok fine")                           -> False
6.  is_opt_out("I can't stop thinking about this")  -> False
7.  needs_handoff("I want a refund")                -> True
8.  needs_handoff("speak to a manager")             -> True
9.  needs_handoff("good product")                   -> False
10. is_hot_lead("how do i pay")                     -> True
11. is_hot_lead("buy now")                          -> True
12. is_hot_lead("I'll think about it")              -> False
13. detect_language("मुझे यह चाहिए")               -> "Hindi"
14. detect_language("இது நல்லது")                  -> "Tamil"
15. detect_language("hello there")                  -> None

CONVERSATION STATE MACHINE (via HTTP client)

16. Reply to active sequence        -> response action not "ignored", sequence status="in_conversation"
17. Opt-out reply "stop"            -> action="opted_out", sequence status="suppressed", phone blacklisted
18. After opt-out reply             -> mock_scheduler has no step jobs for that sequence
19. Handoff reply "I want a refund" -> action="handed_off", status="handed_off"
20. After handoff                   -> mock_scheduler has no step jobs for that sequence
21. Hot lead reply "how do i pay"   -> action contains "hot_lead_alert", sequence still active
22. Empty text body                 -> action="ignored"
23. Missing phone (no waId field)   -> action="ignored"
24. Reply with no active sequence   -> action="no_active_sequence"

LANGUAGE DETECTION VIA HTTP:

25. Hindi Devanagari reply -> response not "ignored", sequence status="in_conversation"
26. Tamil script reply     -> same

CONVERSATION HISTORY:

27. Three sequential replies -> get_conversation_history(seq_id) returns 6 rows
    (3 customer + 3 assistant turns)
28. preferred_send_hour set on sequence after first reply
    (check db.get_sequence(seq_id)["preferred_send_hour"] is not None)

GENERATE_REPLY UNIT TESTS:
(import generate_reply from app.conversation_agent)

29. Call generate_reply with a history list of 12 turns.
    Check len(mock_groq.last_call_messages) <= 11
    (system prompt + at most 10 history turns + the new incoming message = 12,
    but the function slices history[-10:] so messages list = system + 10 + 1 = 12 max.
    Assert len <= 12.)
30. generate_reply when mock_groq raises an exception -> returns _SAFE_FALLBACK string
    (import _SAFE_FALLBACK from app.conversation_agent to compare)

After writing the file run:
  .venv/Scripts/python.exe -m pytest tests/test_brain_conversation_flow.py -v --tb=short

All tests must pass.
```

---

## Phase 5 — Voice Flow Tests

**What this covers:**
Every disconnection reason (all 9), retry counting, WhatsApp fallback after exhaustion,
transcript analysis (hot lead + handoff detection), the retry voice job gates, and the
fallback WhatsApp message content.
~30 tests in `tests/test_brain_voice_flow.py`.

**Paste this prompt:**

```
We are in d:\D2c. Read app/voice_handler.py and tests/conftest.py before writing any code.

Create tests/test_brain_voice_flow.py with 30 tests.

Setup helpers to define at the top of the file:
  import app.db as db

  def _make_seq(brand_id="brand_a", phone="+919900000001"):
      sid = db.create_sequence(brand_id, phone, "Priya", "cart_abandoned",
                               {"event_type": "cart_abandoned", "customer_name": "Priya",
                                "customer_phone": phone, "customer_email": "p@t.com",
                                "cart_items": [], "cart_value": 0, "currency": "INR",
                                "quiz_answers": {}, "is_repeat_customer": False, "raw": {}})
      return sid

  def _make_call(seq_id, call_id="call_001", phone="+919900000001"):
      db.log_voice_call(seq_id, call_id, phone)
      return call_id

Use brand_loader fixture in tests that trigger load_brand inside the handler.
Import handle_call_ended, handle_call_analyzed from app.voice_handler.

HANDLE_CALL_ENDED — all disconnection reasons:

1.  "user_hangup"            -> action="answered"
2.  "agent_hangup"           -> action="answered"
3.  "max_duration_reached"   -> action="answered"
4.  "call_transfer"          -> action="answered"
5.  "dial_no_answer" attempt 1  -> action contains "retry_scheduled", retry job in mock_scheduler
6.  "dial_no_answer" attempt 2  -> retry_scheduled again
7.  "dial_no_answer" attempt 3  -> action="no_answer_whatsapp_sent", mock_whatsapp has item
    (_MAX_CALL_ATTEMPTS = 3; set up by calling increment_voice_call_attempts twice before)
8.  "inactivity"             -> same path as dial_no_answer (retry_scheduled on attempt 1)
9.  "voicemail_reached"      -> action="voicemail_whatsapp_sent", WhatsApp sent immediately
10. "machine_detected"       -> voicemail path (WhatsApp sent immediately)
11. "dial_busy" attempt 1    -> retry scheduled with 1h delay (check run_date in mock_scheduler job)
12. "dial_busy" attempt 3    -> action="busy_whatsapp_sent"
13. "dial_failed"            -> action="failed", no WhatsApp sent
14. "error_llm_timeout"      -> action="failed"
15. Unknown call_id           -> action="ignored"
16. call_id found but sequence deleted -> action="ignored"

HANDLE_CALL_ANALYZED:

17. call_analyzed payload stored: voice_call status becomes "analyzed"
18. Transcript turns stored in conversations table with "[voice]" prefix
    (check db.get_conversation_history(seq_id) has rows containing "[voice]")
19. Customer line contains "how do i pay" (hot lead) -> result["signals"] contains "hot_lead_alert"
20. Customer line contains "I want a refund" (handoff) -> result["signals"] contains "handoff",
    sequence status="handed_off", mock_scheduler has no step jobs
21. Both hot_lead + handoff in same transcript -> both in signals
22. Only "user" role turns scanned — agent turns with "refund" do NOT trigger handoff
23. Empty transcript_object -> no conversation rows added, returns {"action": "transcript_stored"}
24. Unknown call_id, fetch_transcript returns None -> action="ignored"
25. Unknown call_id, fetch_transcript returns a valid payload -> processed normally

RETRY VOICE JOB (import _retry_voice_job from app.voice_handler):

26. Suppressed sequence -> send_voice NOT called (mock_voice.calls empty)
27. Blacklisted phone -> send_voice NOT called
28. Valid active sequence -> send_voice called (mock_voice.calls has 1 item), log_message recorded

HELPER MESSAGE CONTENT:

29. Voicemail WhatsApp message (from _send_voicemail_whatsapp) contains customer name "Priya"
    and the brand checkout_url "https://example.com/cart"
30. No-answer WhatsApp message (from _send_no_answer_whatsapp) contains customer name and checkout_url

After writing the file run:
  .venv/Scripts/python.exe -m pytest tests/test_brain_voice_flow.py -v --tb=short

All tests must pass.
```

---

## Phase 6 — Learning Loop Tests

**What this covers:**
`record_sequence_outcome` for all four outcomes (purchase, opted_out, expired, engaged),
profile updates, segment derivation format, `build_learning_context`, and
`get_best_strategy_for_segment`.
~25 tests in `tests/test_brain_learning_loop.py`.

**Paste this prompt:**

```
We are in d:\D2c. Read app/learning.py, the strategy_outcomes and
successful_conversations table definitions in app/db.py, and tests/conftest.py
before writing any code.

Create tests/test_brain_learning_loop.py with 25 tests.

Use isolated_db (autouse). Create sequences and customer profiles via db functions
directly. Import record_sequence_outcome, derive_segment, build_learning_context,
get_best_strategy_for_segment from app.learning. Import db functions as needed.

Helper at top of file:
  import app.db as db

  def _seq(brand_id="brand_a", phone="+919900000001"):
      strategy = {"strategy_type": "trust_build", "primary_angle": "honest approach",
                  "tone": "empathetic", "language_style": "indian_english",
                  "product_focus": [], "cross_sell_products": [], "what_to_avoid": [],
                  "urgency": "none", "recommended_steps": 3}
      sid = db.create_sequence(brand_id, phone, "Priya", "cart_abandoned",
                               {"event_type": "cart_abandoned", "customer_name": "Priya",
                                "customer_phone": phone, "customer_email": "p@t.com",
                                "cart_items": [], "cart_value": 0, "currency": "INR",
                                "quiz_answers": {}, "is_repeat_customer": False, "raw": {}})
      db.save_strategy_to_sequence(sid, strategy)
      db.upsert_customer_profile(phone, brand_id, {"language_style": "indian_english"})
      return sid

RECORD_SEQUENCE_OUTCOME:

1.  outcome="purchase"  -> strategy_outcomes row with correct brand_id, strategy_type="trust_build", outcome="purchase"
2.  outcome="purchase"  -> customer_profile.what_worked updated (not None)
3.  outcome="purchase"  -> if conversation history exists, successful_conversations row saved
4.  outcome="opted_out" -> strategy_outcomes row created
5.  outcome="opted_out" -> customer_profile.what_didnt_work updated
6.  outcome="opted_out" -> NO successful_conversations row
7.  outcome="expired"   -> strategy_outcomes row created
8.  outcome="expired"   -> what_worked NOT changed (stays None)
9.  outcome="expired"   -> what_didnt_work NOT changed (stays None)
10. outcome="engaged"   -> strategy_outcomes row created
11. outcome="engaged"   -> successful_conversations row saved (if history exists)
12. outcome="engaged"   -> what_worked NOT changed
13. Sequence with no strategy_json -> outcome recorded with strategy_type="unknown"
14. Non-existent sequence_id -> no crash, no rows written

DERIVE_SEGMENT:

15. event_type="cart_abandoned", concern="thinning", age_band="25_35", is_repeat=False
    -> "cart-abandoned_thinning_25-35_new"
16. Missing quiz keys (empty quiz_answers) -> segment contains "unknown_unknown"
17. is_repeat=True -> segment ends with "_repeat"

BUILD_LEARNING_CONTEXT:

18. No data in DB -> returns empty string ""
19. After recording 3 purchase outcomes for same brand+strategy ->
    output contains "WHAT HAS WORKED FOR THIS BRAND"
20. After recording successful conversation -> output contains "REAL CONVERSATIONS THAT CONVERTED"

GET_BEST_STRATEGY_FOR_SEGMENT:

21. No data -> returns None
22. Record enough purchase outcomes for one segment to exceed threshold ->
    returns a strategy_type string (not None)

PROFILE UPDATE via outcome:

23. First purchase  -> what_worked set to non-None string
24. Opt-out         -> what_didnt_work set to non-None string
25. Purchase after opt-out (two separate sequences, same phone) ->
    both what_worked and what_didnt_work populated on the profile

After writing the file run:
  .venv/Scripts/python.exe -m pytest tests/test_brain_learning_loop.py -v --tb=short

All tests must pass.
```

---

## Phase 7 — Purchase Detection Tests

**What this covers:**
The full purchase cutoff mechanism — Shopify and WooCommerce order webhooks,
attribution step tracking, scheduler job cancellation, replenishment guard, hot lead
vs confirmed purchase distinction, multi-brand isolation behavior, and the opt-out
webhook path.
~40 tests in `tests/test_purchase_detection.py`.

**Paste this prompt:**

```
We are in d:\D2c. Read app/main.py (shopify_order_created, woocommerce_order_created,
whatsapp_opted_out handlers), app/db.py (suppress_by_phone), and tests/conftest.py
before writing any code.

Create tests/test_purchase_detection.py with 40 tests.

Helpers at top of file:
  HEADERS = {"X-D2C-Api-Key": "test-key-123"}
  def _p(n): return f"+9199000{n:05d}"

  def _cart(client, phone, brand="brand_a"):
      r = client.post(f"/webhooks/{brand}/shopify/cart-abandoned", headers=HEADERS, json={
          "customer": {"first_name": "Priya", "phone": phone, "email": "p@t.com"},
          "line_items": [{"title": "DHT Blocker", "quantity": 1, "price": "1299.00"}],
          "total_price": "1299.00", "currency": "INR",
      })
      assert r.status_code == 200
      return r

  def _shopify_order(client, phone, brand="brand_a"):
      return client.post(f"/webhooks/{brand}/shopify/order-created", headers=HEADERS, json={
          "customer": {"phone": phone},
          "total_price": "1299.00",
          "line_items": [{"title": "DHT Blocker"}],
          "currency": "INR",
      })

  def _woo_order(client, phone, brand="brand_a"):
      return client.post(f"/webhooks/{brand}/woocommerce/order-created", headers=HEADERS, json={
          "billing": {"phone": phone},
          "total": "1299",
          "line_items": [{"name": "DHT Blocker"}],
          "currency": "INR",
      })

  def _reply(client, phone, text, brand="brand_a"):
      return client.post(f"/webhooks/{brand}/whatsapp/message-received",
                         json={"waId": phone.lstrip("+"), "text": text})

BASIC PURCHASE VIA SHOPIFY:

1.  Cart -> order fires -> response suppressed_sequences=1
2.  After order: sequence status="suppressed"
3.  After order: attribution_step=1 when step 1 was sent before the order
    (log a step-1 message via db.log_message before the order fires)
4.  After order: attribution_step=None when no messages were sent
5.  After order: profile.purchase_count=1
6.  After order: profile.product_history contains "DHT Blocker"
7.  After order: scheduler step jobs cancelled (mock_scheduler.get_job("seq_X_step_2") is None)
8.  Order with no active sequence -> suppressed_sequences=0, status 200

PURCHASE VIA WOOCOMMERCE:

9.  Woo cart -> woo order fires -> suppressed_sequences=1
10. Woo order: attribution_step set when step 1 was logged
11. Woo order: profile updated (purchase_count=1)

OPT-OUT WEBHOOK (/whatsapp/opted-out):

12. Cart -> opt-out webhook fires -> blacklisted=True, suppressed_sequences=1
13. After opt-out webhook: sequence status="suppressed"
14. After opt-out webhook: phone in blacklist table
15. After opt-out webhook: scheduler jobs cancelled
16. After opt-out webhook: strategy_outcomes has outcome="opted_out"
17. Opt-out for phone with no active sequence -> blacklisted=True, suppressed_sequences=0

WHATSAPP MESSAGE OPT-OUT (reply "stop"):

18. Cart -> reply "stop" -> action="opted_out"
19. After stop reply: status="suppressed", phone blacklisted
20. After stop reply: scheduler jobs cancelled
21. After stop reply: confirmation WhatsApp sent (mock_whatsapp has intent_event="opt_out_confirm")

PURCHASE DURING CONVERSATION:

22. Cart -> reply -> in_conversation -> order fires -> status="suppressed"
23. After suppression: reply again -> action="no_active_sequence" (no more conversations)

PURCHASE ATTRIBUTION:

24. Log step 1 message, then order -> attribution_step=1
25. Log step 1 + step 2 messages, then order -> attribution_step=2
26. No messages logged, order fires -> attribution_step is None

REPLENISHMENT:

27. Order fires -> replenishment_scheduled=1 set on sequence
28. Order fires twice (same phone) -> second call sees replenishment_scheduled=1, no duplicate job

HOT LEAD IS NOT A PURCHASE:

29. Reply "how do i pay" -> action contains "hot_lead_alert"
30. After hot lead reply: sequence still active (status="in_conversation", not "suppressed")
31. Order must come in separately to suppress

MULTI-BRAND ISOLATION:

32. Brand A cart for phone X -> sequence active
    Brand B order for phone X -> Brand A sequence suppressed (suppress_by_phone is phone-wide)
    Document this as known behavior with a comment in the test.
33. Brand A order -> only Brand A CRM event fired (verify push_crm_event called with brand_a)

SHOPIFY ORDER WITH BILLING ADDRESS PHONE:

34. Order payload has no "customer.phone" but has "billing_address.phone" ->
    phone extracted correctly -> sequence suppressed

LEARNING OUTCOME ON PURCHASE:

35. Purchase -> strategy_outcomes table has outcome="purchase" row for correct brand
36. Purchase -> profile.what_worked updated

SUPPRESS IDEMPOTENCY:

37. Two separate cart sequences for same phone (different idempotency keys) ->
    order fires -> suppressed_sequences=2 (both suppressed)
38. Call suppress_by_phone again for already-suppressed phone -> returns 0

ADMIN CANCEL:

39. Admin POST /admin/brand_a/sequences/{id}/cancel -> status="suppressed", jobs cancelled
40. Admin POST /admin/phones/{phone}/suppress -> suppress_by_phone called, sequences suppressed

After writing the file run:
  .venv/Scripts/python.exe -m pytest tests/test_purchase_detection.py -v --tb=short

All tests must pass.
```

---

## Phase 8 — Full Brain E2E Tests

**What this covers:**
Complete stitched flows from intake webhook through strategy, scheduler steps, customer
replies, and final outcomes. Uses `mock_scheduler.fire(job_id)` to manually trigger
scheduled jobs. Covers all five outcome paths: expire, purchase after reply, opt-out
mid-sequence, handoff, and voice no-answer escalation.
~20 tests in `tests/test_full_brain_e2e.py`.

**Paste this prompt:**

```
We are in d:\D2c. Read tests/conftest.py, app/scheduler.py (_send_followup_job and
_expire_check_job), and app/main.py before writing any code.

Create tests/test_full_brain_e2e.py with 20 tests.
Use client, mock_scheduler, brand_loader fixtures.

Helpers at top of file:
  HEADERS = {"X-D2C-Api-Key": "test-key-123"}
  def _p(n): return f"+9199000{n:05d}"

  def _cart(client, phone=None, brand="brand_a"):
      phone = phone or _p(1)
      r = client.post(f"/webhooks/{brand}/shopify/cart-abandoned", headers=HEADERS, json={
          "customer": {"first_name": "Priya", "phone": phone, "email": "p@t.com"},
          "line_items": [{"title": "DHT Blocker", "quantity": 1, "price": "1299.00"}],
          "total_price": "1299.00", "currency": "INR",
      })
      assert r.status_code == 200
      return r

  def _order(client, phone, brand="brand_a"):
      return client.post(f"/webhooks/{brand}/shopify/order-created", headers=HEADERS, json={
          "customer": {"phone": phone}, "total_price": "1299.00",
          "line_items": [{"title": "DHT Blocker"}], "currency": "INR",
      })

  def _reply(client, phone, text, brand="brand_a"):
      return client.post(f"/webhooks/{brand}/whatsapp/message-received",
                         json={"waId": phone.lstrip("+"), "text": text})

  def _seq_id_from_cart(r):
      import app.db as db
      return db.get_sequence_by_phone(
          r.json().get("phone") or
          r.request.content.decode() # fallback
      )["id"] if r.status_code == 200 else None

  # Better helper:
  def _get_seq(phone):
      import app.db as db
      rows = db._conn().__enter__()  # don't do this — instead:
      # Just use: db.get_sequence_by_phone(phone) for active, or query directly

Use db.get_sequence_by_phone(phone) and db.get_sequence(sid) for state checks.

FLOW A — No reply, sequence expires:

1.  Cart -> 5 jobs scheduled in mock_scheduler (steps 1-4 + expire job)
2.  Fire step 1 ("seq_X_step_1") -> mock_whatsapp has 1 sent item
3.  Fire step 2 -> mock_whatsapp has 2 sent items
4.  Fire step 3 -> 3 sent items
5.  Fire expire job ("seq_X_expire") -> sequence status="expired"
6.  After expire: strategy_outcomes has outcome="expired" row

FLOW B — Reply after step 1, then purchase:

7.  Cart -> fire step 1 -> customer replies -> status="in_conversation"
8.  Fire step 2 while in_conversation -> Gate 3 blocks send (mock_whatsapp count unchanged)
9.  Order fires -> status="suppressed", step jobs gone from mock_scheduler
10. strategy_outcomes has outcome="purchase" row

FLOW C — Opt-out mid-sequence:

11. Cart -> fire step 1 -> customer sends "band karo" -> status="suppressed", blacklisted
12. Step 2 and step 3 jobs gone from mock_scheduler after opt-out
13. strategy_outcomes has outcome="opted_out" row
14. profile.what_didnt_work is not None

FLOW D — Handoff after conversation:

15. Cart -> customer replies -> sends "I want a refund" -> status="handed_off", jobs cancelled
16. Fire step 2 after handed_off -> Gate 3 blocks (nothing sent)
17. mock_groq was called for handoff brief generation
    (check mock_groq.calls count increased after handoff)

FLOW E — Voice → no answer × 3 → WhatsApp fallback:

18. Cart -> fire step 4 ("seq_X_step_4") -> mock_voice.calls has 1 item (voice call initiated)
19. call_ended webhook fires with dial_no_answer (attempt 1) ->
    retry job added to mock_scheduler (job id starts with "voice_retry_")
20. Simulate exhaust: call handle_call_ended with dial_no_answer 2 more times
    (increment_voice_call_attempts brings total to 3) ->
    action="no_answer_whatsapp_sent", mock_whatsapp has fallback message

After writing the file run:
  .venv/Scripts/python.exe -m pytest tests/test_full_brain_e2e.py -v --tb=short

All tests must pass. Then run the complete suite:
  .venv/Scripts/python.exe -m pytest -q

Report the total test count. Target: 750+ tests passing.
```

---

## After All Phases Complete

Run this to get the full picture:

```bash
# Full suite
.venv/Scripts/python.exe -m pytest -q

# Coverage by file
.venv/Scripts/python.exe -m pytest -v --tb=short 2>&1 | grep "PASSED\|FAILED\|ERROR" | wc -l

# Just the new brain tests
.venv/Scripts/python.exe -m pytest tests/test_brain_*.py tests/test_purchase_detection.py tests/test_full_brain_e2e.py -v
```

---

## Quick Reference — What Each Test File Owns

| File | What it tests | ~Tests |
|---|---|---|
| `test_brain_strategist_deep.py` | 8 strategy types, LLM/rules/data-driven paths, instruction generation | 35 |
| `test_brain_message_generator.py` | All 4 steps, guardrails, retry loop, voice script | 25 |
| `test_brain_conversation_flow.py` | Signal detection, state machine, history, language switch | 30 |
| `test_brain_voice_flow.py` | All 9 disconnection reasons, transcript signals, retry job | 30 |
| `test_brain_learning_loop.py` | Outcome recording, profile updates, segment learning | 25 |
| `test_purchase_detection.py` | Purchase cutoff, attribution, opt-out, replenishment | 40 |
| `test_full_brain_e2e.py` | Stitched flows: expire, buy, opt-out, handoff, voice escalation | 20 |
| **Total new** | | **~205** |
| **Existing suite** | | **545** |
| **Grand total** | | **~750** |

---

## Key Insight — How Purchase Is Detected

The system **never knows from a chat message alone** that a customer bought.

```
Customer buys on Shopify
    → POST /webhooks/{brand_id}/shopify/order-created
    → suppress_by_phone(phone)     sets status = "suppressed" + attribution_step
    → cancel_sequence(seq_id)      removes pending APScheduler jobs  ← Phase 1 fix
    → record_sequence_outcome()    learning layer records "purchase"
    → update_profile_from_purchase() increments purchase_count, adds to product_history
    → _trigger_replenishment()     schedules D+45 re-engagement

Hot lead signal in chat ("how do I pay")
    → email alert to brand
    → sequence keeps running (NOT suppressed)
    → only confirmed by the order webhook above
```
