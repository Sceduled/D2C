"""
Brain voice flow tests — Bolna AI (Phase 5).

Covers end-to-end voice scenarios:
  - All terminal statuses routed correctly
  - Retry counting through multiple no-answer / busy events
  - Voicemail path: immediate WhatsApp, no retry scheduled
  - _retry_voice_job gates: suppressed + blacklisted + happy path
  - WhatsApp fallback message content (name + link present)
  - Signal detection in voice transcript (hot_lead + handoff)
  - Agent-only phrases do NOT trigger customer signals
"""
from datetime import datetime, timedelta, timezone

import pytest
import app.db as db
from app.voice_handler import (
    handle_bolna_event,
    _retry_voice_job,
    _send_voicemail_whatsapp,
    _send_no_answer_whatsapp,
    _MAX_CALL_ATTEMPTS,
)

# ---------------------------------------------------------------------------
# Shared test data
# ---------------------------------------------------------------------------

_INTENT_DICT = {
    "event_type": "cart_abandoned",
    "customer_name": "Priya",
    "customer_phone": "+919900001001",
    "customer_email": "priya@test.com",
    "cart_items": [{"title": "DHT Blocker", "quantity": 1, "price": 1299, "variant": None}],
    "cart_value": 1299.0,
    "currency": "INR",
    "quiz_answers": {},
    "is_repeat_customer": False,
    "raw": {},
}


def _make_seq(brand_id="brand_a", phone="+919900001001", name="Priya"):
    intent = {**_INTENT_DICT, "customer_phone": phone}
    return db.create_sequence(brand_id, phone, name, "cart_abandoned", intent)


def _make_call(seq_id, call_id="call_001", phone="+919900001001"):
    db.log_voice_call(seq_id, call_id, phone)
    return call_id


def _payload(execution_id, status, transcript="", voicemail=False, hangup="normal"):
    return {
        "id": execution_id,
        "status": status,
        "transcript": transcript,
        "answered_by_voice_mail": voicemail,
        "telephony_data": {
            "hangup_reason": hangup,
            "to_number": "+919900001001",
        },
    }


def _seq_dict(seq_id, phone="+919900001001"):
    return {"id": seq_id, "brand_id": "brand_a", "phone": phone, "name": "Priya"}


# ===========================================================================
# Terminal status routing
# ===========================================================================

class TestTerminalStatusRouting:

    def test_completed_human_returns_transcript_stored(self, brand_loader, mock_whatsapp):
        sid = _make_seq()
        cid = _make_call(sid, "br_c1")
        r = handle_bolna_event(_payload(cid, "completed",
            transcript="Customer: I want to buy.\nAgent: Great!"))
        assert r["action"] == "transcript_stored"
        assert r["sequence_id"] == sid

    def test_completed_voicemail_returns_voicemail_whatsapp_sent(self, brand_loader, mock_whatsapp):
        sid = _make_seq()
        cid = _make_call(sid, "br_vm1")
        r = handle_bolna_event(_payload(cid, "completed", voicemail=True))
        assert r["action"] == "voicemail_whatsapp_sent"

    def test_no_answer_first_attempt_returns_retry(self, brand_loader, mock_whatsapp, mock_scheduler):
        sid = _make_seq()
        cid = _make_call(sid, "br_na1")
        r = handle_bolna_event(_payload(cid, "no-answer"))
        assert "retry_scheduled" in r["action"]

    def test_busy_first_attempt_returns_retry(self, brand_loader, mock_whatsapp, mock_scheduler):
        sid = _make_seq()
        cid = _make_call(sid, "br_b1")
        r = handle_bolna_event(_payload(cid, "busy"))
        assert "busy_retry_scheduled" in r["action"]

    def test_failed_returns_failed(self, brand_loader, mock_whatsapp):
        sid = _make_seq()
        cid = _make_call(sid, "br_f1")
        r = handle_bolna_event(_payload(cid, "failed"))
        assert r["action"] == "failed"

    def test_canceled_returns_failed(self, brand_loader, mock_whatsapp):
        sid = _make_seq()
        cid = _make_call(sid, "br_cancel")
        r = handle_bolna_event(_payload(cid, "canceled"))
        assert r["action"] == "failed"

    def test_stopped_returns_failed(self, brand_loader, mock_whatsapp):
        sid = _make_seq()
        cid = _make_call(sid, "br_stop")
        r = handle_bolna_event(_payload(cid, "stopped"))
        assert r["action"] == "failed"

    def test_balance_low_returns_failed(self, brand_loader, mock_whatsapp):
        sid = _make_seq()
        cid = _make_call(sid, "br_bal")
        r = handle_bolna_event(_payload(cid, "balance-low"))
        assert r["action"] == "failed"

    def test_unknown_execution_id_returns_ignored(self, brand_loader):
        r = handle_bolna_event(_payload("does_not_exist", "completed"))
        assert r["action"] == "ignored"


# ===========================================================================
# Retry counting — no-answer exhausts to WhatsApp
# ===========================================================================

class TestNoAnswerRetryCounting:

    def test_attempt_1_schedules_retry_job(self, brand_loader, mock_whatsapp, mock_scheduler):
        sid = _make_seq()
        cid = _make_call(sid, "br_na_rc1")
        handle_bolna_event(_payload(cid, "no-answer"))
        jobs = [j for j in mock_scheduler.jobs if j["id"].startswith("voice_retry_")]
        assert len(jobs) >= 1

    def test_attempt_2_exhausts_and_sends_whatsapp(self, brand_loader, mock_whatsapp, mock_scheduler):
        sid = _make_seq()
        cid = _make_call(sid, "br_na_rc2")
        # Bump to 2 so next call hits MAX (3)
        db.increment_voice_call_attempts(sid)
        db.increment_voice_call_attempts(sid)
        r = handle_bolna_event(_payload(cid, "no-answer"))
        assert r["action"] == "no_answer_whatsapp_sent"
        wa = [m for m in mock_whatsapp.items if m["intent_event"] == "no_answer_followup"]
        assert len(wa) == 1

    def test_max_attempts_constant_is_3(self):
        assert _MAX_CALL_ATTEMPTS == 3


# ===========================================================================
# Retry counting — busy exhausts to WhatsApp
# ===========================================================================

class TestBusyRetryCounting:

    def test_busy_attempt_1_retry_delayed_1_hour(self, brand_loader, mock_whatsapp, mock_scheduler):
        sid = _make_seq()
        cid = _make_call(sid, "br_b_rc1")
        handle_bolna_event(_payload(cid, "busy"))
        jobs = [j for j in mock_scheduler.jobs if j["id"].startswith("voice_retry_")]
        assert len(jobs) >= 1
        run_at = jobs[0]["run_date"]
        delta = run_at - datetime.now(timezone.utc)
        assert timedelta(minutes=55) < delta < timedelta(minutes=65)

    def test_busy_exhausted_sends_whatsapp(self, brand_loader, mock_whatsapp, mock_scheduler):
        sid = _make_seq()
        cid = _make_call(sid, "br_b_rc2")
        db.increment_voice_call_attempts(sid)
        db.increment_voice_call_attempts(sid)
        r = handle_bolna_event(_payload(cid, "busy"))
        assert r["action"] == "busy_whatsapp_sent"


# ===========================================================================
# Voicemail path — immediate WhatsApp, no retry scheduled
# ===========================================================================

class TestVoicemailPath:

    def test_voicemail_sends_whatsapp_immediately(self, brand_loader, mock_whatsapp, mock_scheduler):
        sid = _make_seq()
        cid = _make_call(sid, "br_vmp1")
        handle_bolna_event(_payload(cid, "completed", voicemail=True))
        wa = [m for m in mock_whatsapp.items if m["intent_event"] == "voicemail_followup"]
        assert len(wa) == 1

    def test_voicemail_no_retry_job_scheduled(self, brand_loader, mock_whatsapp, mock_scheduler):
        sid = _make_seq()
        cid = _make_call(sid, "br_vmp2")
        handle_bolna_event(_payload(cid, "completed", voicemail=True))
        retry_jobs = [j for j in mock_scheduler.jobs if j["id"].startswith("voice_retry_")]
        assert len(retry_jobs) == 0

    def test_voicemail_call_status_updated(self, brand_loader, mock_whatsapp):
        sid = _make_seq()
        cid = _make_call(sid, "br_vmp3")
        handle_bolna_event(_payload(cid, "completed", voicemail=True))
        vc = db.get_voice_call(cid)
        assert vc["status"] == "voicemail"


# ===========================================================================
# _retry_voice_job gates
# ===========================================================================

class TestRetryVoiceJobGates:

    def test_suppressed_sequence_skips_send_voice(self, mock_voice, brand_loader):
        sid = _make_seq()
        db.set_sequence_status(sid, "suppressed")
        _retry_voice_job(sid, "brand_a")
        assert len(mock_voice.calls) == 0

    def test_blacklisted_phone_skips_send_voice(self, mock_voice, brand_loader):
        phone = "+919900001099"
        intent = {**_INTENT_DICT, "customer_phone": phone}
        sid = db.create_sequence("brand_a", phone, "Test", "cart_abandoned", intent)
        db.add_to_blacklist(phone, "opted_out")
        _retry_voice_job(sid, "brand_a")
        assert len(mock_voice.calls) == 0

    def test_valid_sequence_calls_send_voice(self, mock_voice, brand_loader):
        sid = _make_seq()
        _retry_voice_job(sid, "brand_a")
        assert len(mock_voice.calls) == 1
        assert mock_voice.calls[0]["sequence_id"] == sid


# ===========================================================================
# Signal detection in transcript
# ===========================================================================

class TestVoiceSignalDetection:

    def test_hot_lead_customer_speech_triggers_alert(self, brand_loader, mock_whatsapp, monkeypatch):
        monkeypatch.setattr("app.conversation_agent.is_hot_lead", lambda t: True)
        monkeypatch.setattr("app.conversation_agent.needs_handoff", lambda t: False)
        sid = _make_seq()
        cid = _make_call(sid, "br_hl1")
        transcript = "Customer: how do i pay for this product"
        r = handle_bolna_event(_payload(cid, "completed", transcript=transcript))
        assert "hot_lead_alert" in r["signals"]

    def test_handoff_customer_speech_sets_handed_off(self, brand_loader, mock_whatsapp, mock_scheduler, monkeypatch):
        monkeypatch.setattr("app.conversation_agent.is_hot_lead", lambda t: False)
        monkeypatch.setattr("app.conversation_agent.needs_handoff", lambda t: True)
        sid = _make_seq()
        cid = _make_call(sid, "br_hoff1")
        transcript = "Customer: I want a refund right now"
        r = handle_bolna_event(_payload(cid, "completed", transcript=transcript))
        assert "handoff" in r["signals"]
        seq = db.get_sequence(sid)
        assert seq["status"] == "handed_off"

    def test_agent_only_phrase_does_not_trigger_handoff(self, brand_loader, mock_whatsapp, mock_scheduler):
        """Only customer speech should trigger signals — agent phrases must be ignored."""
        sid = _make_seq()
        cid = _make_call(sid, "br_agent_only")
        # Agent mentions "refund", customer says nothing triggering
        transcript = "Agent: If you need a refund I can help.\nCustomer: okay thanks bye"
        r = handle_bolna_event(_payload(cid, "completed", transcript=transcript))
        assert "handoff" not in r["signals"]
        assert db.get_sequence(sid)["status"] != "handed_off"

    def test_both_signals_in_same_transcript(self, brand_loader, mock_whatsapp, mock_scheduler, monkeypatch):
        monkeypatch.setattr("app.conversation_agent.is_hot_lead", lambda t: True)
        monkeypatch.setattr("app.conversation_agent.needs_handoff", lambda t: True)
        sid = _make_seq()
        cid = _make_call(sid, "br_both_sig")
        transcript = "Customer: how do i pay but also I want a refund"
        r = handle_bolna_event(_payload(cid, "completed", transcript=transcript))
        assert "hot_lead_alert" in r["signals"]
        assert "handoff" in r["signals"]


# ===========================================================================
# WhatsApp fallback message content
# ===========================================================================

class TestFallbackMessageContent:

    def test_voicemail_message_contains_name(self, mock_whatsapp, brand_loader):
        sid = _make_seq(name="Priya")
        _send_voicemail_whatsapp(_seq_dict(sid))
        wa = [m for m in mock_whatsapp.items if m["intent_event"] == "voicemail_followup"]
        assert len(wa) == 1
        assert "Priya" in wa[0]["message"]

    def test_voicemail_message_contains_checkout_link(self, mock_whatsapp, brand_loader):
        sid = _make_seq()
        _send_voicemail_whatsapp(_seq_dict(sid))
        wa = [m for m in mock_whatsapp.items if m["intent_event"] == "voicemail_followup"]
        assert "https://example.com/cart" in wa[0]["message"]

    def test_no_answer_message_contains_name(self, mock_whatsapp, brand_loader):
        sid = _make_seq(name="Priya")
        _send_no_answer_whatsapp(_seq_dict(sid))
        wa = [m for m in mock_whatsapp.items if m["intent_event"] == "no_answer_followup"]
        assert len(wa) == 1
        assert "Priya" in wa[0]["message"]

    def test_no_answer_message_contains_checkout_link(self, mock_whatsapp, brand_loader):
        sid = _make_seq()
        _send_no_answer_whatsapp(_seq_dict(sid))
        wa = [m for m in mock_whatsapp.items if m["intent_event"] == "no_answer_followup"]
        assert "https://example.com/cart" in wa[0]["message"]
