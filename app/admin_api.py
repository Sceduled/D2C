"""
Admin JSON API — consumed by the React frontend.
All routes live under /admin/api and return JSON.
Auth: same cookie as the Jinja2 admin (d2c_admin_session).
"""

from fastapi import APIRouter, Cookie, Form, Query, Request
from fastapi.responses import JSONResponse

from app.config import settings
import app.db as db
from app.admin import (
    _authed, _get_dashboard_stats,
    _query_sequences, _query_conversations, _get_thread,
    _query_crm_customers, _get_crm_profile,
    _SESSION_COOKIE,
)

router = APIRouter(prefix="/admin/api")


def _unauthed():
    return JSONResponse({"error": "Unauthorized"}, status_code=401)


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

@router.post("/login")
async def api_login(request: Request):
    body = await request.json()
    key = body.get("key", "")
    if not settings.admin_api_key or key != settings.admin_api_key:
        return JSONResponse({"error": "Invalid key"}, status_code=401)
    resp = JSONResponse({"ok": True})
    resp.set_cookie(_SESSION_COOKIE, key, httponly=True, samesite="lax", max_age=86400 * 7)
    return resp


@router.post("/logout")
async def api_logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(_SESSION_COOKIE)
    return resp


@router.get("/me")
async def api_me(d2c_admin_session: str | None = Cookie(default=None)):
    if not _authed(d2c_admin_session):
        return _unauthed()
    return {"brand_name": settings.brand_name, "brand_id": settings.brand_id}


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------

@router.get("/dashboard")
async def api_dashboard(d2c_admin_session: str | None = Cookie(default=None)):
    if not _authed(d2c_admin_session):
        return _unauthed()
    return _get_dashboard_stats()


# ---------------------------------------------------------------------------
# Sequences
# ---------------------------------------------------------------------------

@router.get("/sequences")
async def api_sequences(
    phone: str = Query(""),
    status: str = Query(""),
    d2c_admin_session: str | None = Cookie(default=None),
):
    if not _authed(d2c_admin_session):
        return _unauthed()
    return _query_sequences({"phone": phone, "status": status})


@router.post("/sequences/{sequence_id}/cancel")
async def api_cancel_sequence(
    sequence_id: int,
    d2c_admin_session: str | None = Cookie(default=None),
):
    if not _authed(d2c_admin_session):
        return _unauthed()
    seq = db.get_sequence(sequence_id)
    if not seq:
        return JSONResponse({"error": "Not found"}, status_code=404)
    db.set_sequence_status(sequence_id, "suppressed")
    from app.scheduler import cancel_sequence
    try:
        cancel_sequence(sequence_id)
    except Exception:
        pass
    return {"ok": True, "id": sequence_id, "status": "suppressed"}


# ---------------------------------------------------------------------------
# Conversations
# ---------------------------------------------------------------------------

@router.get("/conversations")
async def api_conversations(
    status: str = Query(""),
    d2c_admin_session: str | None = Cookie(default=None),
):
    if not _authed(d2c_admin_session):
        return _unauthed()
    return _query_conversations(status)


@router.get("/conversations/{sequence_id}/thread")
async def api_thread(
    sequence_id: int,
    d2c_admin_session: str | None = Cookie(default=None),
):
    if not _authed(d2c_admin_session):
        return _unauthed()
    return _get_thread(sequence_id)


@router.post("/conversations/{sequence_id}/reply")
async def api_reply(
    sequence_id: int,
    request: Request,
    d2c_admin_session: str | None = Cookie(default=None),
):
    if not _authed(d2c_admin_session):
        return _unauthed()
    body = await request.json()
    message = (body.get("message") or "").strip()
    if not message:
        return JSONResponse({"error": "Empty message"}, status_code=400)
    seq = db.get_sequence(sequence_id)
    if not seq:
        return JSONResponse({"error": "Not found"}, status_code=404)
    from app.whatsapp_sender import send_whatsapp
    send_whatsapp(seq["phone"], message, "admin_reply")
    db.add_conversation_msg(sequence_id, "assistant", message)
    db.log_message(sequence_id, -1, message, "sent", channel="admin_reply")
    return {"ok": True}


# ---------------------------------------------------------------------------
# CRM
# ---------------------------------------------------------------------------

@router.get("/crm")
async def api_crm(
    search: str = Query(""),
    d2c_admin_session: str | None = Cookie(default=None),
):
    if not _authed(d2c_admin_session):
        return _unauthed()
    return _query_crm_customers(search)


@router.get("/crm/profile")
async def api_crm_profile(
    phone: str = Query(...),
    d2c_admin_session: str | None = Cookie(default=None),
):
    if not _authed(d2c_admin_session):
        return _unauthed()
    data = _get_crm_profile(phone)
    if not data:
        return JSONResponse({"error": "Not found"}, status_code=404)
    return data


# ---------------------------------------------------------------------------
# Customers
# ---------------------------------------------------------------------------

@router.get("/customers/lookup")
async def api_customer_lookup(
    phone: str = Query(...),
    d2c_admin_session: str | None = Cookie(default=None),
):
    if not _authed(d2c_admin_session):
        return _unauthed()
    profile = db.get_customer_profile(phone, settings.brand_id)
    consent = db.has_consent(phone, settings.brand_id)
    blacklisted = db.is_blacklisted(phone)
    seq = db.get_sequence_by_phone(phone)
    return {
        "profile": profile,
        "consent": consent,
        "blacklisted": blacklisted,
        "active_sequence_id": seq["id"] if seq else None,
    }


@router.post("/phones/suppress")
async def api_suppress(
    request: Request,
    d2c_admin_session: str | None = Cookie(default=None),
):
    if not _authed(d2c_admin_session):
        return _unauthed()
    body = await request.json()
    phone = body.get("phone", "").strip()
    if not phone:
        return JSONResponse({"error": "Phone required"}, status_code=400)
    count = db.suppress_by_phone(phone)
    db.add_to_blacklist(phone, "admin_suppressed")
    return {"ok": True, "suppressed": count}


@router.post("/consent/record")
async def api_consent_record(
    request: Request,
    d2c_admin_session: str | None = Cookie(default=None),
):
    if not _authed(d2c_admin_session):
        return _unauthed()
    body = await request.json()
    phone = body.get("phone", "").strip()
    source = body.get("source", "manual_admin")
    if not phone:
        return JSONResponse({"error": "Phone required"}, status_code=400)
    db.record_consent(phone, settings.brand_id, source)
    return {"ok": True}


@router.post("/consent/revoke")
async def api_consent_revoke(
    request: Request,
    d2c_admin_session: str | None = Cookie(default=None),
):
    if not _authed(d2c_admin_session):
        return _unauthed()
    body = await request.json()
    phone = body.get("phone", "").strip()
    if not phone:
        return JSONResponse({"error": "Phone required"}, status_code=400)
    db.revoke_consent(phone, settings.brand_id)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Retry Queue
# ---------------------------------------------------------------------------

@router.get("/queue")
async def api_queue(d2c_admin_session: str | None = Cookie(default=None)):
    if not _authed(d2c_admin_session):
        return _unauthed()
    return db.get_retry_queue_summary(settings.brand_id)
