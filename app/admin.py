"""
Admin UI router — HTMX + Jinja2 + Tailwind CSS.
All routes require cookie-based session; login validates against settings.admin_api_key.

Routes:
  GET  /admin/ui/login
  POST /admin/ui/login
  GET  /admin/ui/logout
  GET  /admin/ui/dashboard
  GET  /admin/ui/sequences
  GET  /admin/ui/sequences/rows          (HTMX partial)
  POST /admin/ui/sequences/{id}/cancel   (HTMX action)
  GET  /admin/ui/customers
  GET  /admin/ui/customers/lookup        (HTMX partial)
  POST /admin/ui/phones/suppress         (HTMX action)
  POST /admin/ui/consent/record          (HTMX action)
  POST /admin/ui/consent/revoke          (HTMX action)
  GET  /admin/ui/queue
"""

from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Cookie, Form, Query, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app.config import settings
import app.db as db

router = APIRouter(prefix="/admin/ui")
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
templates.env.filters["urlencode"] = lambda s: quote(str(s or ""), safe="")

_SESSION_COOKIE = "d2c_admin_session"


def _ctx(request: Request, **kwargs) -> dict:
    """Base template context — always includes brand_name."""
    return {"request": request, "brand_name": settings.brand_name, **kwargs}


def _authed(session: str | None) -> bool:
    """Verify session cookie value matches admin_api_key."""
    return bool(settings.admin_api_key and session == settings.admin_api_key)


def _login_redirect() -> RedirectResponse:
    return RedirectResponse("/admin/ui/login", status_code=303)


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    if not settings.admin_api_key:
        return HTMLResponse("<h1>Admin not configured</h1>", status_code=503)
    return templates.TemplateResponse("admin/login.html", {"request": request, "error": None})


@router.post("/login")
async def login_submit(request: Request, key: str = Form(...)):
    if not settings.admin_api_key:
        return HTMLResponse("<h1>Admin not configured</h1>", status_code=503)
    if key != settings.admin_api_key:
        return templates.TemplateResponse(
            "admin/login.html",
            {"request": request, "error": "Invalid admin key"},
            status_code=401,
        )
    resp = RedirectResponse("/admin/ui/dashboard", status_code=303)
    resp.set_cookie(_SESSION_COOKIE, key, httponly=True, samesite="lax", max_age=86400 * 7)
    return resp


@router.get("/logout")
async def logout():
    resp = RedirectResponse("/admin/ui/login", status_code=303)
    resp.delete_cookie(_SESSION_COOKIE)
    return resp


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------

@router.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request,
                    d2c_admin_session: str | None = Cookie(default=None)):
    if not _authed(d2c_admin_session):
        return _login_redirect()
    stats = _get_dashboard_stats()
    return templates.TemplateResponse("admin/dashboard.html", _ctx(request, stats=stats))


def _get_dashboard_stats() -> dict:
    bid = settings.brand_id
    with db._conn() as conn:
        total = conn.execute("SELECT COUNT(*) FROM sequences WHERE brand_id=?", (bid,)).fetchone()[0]
        active = conn.execute("SELECT COUNT(*) FROM sequences WHERE brand_id=? AND status='active'", (bid,)).fetchone()[0]
        suppressed = conn.execute("SELECT COUNT(*) FROM sequences WHERE brand_id=? AND status='suppressed'", (bid,)).fetchone()[0]
        opted_out = conn.execute("SELECT COUNT(*) FROM sequences WHERE brand_id=? AND status='opted_out'", (bid,)).fetchone()[0]
        messages = conn.execute(
            "SELECT COUNT(*) FROM messages_sent m JOIN sequences s ON s.id=m.sequence_id WHERE s.brand_id=?", (bid,)
        ).fetchone()[0]
        consents = conn.execute("SELECT COUNT(*) FROM consents WHERE brand_id=?", (bid,)).fetchone()[0]

    retry = db.get_retry_queue_summary(bid)
    return {
        "total_sequences": total,
        "active": active,
        "suppressed": suppressed,
        "opted_out": opted_out,
        "messages_sent": messages,
        "consents": consents,
        "retry_pending": retry["pending"],
        "retry_dead": retry["dead"],
        "dead_items": retry["dead_items"],
    }


# ---------------------------------------------------------------------------
# Sequences
# ---------------------------------------------------------------------------

@router.get("/sequences", response_class=HTMLResponse)
async def sequences_page(request: Request,
                          d2c_admin_session: str | None = Cookie(default=None)):
    if not _authed(d2c_admin_session):
        return _login_redirect()
    filters = {"phone": "", "status": ""}
    sequences = _query_sequences(filters)
    return templates.TemplateResponse(
        "admin/sequences.html", _ctx(request, sequences=sequences, filters=filters),
    )


@router.get("/sequences/rows", response_class=HTMLResponse)
async def sequences_rows(request: Request,
                          phone: str = Query(""),
                          status: str = Query(""),
                          d2c_admin_session: str | None = Cookie(default=None)):
    if not _authed(d2c_admin_session):
        return HTMLResponse("", status_code=401)
    filters = {"phone": phone, "status": status}
    sequences = _query_sequences(filters)
    return templates.TemplateResponse(
        "admin/_seq_rows.html",
        {"request": request, "sequences": sequences},
    )


def _query_sequences(filters: dict) -> list[dict]:
    conditions = ["brand_id = ?"]
    params: list = [settings.brand_id]
    if filters.get("phone"):
        conditions.append("phone LIKE ?")
        params.append(f"%{filters['phone']}%")
    if filters.get("status"):
        conditions.append("status = ?")
        params.append(filters["status"])
    sql = f"SELECT * FROM sequences WHERE {' AND '.join(conditions)} ORDER BY id DESC LIMIT 200"
    with db._conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


@router.post("/sequences/{sequence_id}/cancel", response_class=HTMLResponse)
async def cancel_sequence_ui(request: Request, sequence_id: int,
                              d2c_admin_session: str | None = Cookie(default=None)):
    if not _authed(d2c_admin_session):
        return HTMLResponse("", status_code=401)
    seq = db.get_sequence(sequence_id)
    if not seq:
        return HTMLResponse("<tr><td colspan='8' class='px-6 py-3 text-rose-500'>Not found</td></tr>")
    db.set_sequence_status(sequence_id, "suppressed")
    from app.scheduler import cancel_sequence
    try:
        cancel_sequence(sequence_id)
    except Exception:
        pass
    seq["status"] = "suppressed"
    resp = templates.TemplateResponse("admin/_seq_rows.html",
                                       {"request": request, "sequences": [seq]})
    resp.headers["X-Toast"] = f"Sequence {sequence_id} cancelled"
    return resp


# ---------------------------------------------------------------------------
# Customers
# ---------------------------------------------------------------------------

@router.get("/customers", response_class=HTMLResponse)
async def customers_page(request: Request,
                          d2c_admin_session: str | None = Cookie(default=None)):
    if not _authed(d2c_admin_session):
        return _login_redirect()
    return templates.TemplateResponse("admin/customers.html", _ctx(request))


@router.get("/customers/lookup", response_class=HTMLResponse)
async def customer_lookup(request: Request,
                           phone: str = Query(""),
                           d2c_admin_session: str | None = Cookie(default=None)):
    if not _authed(d2c_admin_session):
        return HTMLResponse("", status_code=401)
    if not phone:
        return HTMLResponse("<p class='text-slate-400'>Phone number required.</p>")

    profile = db.get_customer_profile(phone, settings.brand_id)
    consent = db.has_consent(phone, settings.brand_id)
    blacklisted = db.is_blacklisted(phone)
    seq = db.get_sequence_by_phone(phone)

    rows = []
    if profile:
        rows = [
            ("Sessions", profile.get("total_sessions", 0)),
            ("Purchases", profile.get("purchase_count", 0)),
            ("Total Spent", f"₹{profile.get('total_spent', 0):.2f}"),
            ("Language Style", profile.get("language_style", "—")),
            ("Last Seen", (profile.get("last_seen_at") or "—")[:16]),
        ]

    html = f"""
    <div class='space-y-3 text-sm'>
      <div class='flex gap-3 flex-wrap'>
        <span class='px-2 py-0.5 rounded-full text-xs font-medium {"bg-emerald-100 text-emerald-700" if consent else "bg-slate-100 text-slate-500"}'>
          {"Consented" if consent else "No consent"}
        </span>
        <span class='px-2 py-0.5 rounded-full text-xs font-medium {"bg-rose-100 text-rose-700" if blacklisted else "bg-slate-100 text-slate-500"}'>
          {"Blacklisted" if blacklisted else "Not blacklisted"}
        </span>
        {"<span class='px-2 py-0.5 rounded-full text-xs font-medium bg-blue-100 text-blue-700'>Active sequence #" + str(seq["id"]) + "</span>" if seq else ""}
      </div>
      {"".join(f"<div class='flex justify-between border-b border-slate-50 pb-2'><span class='text-slate-400'>{k}</span><span class='font-medium'>{v}</span></div>" for k, v in rows) if rows else "<p class='text-slate-400'>No profile found</p>"}
    </div>
    """
    return HTMLResponse(html)


@router.post("/phones/suppress", response_class=HTMLResponse)
async def suppress_phone_ui(request: Request,
                             phone: str = Form(...),
                             d2c_admin_session: str | None = Cookie(default=None)):
    if not _authed(d2c_admin_session):
        return HTMLResponse("", status_code=401)
    count = db.suppress_by_phone(phone)
    db.add_to_blacklist(phone, "admin_suppressed")
    return HTMLResponse(
        f"<p class='text-emerald-600 text-sm font-medium'>Suppressed {count} sequence(s) and added to blacklist.</p>"
    )


@router.post("/consent/record", response_class=HTMLResponse)
async def consent_record_ui(phone: str = Form(...),
                             source: str = Form("manual_admin"),
                             d2c_admin_session: str | None = Cookie(default=None)):
    if not _authed(d2c_admin_session):
        return HTMLResponse("", status_code=401)
    db.record_consent(phone, settings.brand_id, source)
    return HTMLResponse(
        f"<p class='text-emerald-600 text-sm font-medium'>Consent recorded for {phone}.</p>"
    )


@router.post("/consent/revoke", response_class=HTMLResponse)
async def consent_revoke_ui(phone: str = Form(...),
                             d2c_admin_session: str | None = Cookie(default=None)):
    if not _authed(d2c_admin_session):
        return HTMLResponse("", status_code=401)
    db.revoke_consent(phone, settings.brand_id)
    return HTMLResponse(
        f"<p class='text-rose-600 text-sm font-medium'>Consent revoked for {phone}.</p>"
    )


# ---------------------------------------------------------------------------
# Conversations (Chat UI)
# ---------------------------------------------------------------------------

def _query_conversations(status: str = "") -> list[dict]:
    conditions = ["s.brand_id = ?"]
    params: list = [settings.brand_id]
    if status:
        conditions.append("s.status = ?")
        params.append(status)
    else:
        conditions.append("s.status IN ('in_conversation','handed_off','active','suppressed')")
    sql = f"""
        SELECT s.id, s.brand_id, s.phone, s.name, s.status, s.created_at,
               COUNT(c.id) AS turn_count,
               MAX(c.created_at) AS last_activity
        FROM sequences s
        LEFT JOIN conversations c ON c.sequence_id = s.id
        WHERE {' AND '.join(conditions)}
        GROUP BY s.id
        HAVING COUNT(c.id) > 0
        ORDER BY last_activity DESC
        LIMIT 100
    """
    with db._conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def _get_thread(sequence_id: int) -> dict:
    seq = db.get_sequence(sequence_id)
    if not seq:
        return {"seq": None, "timeline": [], "profile": None}
    with db._conn() as conn:
        # All automated outbound messages (steps 0-4, voice, admin replies)
        sent = conn.execute(
            """SELECT step, message, send_status, channel,
                      sent_at AS ts
               FROM messages_sent
               WHERE sequence_id=?
               ORDER BY sent_at ASC""",
            (sequence_id,),
        ).fetchall()
        # All conversational turns (customer replies + AI responses)
        convos = conn.execute(
            """SELECT role, message, created_at AS ts
               FROM conversations
               WHERE sequence_id=?
               ORDER BY id ASC""",
            (sequence_id,),
        ).fetchall()

    # Build a unified timeline
    timeline = []
    for r in sent:
        step = r["step"]
        channel = r["channel"] or "whatsapp"
        if step == -1:
            label = "Admin reply"
        elif step == 0:
            label = "Initial message"
        elif channel == "voice":
            label = f"Voice call (step {step})"
        else:
            label = f"Follow-up step {step}"
        timeline.append({
            "side": "agent",
            "role": "agent",
            "message": r["message"],
            "ts": r["ts"] or "",
            "label": label,
            "status": r["send_status"],
            "channel": channel,
        })
    for r in convos:
        timeline.append({
            "side": "customer" if r["role"] == "customer" else "agent",
            "role": r["role"],
            "message": r["message"],
            "ts": r["ts"] or "",
            "label": "Customer" if r["role"] == "customer" else "AI reply",
            "status": "sent",
            "channel": "whatsapp",
        })

    # Sort by timestamp; items without timestamps stay in original order
    timeline.sort(key=lambda x: x["ts"] or "")

    # Load customer profile for the sidebar (db already parses JSON list fields)
    profile = None
    if seq.get("phone"):
        profile = db.get_customer_profile(seq["phone"], seq["brand_id"])

    return {"seq": dict(seq), "timeline": timeline, "profile": profile}


@router.get("/conversations", response_class=HTMLResponse)
async def conversations_page(
    request: Request,
    status: str = Query(""),
    seq_id: int | None = Query(default=None),
    d2c_admin_session: str | None = Cookie(default=None),
):
    if not _authed(d2c_admin_session):
        return _login_redirect()
    convos = _query_conversations(status)
    thread = _get_thread(seq_id) if seq_id else {"seq": None, "messages": [], "step0": None}
    return templates.TemplateResponse(
        "admin/conversations.html",
        _ctx(request, convos=convos, thread=thread,
             filters={"status": status}, active_seq_id=seq_id),
    )


@router.get("/conversations/{sequence_id}/thread", response_class=HTMLResponse)
async def conversation_thread(
    request: Request,
    sequence_id: int,
    d2c_admin_session: str | None = Cookie(default=None),
):
    if not _authed(d2c_admin_session):
        return HTMLResponse("", status_code=401)
    thread = _get_thread(sequence_id)
    return templates.TemplateResponse(
        "admin/_conversation_thread.html",
        {"request": request, "thread": thread, "seq_id": sequence_id},
    )


@router.post("/conversations/{sequence_id}/reply", response_class=HTMLResponse)
async def conversation_reply(
    request: Request,
    sequence_id: int,
    message: str = Form(...),
    d2c_admin_session: str | None = Cookie(default=None),
):
    if not _authed(d2c_admin_session):
        return HTMLResponse("", status_code=401)
    message = message.strip()
    if not message:
        return HTMLResponse("<p class='text-rose-500 text-xs'>Message cannot be empty.</p>")
    seq = db.get_sequence(sequence_id)
    if not seq:
        return HTMLResponse("<p class='text-rose-500 text-xs'>Sequence not found.</p>")

    phone = seq.get("phone") or ""
    from app.whatsapp_sender import send_whatsapp
    send_whatsapp(phone, message, "admin_reply")
    db.add_conversation_msg(sequence_id, "assistant", message)
    db.log_message(sequence_id, -1, message, "sent", channel="admin_reply")

    thread = _get_thread(sequence_id)
    resp = templates.TemplateResponse(
        "admin/_conversation_thread.html",
        {"request": request, "thread": thread, "seq_id": sequence_id},
    )
    resp.headers["X-Toast"] = "Reply sent"
    return resp


# ---------------------------------------------------------------------------
# CRM
# ---------------------------------------------------------------------------

def _query_crm_customers(search: str = "") -> list[dict]:
    bid = settings.brand_id
    search_filter = ""
    params: list = [bid]
    if search:
        search_filter = "AND (s.phone LIKE ? OR s.name LIKE ?)"
        params.extend([f"%{search}%", f"%{search}%"])
    sql = f"""
        SELECT
            s.phone,
            MAX(s.name) AS name,
            MAX(s.status) AS seq_status,
            COUNT(DISTINCT s.id) AS sequence_count,
            COALESCE(MAX(cp.purchase_count), 0) AS purchase_count,
            COALESCE(MAX(cp.total_spent), 0) AS total_spent,
            COALESCE(MAX(cp.total_sessions), 0) AS total_sessions,
            MAX(cp.language_style) AS language_style,
            COALESCE(MAX(cp.last_seen_at), MAX(s.created_at)) AS last_seen_at,
            CASE WHEN EXISTS(
                SELECT 1 FROM consents c WHERE c.phone=s.phone AND c.brand_id=s.brand_id
            ) THEN 1 ELSE 0 END AS has_consent,
            CASE WHEN EXISTS(
                SELECT 1 FROM blacklist b WHERE b.phone=s.phone
            ) THEN 1 ELSE 0 END AS is_blacklisted
        FROM sequences s
        LEFT JOIN customer_profiles cp ON cp.phone=s.phone AND cp.brand_id=s.brand_id
        WHERE s.brand_id=? AND s.phone IS NOT NULL {search_filter}
        GROUP BY s.phone
        ORDER BY COALESCE(MAX(cp.last_seen_at), MAX(s.created_at)) DESC NULLS LAST
        LIMIT 300
    """
    with db._conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def _get_crm_profile(phone: str) -> dict | None:
    bid = settings.brand_id
    profile = db.get_customer_profile(phone, bid)
    if not profile:
        return None
    with db._conn() as conn:
        name_row = conn.execute(
            "SELECT name FROM sequences WHERE phone=? AND brand_id=? AND name IS NOT NULL "
            "ORDER BY id DESC LIMIT 1", (phone, bid)
        ).fetchone()
        if name_row:
            profile["name"] = name_row["name"]

        voice_calls = conn.execute(
            "SELECT * FROM voice_calls WHERE phone=? ORDER BY id DESC LIMIT 10", (phone,)
        ).fetchall()
        signals = conn.execute(
            """SELECT hls.signal_text, hls.source, hls.detected_at
               FROM hot_lead_signals hls
               JOIN sequences s ON s.id=hls.sequence_id
               WHERE s.phone=? AND s.brand_id=?
               ORDER BY hls.id DESC LIMIT 15""",
            (phone, bid),
        ).fetchall()
        sequences = conn.execute(
            "SELECT id, status, intent_event, variant, created_at, attribution_step "
            "FROM sequences WHERE phone=? AND brand_id=? ORDER BY id DESC LIMIT 6",
            (phone, bid),
        ).fetchall()
        consent = conn.execute(
            "SELECT source, created_at FROM consents WHERE phone=? AND brand_id=?",
            (phone, bid),
        ).fetchone()
        blacklist = conn.execute(
            "SELECT reason, created_at FROM blacklist WHERE phone=?", (phone,)
        ).fetchone()
        handoffs = conn.execute(
            """SELECT h.trigger_phrase, h.conversation_brief, h.created_at
               FROM handoffs h
               JOIN sequences s ON s.id=h.sequence_id
               WHERE s.phone=? AND s.brand_id=?
               ORDER BY h.id DESC LIMIT 5""",
            (phone, bid),
        ).fetchall()

    return {
        "profile": profile,
        "voice_calls": [dict(r) for r in voice_calls],
        "signals": [dict(r) for r in signals],
        "sequences": [dict(r) for r in sequences],
        "consent": dict(consent) if consent else None,
        "blacklisted": dict(blacklist) if blacklist else None,
        "handoffs": [dict(r) for r in handoffs],
    }


@router.get("/crm", response_class=HTMLResponse)
async def crm_page(
    request: Request,
    phone: str = Query(""),
    d2c_admin_session: str | None = Cookie(default=None),
):
    if not _authed(d2c_admin_session):
        return _login_redirect()
    customers = _query_crm_customers(phone if "@" not in phone else "")
    profile_data = _get_crm_profile(phone) if phone else None
    return templates.TemplateResponse(
        "admin/crm.html",
        _ctx(request, customers=customers, profile_data=profile_data,
             selected_phone=phone, search_phone=phone),
    )


@router.get("/crm/profile", response_class=HTMLResponse)
async def crm_profile_panel(
    request: Request,
    phone: str = Query(...),
    d2c_admin_session: str | None = Cookie(default=None),
):
    if not _authed(d2c_admin_session):
        return HTMLResponse("", status_code=401)
    profile_data = _get_crm_profile(phone)
    return templates.TemplateResponse(
        "admin/_crm_detail.html",
        {"request": request, "profile_data": profile_data, "phone": phone},
    )


# ---------------------------------------------------------------------------
# Retry Queue
# ---------------------------------------------------------------------------

@router.get("/queue", response_class=HTMLResponse)
async def queue_page(request: Request,
                     d2c_admin_session: str | None = Cookie(default=None)):
    if not _authed(d2c_admin_session):
        return _login_redirect()
    summary = db.get_retry_queue_summary(settings.brand_id)
    return templates.TemplateResponse(
        "admin/queue.html",
        _ctx(request, summary=summary),
    )
