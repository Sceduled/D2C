"""
FastAPI server — D2C Agentic Recovery Platform

Webhooks:
  POST /webhooks/shopify/cart-abandoned
  POST /webhooks/shopify/order-created
  POST /webhooks/quiz-completed
  POST /webhooks/woocommerce/cart-abandoned
  POST /webhooks/woocommerce/order-created
  POST /webhooks/whatsapp/opted-out
  POST /webhooks/whatsapp/message-received   <- conversation engine
  POST /webhooks/consent                     <- record marketing consent
  POST /webhooks/bolna/call-status           <- Bolna call events

Analytics:
  GET  /dashboard
  GET  /api/analytics
  GET  /api/analytics/export.csv

Admin (requires X-Admin-Key header):
  GET  /admin/sequences
  POST /admin/sequences/{sequence_id}/cancel
  POST /admin/phones/{phone}/suppress

Utility:
  GET  /health
"""

import csv
import dataclasses
import hashlib
import hmac
import base64
import io
import json
import random
from pathlib import Path

import sentry_sdk
from contextlib import asynccontextmanager
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from app.auth import require_brand_key
from app.brand_loader import load_brand
from app.config import settings
from app.conversation_agent import (
    generate_reply, generate_conversation_brief,
    is_opt_out, needs_handoff, is_hot_lead, detect_language,
)
from app.dashboard import get_metrics, get_sequences_for_export
from app.db import (
    add_conversation_msg, add_to_blacklist,
    create_sequence, get_conversation_history, get_sequence_by_phone,
    get_sequence_by_idempotency_key, get_active_sequence_ids_by_phone,
    init_db, log_message, set_sequence_status, suppress_by_phone,
    set_preferred_send_hour, add_retry_item, get_retry_queue_summary,
    upsert_customer_profile, get_customer_profile,
    save_strategy_to_sequence, get_strategy_from_sequence,
    record_consent, has_consent, revoke_consent,
    log_handoff, log_hot_lead_signal,
    get_quiz_answers_by_phone, get_active_quiz_sequence_id_by_phone,
)
from app.guardrails import validate
from app.intent_parser import (
    IntentSignal,
    parse_quiz_completed,
    parse_shopify_cart_abandoned,
    parse_woocommerce_cart_abandoned,
    parse_woocommerce_order_created,
)
from app.message_generator import generate_recovery_message
from app.scheduler import schedule_sequence, start as start_scheduler, stop as stop_scheduler
from app.crm.dispatcher import push_crm_event
from app.whatsapp_sender import send_whatsapp, send_whatsapp_template
from app.strategist import build_strategy
from app.customer_profile import (
    build_ghost_profile, update_profile_from_reply,
    update_profile_from_purchase, note_what_worked,
)
from app.learning import record_sequence_outcome

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))

# ---------------------------------------------------------------------------
# Rate limiter — in-memory per-IP; gated on settings.rate_limit_enabled
# ---------------------------------------------------------------------------

def _rate_key(request: Request) -> str:
    """Key function: use real IP when limiting is on, fixed string when off."""
    if not settings.rate_limit_enabled:
        return "disabled"
    return get_remote_address(request)


limiter = Limiter(key_func=_rate_key)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Sentry — initialise only when a DSN is configured
    if settings.sentry_dsn:
        sentry_sdk.init(
            dsn=settings.sentry_dsn,
            traces_sample_rate=0.1,
            environment="production" if settings.send_live else "development",
        )
    init_db()
    start_scheduler()
    yield
    stop_scheduler()


from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(title="D2C Agentic Recovery Platform", lifespan=lifespan)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

from app.admin import router as admin_ui_router
from app.admin_api import router as admin_api_router
app.include_router(admin_ui_router)
app.include_router(admin_api_router)


# ---------------------------------------------------------------------------
# Admin auth dependency
# ---------------------------------------------------------------------------

def require_admin_key(x_admin_key: str | None = Header(default=None)) -> None:
    if not settings.admin_api_key:
        raise HTTPException(status_code=503, detail="Admin API not configured")
    if x_admin_key != settings.admin_api_key:
        raise HTTPException(status_code=401, detail="Invalid or missing X-Admin-Key")


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _verify_shopify_hmac(raw_body: bytes, header_hmac: str | None) -> None:
    if not settings.shopify_webhook_secret:
        return
    if not header_hmac:
        raise HTTPException(status_code=401, detail="Missing HMAC header")
    digest = hmac.new(
        settings.shopify_webhook_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).digest()
    expected = base64.b64encode(digest).decode("utf-8")
    if not hmac.compare_digest(expected, header_hmac):
        raise HTTPException(status_code=401, detail="Invalid HMAC")


def _make_idempotency_key(brand_id: str, phone: str | None,
                           intent_event: str, intent: IntentSignal) -> str:
    """Deterministic key: same customer + same event + same cart → same key."""
    cart_hash = hashlib.md5(
        json.dumps(sorted(
            [(i.get("title", ""), i.get("quantity", 1)) for i in (intent.cart_items or [])],
            key=lambda x: x[0],
        )).encode()
    ).hexdigest()[:8]
    raw = f"{brand_id}|{phone or ''}|{intent_event}|{cart_hash}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def _pick_variant(brand: dict) -> str:
    """A/B test variant assignment. Auto-shifts weights toward winning variant when enough data exists."""
    ab = brand.get("ab_test", {})
    if not ab.get("enabled"):
        return "control"
    variants = ab.get("variants", ["control", "variant_a"])

    # Dynamic weights: use real conversion rates once each variant has >= 10 sequences
    brand_id = brand.get("brand_id", "")
    if brand_id:
        from app.db import get_ab_variant_scores
        scores = get_ab_variant_scores(brand_id)
        if len(scores) >= len(variants):
            score_map = {s["variant"]: max(s["conversion_rate"], 0.005) for s in scores}
            dynamic_weights = [score_map.get(v, 0.005) for v in variants]
            return random.choices(variants, weights=dynamic_weights, k=1)[0]

    # Fall back to configured static weights
    weights = ab.get("weights", [1] * len(variants))
    return random.choices(variants, weights=weights, k=1)[0]


def _intake(intent: IntentSignal) -> dict:
    """Generate initial message, send, create sequence, schedule follow-ups."""
    brand = load_brand()
    brand_id = brand["brand_id"]

    # Consent gate — block outreach if brand requires explicit consent and none is recorded
    phone = intent.customer_phone or ""
    if brand.get("consent_required") and phone:
        if not has_consent(phone, brand_id):
            return {
                "intent_event": intent.event_type,
                "sequence_id": None,
                "send_result": {"status": "blocked_no_consent"},
            }

    # Quiz enrichment — if cart event and customer previously filled a quiz, merge their
    # answers in so every downstream system (message gen, strategist, profile) uses them.
    # Suppress the quiz sequence if still running — one sequence is enough.
    if intent.event_type == "cart_abandoned" and phone and not intent.quiz_answers:
        prior_answers = get_quiz_answers_by_phone(phone)
        if prior_answers:
            intent.quiz_answers = prior_answers
            quiz_seq_id = get_active_quiz_sequence_id_by_phone(phone)
            if quiz_seq_id:
                set_sequence_status(quiz_seq_id, "suppressed")
                from app.scheduler import cancel_sequence as _cancel_quiz
                _cancel_quiz(quiz_seq_id)

    # Idempotency guard — prevent duplicate sequences from duplicate webhooks
    idem_key = _make_idempotency_key(brand_id, intent.customer_phone, intent.event_type, intent)
    existing = get_sequence_by_idempotency_key(idem_key)
    if existing:
        return {
            "intent_event": intent.event_type,
            "sequence_id": existing["id"],
            "send_result": {"status": "deduplicated"},
        }

    variant = _pick_variant(brand)

    # Build / retrieve customer profile + ghost signals
    if phone:
        upsert_customer_profile(phone, brand_id)
    profile = get_customer_profile(phone, brand_id) or {}
    profile["ghost"] = build_ghost_profile(intent)

    # AI Strategist — decides approach before any word is written
    strategy = build_strategy(intent, profile, brand)

    message = generate_recovery_message(intent, brand, variant=variant, strategy=strategy)

    # Step 0: use a Meta-approved template if configured (WhatsApp policy requires
    # templates for first-contact outbound; free-form only after customer replies).
    template_cfg = brand.get("whatsapp_templates", {}).get("step_0")
    if template_cfg:
        result = send_whatsapp_template(
            intent.customer_phone,
            template_cfg["campaign_name"],
            [intent.customer_name or "there", message],
            intent.event_type,
        )
    else:
        result = send_whatsapp(intent.customer_phone, message, intent.event_type)

    # Queue for retry if initial send failed
    if result.get("status") == "error":
        add_retry_item(
            None, 0, "whatsapp",
            intent.customer_phone or "", message,
            result.get("error", "unknown"),
        )

    seq_id = create_sequence(
        brand_id, intent.customer_phone, intent.customer_name,
        intent.event_type, dataclasses.asdict(intent),
        idempotency_key=idem_key,
        variant=variant,
    )
    save_strategy_to_sequence(seq_id, strategy)
    log_message(seq_id, 0, message, result["status"])
    # Store initial message in conversations so AI chat agent has full context
    add_conversation_msg(seq_id, "assistant", f"[step 0] {message}")

    # Increment customer session count
    from app.db import increment_customer_sessions
    if phone:
        increment_customer_sessions(phone, brand_id)

    schedule_sequence(seq_id, brand_id)
    push_crm_event(brand, "sequence_started", {
        "phone":        intent.customer_phone,
        "name":         intent.customer_name,
        "email":        getattr(intent, "customer_email", None),
        "brand_id":     brand_id,
        "brand_name":   brand.get("brand_name"),
        "cart_value":   getattr(intent, "cart_value", None),
        "currency":     getattr(intent, "currency", "INR"),
        "intent_event": intent.event_type,
        "sequence_id":  seq_id,
        "variant":      variant,
    })
    return {"intent_event": intent.event_type, "sequence_id": seq_id, "send_result": result}


def _notify_handoff(brand: dict, seq: dict, trigger_message: str,
                    conversation_brief: str = "") -> None:
    """Email the brand's support team when a conversation needs human attention."""
    handoff_email = brand.get("human_handoff_email")
    if not handoff_email or not settings.sendgrid_api_key:
        return
    try:
        import sendgrid
        from sendgrid.helpers.mail import Mail
        sg = sendgrid.SendGridAPIClient(api_key=settings.sendgrid_api_key)
        body = (
            f"Customer {seq.get('name') or seq.get('phone')} needs human support.\n\n"
            f"Trigger message: {trigger_message}\n"
            f"Sequence ID: {seq['id']} | Phone: {seq.get('phone')}\n\n"
        )
        if conversation_brief:
            body += f"── AI CONVERSATION BRIEF ──\n{conversation_brief}\n"
        sg.send(Mail(
            from_email=settings.sendgrid_from_email,
            to_emails=handoff_email,
            subject=f"[D2C Agent] Customer handoff — {brand.get('brand_name', '')}",
            plain_text_content=body,
        ))
    except Exception:
        pass


def _notify_hot_lead(brand: dict, seq: dict, customer_message: str) -> None:
    """Alert brand immediately when a customer shows a buying intent signal."""
    handoff_email = brand.get("human_handoff_email")
    if not handoff_email or not settings.sendgrid_api_key:
        return
    try:
        import sendgrid
        from sendgrid.helpers.mail import Mail
        sg = sendgrid.SendGridAPIClient(api_key=settings.sendgrid_api_key)
        body = (
            f"🔥 HOT LEAD — buying signal detected\n\n"
            f"Customer: {seq.get('name') or seq.get('phone')}\n"
            f"Phone: {seq.get('phone')}\n"
            f"Sequence ID: {seq['id']}\n\n"
            f"Their message: \"{customer_message}\"\n\n"
            f"They're ready to buy. Consider reaching out directly."
        )
        sg.send(Mail(
            from_email=settings.sendgrid_from_email,
            to_emails=handoff_email,
            subject=f"[D2C Agent] 🔥 Hot lead — {brand.get('brand_name', '')}",
            plain_text_content=body,
        ))
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Utility
# ---------------------------------------------------------------------------

@app.get("/health")
async def health():
    """Deep health check — pings all critical integrations."""
    import httpx
    results = {"status": "ok", "send_live": settings.send_live, "checks": {}}

    # SQLite
    try:
        from app.db import DB_PATH
        if DB_PATH.exists():
            results["checks"]["sqlite"] = "ok"
        else:
            results["checks"]["sqlite"] = "db_not_found"
    except Exception as e:
        results["checks"]["sqlite"] = f"error: {e}"

    # LLM provider
    try:
        from app.llm import _active_provider
        results["checks"]["llm"] = _active_provider()
    except Exception as e:
        results["checks"]["llm"] = f"error: {str(e)[:60]}"

    # AiSensy
    try:
        r = httpx.get("https://apis.aisensy.com/", timeout=5)
        results["checks"]["aisensy"] = "ok" if r.status_code < 500 else f"http_{r.status_code}"
    except Exception as e:
        results["checks"]["aisensy"] = f"error: {str(e)[:60]}"

    # Bolna AI
    try:
        r = httpx.get("https://api.bolna.ai/", timeout=5)
        results["checks"]["bolna"] = "ok" if r.status_code < 500 else f"http_{r.status_code}"
    except Exception as e:
        results["checks"]["bolna"] = f"error: {str(e)[:60]}"

    # SendGrid
    if settings.sendgrid_api_key:
        try:
            r = httpx.get(
                "https://api.sendgrid.com/v3/scopes",
                headers={"Authorization": f"Bearer {settings.sendgrid_api_key}"},
                timeout=5,
            )
            results["checks"]["sendgrid"] = "ok" if r.status_code == 200 else f"http_{r.status_code}"
        except Exception as e:
            results["checks"]["sendgrid"] = f"error: {str(e)[:60]}"

    # Retry queue summary
    rq = get_retry_queue_summary()
    results["retry_queue"] = {"pending": rq["pending"], "dead": rq["dead"]}

    # Overall status
    failed = [k for k, v in results["checks"].items() if not str(v).startswith("ok")]
    if failed:
        results["status"] = "degraded"
        results["degraded_services"] = failed

    return results


# ---------------------------------------------------------------------------
# Analytics dashboard
# ---------------------------------------------------------------------------

@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request):
    return templates.TemplateResponse(
        "dashboard.html", {"request": request, "brand_id": settings.brand_id}
    )


@app.get("/api/analytics")
async def analytics():
    return get_metrics()


@app.get("/api/analytics/export.csv")
async def export_csv():
    rows = get_sequences_for_export()
    output = io.StringIO()
    fields = ["id", "name", "phone", "event", "status", "variant",
              "attribution_step", "cart_value", "currency", "created_at"]
    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)
    return StreamingResponse(
        io.BytesIO(output.getvalue().encode("utf-8")),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={settings.brand_id}_sequences.csv"},
    )


@app.get("/api/retry-queue")
async def retry_queue_api():
    return get_retry_queue_summary()


# ---------------------------------------------------------------------------
# Voice / Bolna AI
# ---------------------------------------------------------------------------

@app.post("/webhooks/bolna/call-status")
async def bolna_call_status(request: Request):
    """
    Bolna sends one webhook per status transition for every call.

    Terminal statuses we act on:
      completed   → transcript processing, signal detection, profile update
      no-answer   → retry call or WhatsApp fallback
      busy        → retry call or WhatsApp fallback
      failed / canceled / stopped / balance-low → mark failed

    Intermediate statuses (queued, initiated, ringing, in-progress,
    call-disconnected) are acknowledged without action.
    """
    from app.voice_handler import handle_bolna_event

    payload = await request.json()
    result = handle_bolna_event(payload)
    return result


# ---------------------------------------------------------------------------
# WhatsApp — opt-out + conversation engine  (Phase 6)
# ---------------------------------------------------------------------------

@app.post("/webhooks/whatsapp/opted-out")
@limiter.limit("60/minute")
async def whatsapp_opted_out(request: Request):
    payload = await request.json()
    phone = payload.get("phone") or payload.get("destination") or payload.get("from")
    suppressed = 0
    if phone:
        brand = load_brand()
        seq = get_sequence_by_phone(phone)
        raw_message = payload.get("message") or payload.get("text")
        add_to_blacklist(phone, "opted_out",
                         sequence_id=seq["id"] if seq else None,
                         raw_message=raw_message)
        suppress_by_phone(phone)
        if seq:
            from app.scheduler import cancel_sequence as _cancel_seq
            _cancel_seq(seq["id"])
        revoke_consent(phone, brand["brand_id"])
        if seq:
            record_sequence_outcome(seq["id"], "opted_out")
        suppressed = 1
        push_crm_event(brand, "contact_opted_out", {
            "phone": phone, "brand_id": brand["brand_id"],
            "brand_name": brand.get("brand_name"),
        })
    return {"blacklisted": bool(phone), "suppressed_sequences": suppressed}


@app.post("/webhooks/whatsapp/message-received")
@limiter.limit("120/minute")
async def whatsapp_message_received(request: Request):
    """
    Inbound WhatsApp message — supports AiSensy and Wati payload formats.
    Handles: opt-out | handoff | hot lead alert | language switch | AI reply.
    """
    payload = await request.json()
    # AiSensy: "phone" / "from" / "destination"
    # Wati:    "waId" (plain digits, no +)
    raw_phone = (
        payload.get("phone") or payload.get("from") or payload.get("destination")
        or payload.get("waId")
    )
    phone = f"+{raw_phone.lstrip('+')}" if raw_phone else None
    text  = (payload.get("message") or payload.get("text") or "").strip()

    if not phone or not text:
        return {"action": "ignored", "reason": "missing phone or text"}

    # 1 — Opt-out
    if is_opt_out(text):
        _opt_seq = get_sequence_by_phone(phone)
        add_to_blacklist(phone, "stop_keyword",
                         sequence_id=_opt_seq["id"] if _opt_seq else None,
                         raw_message=text)
        suppress_by_phone(phone)
        if _opt_seq:
            from app.scheduler import cancel_sequence as _cancel_seq
            _cancel_seq(_opt_seq["id"])
        send_whatsapp(
            phone,
            "You've been unsubscribed. You won't receive further messages. "
            "Reply START if you'd like to hear from us again.",
            "opt_out_confirm",
        )
        return {"action": "opted_out", "phone": phone}

    # 2 — Human handoff trigger
    if needs_handoff(text):
        brand = load_brand()
        seq = get_sequence_by_phone(phone)
        if seq:
            set_sequence_status(seq["id"], "handed_off")
            from app.scheduler import cancel_sequence as _cancel
            _cancel(seq["id"])

            history = get_conversation_history(seq["id"], limit=20)
            brief = generate_conversation_brief(
                history, brand, seq.get("name"), trigger_message=text,
            )

            _notify_handoff(brand, seq, text, conversation_brief=brief)
            log_handoff(seq["id"], text, brief)
            push_crm_event(brand, "sequence_handed_off", {
                "phone": phone, "brand_id": brand["brand_id"],
                "brand_name": brand.get("brand_name"),
                "sequence_id": seq["id"],
                "trigger_message": text,
                "conversation_brief": brief,
            })
        send_whatsapp(
            phone,
            "I'm connecting you with our team right away. Someone will reach out to you shortly.",
            "handoff_confirm",
        )
        return {"action": "handed_off", "phone": phone}

    # 3 — Normal reply → agentic conversation loop
    seq = get_sequence_by_phone(phone)
    if not seq:
        return {"action": "no_active_sequence", "phone": phone}

    brand = load_brand()
    brand_id = brand["brand_id"]
    set_sequence_status(seq["id"], "in_conversation")
    add_conversation_msg(seq["id"], "customer", text)

    from datetime import datetime, timezone
    reply_hour = datetime.now(timezone.utc).hour
    set_preferred_send_hour(seq["id"], reply_hour)

    detected_lang = detect_language(text)

    history       = get_conversation_history(seq["id"])
    intent_dict   = json.loads(seq["intent_json"])
    customer_name = intent_dict.get("customer_name")

    seq_strategy    = get_strategy_from_sequence(seq["id"])
    cust_profile    = get_customer_profile(phone, brand_id) or {}

    update_profile_from_reply(phone, brand_id, text)

    # #6 — Sentiment trajectory: 3 consecutive negatives → proactive handoff
    _fresh_profile = get_customer_profile(phone, brand_id) or {}
    _sentiment_log = _fresh_profile.get("sentiment_log", [])
    if (len(_sentiment_log) >= 3
            and all(s == "negative" for s in _sentiment_log[-3:])
            and seq.get("status") not in ("handed_off", "suppressed")):
        set_sequence_status(seq["id"], "handed_off")
        from app.scheduler import cancel_sequence as _cancel_sent
        _cancel_sent(seq["id"])
        _auto_history = get_conversation_history(seq["id"], limit=20)
        _auto_brief = generate_conversation_brief(_auto_history, brand, seq.get("name"), text)
        log_handoff(seq["id"], f"[auto-sentiment] {text}", _auto_brief)
        _notify_handoff(brand, seq, text, conversation_brief=_auto_brief)
        send_whatsapp(
            phone,
            "I can tell I haven't been as helpful as you needed. "
            "Let me connect you with one of our team directly — they'll sort this out properly.",
            "sentiment_handoff",
        )
        return {"action": "sentiment_handoff", "phone": phone, "reason": "3_consecutive_negatives"}

    # #7 — Strategy refresh: re-evaluate at 3rd customer reply when profile is richer
    _customer_turns = sum(1 for h in history if h["role"] == "customer")
    if _customer_turns == 3:
        _intent_obj = IntentSignal(**intent_dict)
        _enriched   = {**cust_profile, "ghost": build_ghost_profile(_intent_obj)}
        _refreshed  = build_strategy(_intent_obj, _enriched, brand)
        if _refreshed.get("strategy_type") != (seq_strategy or {}).get("strategy_type"):
            save_strategy_to_sequence(seq["id"], _refreshed)
            seq_strategy = _refreshed
            print(f"[conversation] seq {seq['id']} strategy refreshed → {_refreshed.get('strategy_type')}")

    # Record engagement signal — customer is actively replying
    record_sequence_outcome(seq["id"], "engaged")

    advisor_name = brand.get("advisor_name")
    result = generate_reply(text, history, brand, customer_name,
                            detected_language=detected_lang,
                            strategy=seq_strategy,
                            customer_profile=cust_profile,
                            advisor_name=advisor_name)
    reply = result.message
    if result.stage:
        print(f"[conversation] seq {seq['id']} stage={result.stage} emotion={result.emotion}")

    # Guardrail: validate → retry once if needed
    ok, reason = validate(reply, brand)
    if not ok:
        retry_text = f"{text} [Note: avoid phrases like '{reason}']"
        result = generate_reply(retry_text, history, brand, customer_name,
                                detected_language=detected_lang,
                                strategy=seq_strategy,
                                customer_profile=cust_profile,
                                advisor_name=advisor_name)
        reply = result.message

    # Human-feel delay: simulate typing time before the reply lands
    if settings.send_live:
        import time
        time.sleep(random.uniform(3, 8))

    result = send_whatsapp(phone, reply, "conversation_reply")

    # Queue for retry if reply failed to send
    if result.get("status") == "error":
        add_retry_item(
            seq["id"], -1, "whatsapp", phone, reply,
            result.get("error", "unknown"),
        )

    add_conversation_msg(seq["id"], "assistant", reply)
    log_message(seq["id"], -1, reply, "sent", channel="whatsapp_reply")

    turns = len(get_conversation_history(seq["id"]))
    push_crm_event(brand, "conversation_reply", {
        "phone": phone, "brand_id": brand_id,
        "brand_name": brand.get("brand_name"),
        "sequence_id": seq["id"], "turns": turns,
        "detected_language": detected_lang,
    })

    # Hot lead alert — fire-and-forget email to brand
    if is_hot_lead(text):
        log_hot_lead_signal(seq["id"], text, "whatsapp")
        _notify_hot_lead(brand, seq, text)

    # Resume scheduled steps if max conversation turns reached
    max_turns = int(brand.get("max_conversation_turns", 10))
    if turns >= max_turns:
        set_sequence_status(seq["id"], "active")

    return {
        "action": "replied",
        "phone": phone,
        "turns": turns,
        "detected_language": detected_lang,
        "hot_lead": is_hot_lead(text),
    }


# ---------------------------------------------------------------------------
# Shopify webhooks
# ---------------------------------------------------------------------------

@app.post("/webhooks/shopify/cart-abandoned")
@limiter.limit("120/minute")
async def shopify_cart_abandoned(
    request: Request,
    x_shopify_hmac_sha256: str | None = Header(default=None),
    _auth: None = Depends(require_brand_key),
):
    raw = await request.body()
    _verify_shopify_hmac(raw, x_shopify_hmac_sha256)
    payload = await request.json()
    return _intake(parse_shopify_cart_abandoned(payload))


@app.post("/webhooks/shopify/order-created")
@limiter.limit("120/minute")
async def shopify_order_created(
    request: Request,
    x_shopify_hmac_sha256: str | None = Header(default=None),
    _auth: None = Depends(require_brand_key),
):
    raw = await request.body()
    _verify_shopify_hmac(raw, x_shopify_hmac_sha256)
    payload = await request.json()
    brand = load_brand()
    brand_id = brand["brand_id"]
    customer = payload.get("customer") or {}
    phone = customer.get("phone") or payload.get("billing_address", {}).get("phone")
    if phone:
        seq = get_sequence_by_phone(phone)
        if seq:
            record_sequence_outcome(seq["id"], "purchase")
    _seq_ids = get_active_sequence_ids_by_phone(phone) if phone else []
    suppressed = suppress_by_phone(phone) if phone else 0
    from app.scheduler import cancel_sequence as _cancel_seq
    for _sid in _seq_ids:
        _cancel_seq(_sid)
    if phone and suppressed:
        push_crm_event(brand, "sequence_recovered", {
            "phone": phone, "brand_id": brand_id,
            "brand_name": brand.get("brand_name"),
            "cart_value": float(payload.get("total_price") or 0),
            "currency": payload.get("currency", "INR"),
            "intent_event": "shopify_order_created",
        })
        cart_val = float(payload.get("total_price") or 0)
        line_items = payload.get("line_items") or []
        cart_items = [{"title": li.get("title", "")} for li in line_items]
        update_profile_from_purchase(phone, brand_id, cart_val, cart_items)
        _note_converting_sequence(phone, brand_id)
        _trigger_replenishment(phone, brand_id, brand)
    return {"suppressed_sequences": suppressed, "phone": phone}


# ---------------------------------------------------------------------------
# Quiz webhook
# ---------------------------------------------------------------------------

@app.post("/webhooks/quiz-completed")
@limiter.limit("60/minute")
async def quiz_completed(
    request: Request,
    _auth: None = Depends(require_brand_key),
):
    payload = await request.json()
    intent = parse_quiz_completed(payload)
    if intent.customer_phone:
        record_consent(intent.customer_phone, settings.brand_id, "quiz_submit")
    return _intake(intent)


# ---------------------------------------------------------------------------
# WooCommerce webhooks
# ---------------------------------------------------------------------------

@app.post("/webhooks/woocommerce/cart-abandoned")
@limiter.limit("120/minute")
async def woocommerce_cart_abandoned(
    request: Request,
    _auth: None = Depends(require_brand_key),
):
    payload = await request.json()
    return _intake(parse_woocommerce_cart_abandoned(payload))


@app.post("/webhooks/woocommerce/order-created")
@limiter.limit("120/minute")
async def woocommerce_order_created(
    request: Request,
    _auth: None = Depends(require_brand_key),
):
    payload = await request.json()
    brand = load_brand()
    brand_id = brand["brand_id"]
    phone = parse_woocommerce_order_created(payload)
    if phone:
        seq = get_sequence_by_phone(phone)
        if seq:
            record_sequence_outcome(seq["id"], "purchase")
    _seq_ids = get_active_sequence_ids_by_phone(phone) if phone else []
    suppressed = suppress_by_phone(phone) if phone else 0
    from app.scheduler import cancel_sequence as _cancel_seq
    for _sid in _seq_ids:
        _cancel_seq(_sid)
    if phone and suppressed:
        push_crm_event(brand, "sequence_recovered", {
            "phone": phone, "brand_id": brand_id,
            "brand_name": brand.get("brand_name"),
            "cart_value": float(payload.get("total") or 0),
            "currency": payload.get("currency", "INR"),
            "intent_event": "woocommerce_order_created",
        })
        cart_val = float(payload.get("total") or 0)
        line_items = payload.get("line_items") or []
        cart_items = [{"title": li.get("name", "")} for li in line_items]
        update_profile_from_purchase(phone, brand_id, cart_val, cart_items)
        _note_converting_sequence(phone, brand_id)
        _trigger_replenishment(phone, brand_id, brand)
    return {"suppressed_sequences": suppressed, "phone": phone}


# ---------------------------------------------------------------------------
# Consent endpoint
# ---------------------------------------------------------------------------

@app.post("/webhooks/consent")
@limiter.limit("120/minute")
async def record_consent_webhook(
    request: Request,
    _auth: None = Depends(require_brand_key),
):
    payload = await request.json()
    phone = payload.get("phone")
    source = payload.get("source", "unknown")
    if not phone:
        raise HTTPException(status_code=422, detail="phone required")
    from app.phone import normalise
    phone = normalise(phone) or phone
    record_consent(phone, settings.brand_id, source)
    return {"consented": True, "phone": phone, "source": source}


# ---------------------------------------------------------------------------
# Admin endpoints (require X-Admin-Key header)
# ---------------------------------------------------------------------------

@app.get("/admin/sequences")
async def admin_list_sequences(
    status: str | None = None,
    limit: int = 50,
    _auth: None = Depends(require_admin_key),
):
    from app.db import DB_PATH
    import sqlite3
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    q = "SELECT id, phone, name, intent_event, status, variant, created_at FROM sequences WHERE brand_id=?"
    args: list = [settings.brand_id]
    if status:
        q += " AND status=?"
        args.append(status)
    q += " ORDER BY id DESC LIMIT ?"
    args.append(limit)
    rows = conn.execute(q, args).fetchall()
    conn.close()
    return {"sequences": [dict(r) for r in rows], "count": len(rows)}


@app.post("/admin/sequences/{sequence_id}/cancel")
async def admin_cancel_sequence(
    sequence_id: int,
    _auth: None = Depends(require_admin_key),
):
    from app.db import get_sequence, set_sequence_status
    from app.scheduler import cancel_sequence as _cancel
    seq = get_sequence(sequence_id)
    if not seq:
        raise HTTPException(status_code=404, detail="Sequence not found")
    set_sequence_status(sequence_id, "suppressed")
    _cancel(sequence_id)
    return {"cancelled": True, "sequence_id": sequence_id}


@app.post("/admin/phones/{phone}/suppress")
async def admin_suppress_phone(
    phone: str,
    _auth: None = Depends(require_admin_key),
):
    """Suppress all active sequences for a phone number across all brands."""
    suppressed = suppress_by_phone(phone)
    return {"suppressed_sequences": suppressed, "phone": phone}


# ---------------------------------------------------------------------------
# Replenishment trigger helper
# ---------------------------------------------------------------------------

def _note_converting_sequence(phone: str, brand_id: str) -> None:
    """After a purchase, note what worked on the most recent suppressed sequence."""
    try:
        from app.db import DB_PATH
        import sqlite3
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT id FROM sequences WHERE phone=? AND status='suppressed' ORDER BY id DESC LIMIT 1",
            (phone,),
        ).fetchone()
        conn.close()
        if row:
            note_what_worked(phone, brand_id, row["id"])
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Shopify historical sync (one-time at brand onboarding)
# ---------------------------------------------------------------------------

@app.post("/api/sync/shopify")
async def sync_shopify(
    request: Request,
    _auth: None = Depends(require_brand_key),
):
    """Pull all historical Shopify orders to pre-populate customer profiles."""
    from app.shopify_sync import sync_shopify_history
    payload = await request.json()
    shop_domain = payload.get("shop_domain")
    access_token = payload.get("access_token")
    if not shop_domain or not access_token:
        raise HTTPException(status_code=422, detail="shop_domain and access_token required")
    return sync_shopify_history(shop_domain, access_token, settings.brand_id)


def _trigger_replenishment(phone: str, brand_id: str, brand: dict) -> None:
    """Find the just-suppressed sequence and schedule a D+45 replenishment."""
    from app.db import DB_PATH
    import sqlite3
    delay_days = int(brand.get("replenishment_delay_days", 45))
    try:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT id, replenishment_scheduled FROM sequences "
            "WHERE phone = ? AND status = 'suppressed' "
            "ORDER BY id DESC LIMIT 1",
            (phone,),
        ).fetchone()
        conn.close()
        if row and not row["replenishment_scheduled"]:
            from app.replenishment import schedule_replenishment
            schedule_replenishment(row["id"], brand_id, delay_days=delay_days)
    except Exception as e:
        print(f"[replenishment] scheduling failed for {phone}: {e}")
