"""
Voice handler tests — Bolna AI integration.

handle_bolna_event() is the single entry point. Tests cover:
  completed + human answer    → transcript_stored
  completed + voicemail flag  → voicemail_whatsapp_sent
  no-answer                   → retry (max 2) → whatsapp fallback
  busy                        → retry 1h (max 2) → whatsapp fallback
  failed / canceled / stopped → failed action
  intermediate statuses       → acknowledged (no side effects)
  unknown execution_id        → ignored
  hot lead in transcript      → hot_lead_alert signal
  handoff in transcript       → handoff signal + sequence handed_off
  agent turns NOT scanned     → no false handoff trigger
"""

import pytest
from app import db
from app.voice_handler import (
    handle_bolna_event,
    _retry_voice_job,
    _send_voicemail_whatsapp,
    _send_no_answer_whatsapp,
    _MAX_CALL_ATTEMPTS,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_INTENT = {
    "event_type": "cart_abandoned",
    "customer_name": "Rahul",
    "customer_phone": "+91TEST0001",
    "customer_email": None,
    "cart_items": [],
    "cart_value": 0.0,
    "currency": "INR",
    "quiz_answers": {},
    "is_repeat_customer": False,
    "raw": {},
}


def _make_seq(phone="+91TEST0001"):
    intent = {**_INTENT, "customer_phone": phone}
    sid = db.create_sequence("brand_a", phone, "Rahul", "cart_abandoned", intent)
    return sid


def _make_seq_with_call(call_id="exec_001", phone="+91TEST0001"):
    sid = _make_seq(phone=phone)
    db.log_voice_call(sid, call_id, phone)
    return sid, call_id


def _bolna(execution_id, status, transcript="", voicemail=False, hangup="normal"):
    return {
        "id": execution_id,
        "status": status,
        "transcript": transcript,
        "answered_by_voice_mail": voicemail,
        "telephony_data": {"hangup_reason": hangup, "to_number": "+91TEST0001"},
    }


# ---------------------------------------------------------------------------
# Unknown / missing execution_id
# ---------------------------------------------------------------------------

class TestUnknownExecutionId:
    def test_unknown_id_returns_ignored(self, brand_loader):
        r = handle_bolna_event(_bolna("ghost_exec_xyz", "completed"))
        assert r["action"] == "ignored"

    def test_missing_id_field_returns_ignored(self, brand_loader):
        r = handle_bolna_event({"status": "completed"})
        assert r["action"] == "ignored"
        assert "missing" in r["reason"]

    def test_orphan_call_no_sequence_returns_ignored(self, brand_loader):
        db.log_voice_call(99999, "orphan_exec", "+91ORPHAN")
        r = handle_bolna_event(_bolna("orphan_exec", "completed"))
        assert r["action"] == "ignored"


# ---------------------------------------------------------------------------
# Intermediate statuses — acknowledge only, no side effects
# ---------------------------------------------------------------------------

class TestIntermediateStatuses:
    @pytest.mark.parametrize("status", [
        "scheduled", "queued", "initiated", "ringing", "in-progress", "call-disconnected",
    ])
    def test_intermediate_acknowledged(self, status, brand_loader, mock_whatsapp):
        sid, cid = _make_seq_with_call(call_id=f"exec_int_{status}")
        r = handle_bolna_event(_bolna(cid, status))
        assert r["action"] == "acknowledged"
        assert r["status"] == status
        assert mock_whatsapp.items == []


# ---------------------------------------------------------------------------
# completed — human answered
# ---------------------------------------------------------------------------

class TestCompletedAnswered:
    def test_stores_transcript(self, brand_loader, mock_whatsapp):
        sid, cid = _make_seq_with_call(call_id="exec_ans_1")
        transcript = "Customer: I want to buy the product.\nAgent: Great, let me help."
        r = handle_bolna_event(_bolna(cid, "completed", transcript=transcript))
        assert r["action"] == "transcript_stored"
        call = db.get_voice_call(cid)
        assert "I want to buy" in (call["transcript"] or "")
        assert call["status"] == "answered"

    def test_no_whatsapp_sent_on_answered(self, brand_loader, mock_whatsapp):
        sid, cid = _make_seq_with_call(call_id="exec_ans_2")
        handle_bolna_event(_bolna(cid, "completed"))
        assert mock_whatsapp.items == []

    def test_transcript_added_to_conversation_history(self, brand_loader, mock_whatsapp):
        sid, cid = _make_seq_with_call(call_id="exec_ans_3")
        transcript = "Customer: Is it safe?\nAgent: Yes, completely safe."
        handle_bolna_event(_bolna(cid, "completed", transcript=transcript))
        history = db.get_conversation_history(sid, limit=10)
        assert any("voice transcript" in h["message"] for h in history)

    def test_empty_transcript_no_crash(self, brand_loader, mock_whatsapp):
        sid, cid = _make_seq_with_call(call_id="exec_ans_4")
        r = handle_bolna_event(_bolna(cid, "completed", transcript=""))
        assert r["action"] == "transcript_stored"

    def test_return_shape(self, brand_loader, mock_whatsapp):
        sid, cid = _make_seq_with_call(call_id="exec_ans_5")
        r = handle_bolna_event(_bolna(cid, "completed"))
        assert "action" in r
        assert "sequence_id" in r
        assert "signals" in r


# ---------------------------------------------------------------------------
# completed — voicemail
# ---------------------------------------------------------------------------

class TestCompletedVoicemail:
    def test_voicemail_action(self, brand_loader, mock_whatsapp):
        sid, cid = _make_seq_with_call(call_id="exec_vm_1")
        r = handle_bolna_event(_bolna(cid, "completed", voicemail=True))
        assert r["action"] == "voicemail_whatsapp_sent"

    def test_voicemail_sends_whatsapp(self, brand_loader, mock_whatsapp):
        sid, cid = _make_seq_with_call(call_id="exec_vm_2")
        handle_bolna_event(_bolna(cid, "completed", voicemail=True))
        assert len(mock_whatsapp.items) == 1
        assert mock_whatsapp.items[0]["intent_event"] == "voicemail_followup"

    def test_voicemail_updates_call_status(self, brand_loader, mock_whatsapp):
        sid, cid = _make_seq_with_call(call_id="exec_vm_3")
        handle_bolna_event(_bolna(cid, "completed", voicemail=True))
        call = db.get_voice_call(cid)
        assert call["status"] == "voicemail"


# ---------------------------------------------------------------------------
# no-answer — retry then WhatsApp fallback
# ---------------------------------------------------------------------------

class TestNoAnswer:
    def test_first_no_answer_schedules_retry(self, brand_loader, mock_whatsapp, mock_scheduler):
        sid, cid = _make_seq_with_call(call_id="exec_na_1")
        r = handle_bolna_event(_bolna(cid, "no-answer"))
        assert "retry_scheduled" in r["action"]
        assert mock_whatsapp.items == []

    def test_no_answer_retry_job_added_to_scheduler(self, brand_loader, mock_whatsapp, mock_scheduler):
        sid, cid = _make_seq_with_call(call_id="exec_na_2")
        handle_bolna_event(_bolna(cid, "no-answer"))
        retry_jobs = [j for j in mock_scheduler.jobs if j["id"].startswith("voice_retry_")]
        assert len(retry_jobs) >= 1

    def test_no_answer_exhausted_sends_whatsapp(self, brand_loader, mock_whatsapp, mock_scheduler):
        sid, cid = _make_seq_with_call(call_id="exec_na_3")
        # Bump to max attempts already
        db.increment_voice_call_attempts(sid)
        db.increment_voice_call_attempts(sid)
        r = handle_bolna_event(_bolna(cid, "no-answer"))
        assert r["action"] == "no_answer_whatsapp_sent"
        assert len(mock_whatsapp.items) == 1
        assert mock_whatsapp.items[0]["intent_event"] == "no_answer_followup"

    def test_no_answer_updates_call_status(self, brand_loader, mock_whatsapp, mock_scheduler):
        sid, cid = _make_seq_with_call(call_id="exec_na_4")
        handle_bolna_event(_bolna(cid, "no-answer"))
        call = db.get_voice_call(cid)
        assert call["status"] == "no_answer"


# ---------------------------------------------------------------------------
# busy — retry with 1h delay then WhatsApp fallback
# ---------------------------------------------------------------------------

class TestBusy:
    def test_first_busy_schedules_retry(self, brand_loader, mock_whatsapp, mock_scheduler):
        sid, cid = _make_seq_with_call(call_id="exec_busy_1")
        r = handle_bolna_event(_bolna(cid, "busy"))
        assert "busy_retry_scheduled" in r["action"]
        assert mock_whatsapp.items == []

    def test_busy_exhausted_sends_whatsapp(self, brand_loader, mock_whatsapp, mock_scheduler):
        sid, cid = _make_seq_with_call(call_id="exec_busy_2")
        db.increment_voice_call_attempts(sid)
        db.increment_voice_call_attempts(sid)
        r = handle_bolna_event(_bolna(cid, "busy"))
        assert r["action"] == "busy_whatsapp_sent"
        assert len(mock_whatsapp.items) == 1

    def test_busy_updates_call_status(self, brand_loader, mock_whatsapp, mock_scheduler):
        sid, cid = _make_seq_with_call(call_id="exec_busy_3")
        handle_bolna_event(_bolna(cid, "busy"))
        call = db.get_voice_call(cid)
        assert call["status"] == "busy"


# ---------------------------------------------------------------------------
# failed / canceled / stopped / balance-low
# ---------------------------------------------------------------------------

class TestFailedStatuses:
    @pytest.mark.parametrize("status", ["failed", "canceled", "stopped", "balance-low"])
    def test_terminal_failure_returns_failed(self, status, brand_loader, mock_whatsapp):
        sid, cid = _make_seq_with_call(call_id=f"exec_{status.replace('-','_')}")
        r = handle_bolna_event(_bolna(cid, status))
        assert r["action"] == "failed"
        assert r["reason"] == status

    def test_failed_no_whatsapp_sent(self, brand_loader, mock_whatsapp):
        sid, cid = _make_seq_with_call(call_id="exec_fail_nowa")
        handle_bolna_event(_bolna(cid, "failed"))
        assert mock_whatsapp.items == []

    def test_failed_updates_call_status(self, brand_loader, mock_whatsapp):
        sid, cid = _make_seq_with_call(call_id="exec_fail_status")
        handle_bolna_event(_bolna(cid, "failed"))
        call = db.get_voice_call(cid)
        assert call["status"].startswith("failed:")


# ---------------------------------------------------------------------------
# Signal detection in transcript (hot lead + handoff)
# ---------------------------------------------------------------------------

class TestSignalDetection:
    def test_hot_lead_in_customer_speech_detected(self, brand_loader, mock_whatsapp, monkeypatch):
        monkeypatch.setattr("app.conversation_agent.is_hot_lead", lambda t: True)
        monkeypatch.setattr("app.conversation_agent.needs_handoff", lambda t: False)
        sid, cid = _make_seq_with_call(call_id="exec_hot_1")
        transcript = "Customer: how do i pay for this right now"
        r = handle_bolna_event(_bolna(cid, "completed", transcript=transcript))
        assert "hot_lead_alert" in r["signals"]

    def test_handoff_in_customer_speech_cancels_sequence(self, brand_loader, mock_whatsapp, mock_scheduler, monkeypatch):
        monkeypatch.setattr("app.conversation_agent.is_hot_lead", lambda t: False)
        monkeypatch.setattr("app.conversation_agent.needs_handoff", lambda t: True)
        sid, cid = _make_seq_with_call(call_id="exec_hoff_1")
        transcript = "Customer: I want a refund immediately"
        r = handle_bolna_event(_bolna(cid, "completed", transcript=transcript))
        assert "handoff" in r["signals"]
        assert db.get_sequence(sid)["status"] == "handed_off"

    def test_no_signals_on_neutral_transcript(self, brand_loader, mock_whatsapp, monkeypatch):
        monkeypatch.setattr("app.conversation_agent.is_hot_lead", lambda t: False)
        monkeypatch.setattr("app.conversation_agent.needs_handoff", lambda t: False)
        sid, cid = _make_seq_with_call(call_id="exec_neutral")
        r = handle_bolna_event(_bolna(cid, "completed", transcript="Customer: thanks bye"))
        assert r["signals"] == []

    def test_agent_text_does_not_trigger_handoff(self, brand_loader, mock_whatsapp, mock_scheduler):
        """If only the AGENT says a handoff phrase — should NOT trigger handoff."""
        sid, cid = _make_seq_with_call(call_id="exec_agent_only")
        # transcript has "refund" only from agent side
        transcript = "Agent: If you need a refund please let me know.\nCustomer: okay thank you"
        r = handle_bolna_event(_bolna(cid, "completed", transcript=transcript))
        # Customer text is "okay thank you" — no handoff
        assert "handoff" not in r["signals"]
        assert db.get_sequence(sid)["status"] != "handed_off"


# ---------------------------------------------------------------------------
# _retry_voice_job — gate checks
# ---------------------------------------------------------------------------

class TestRetryVoiceJob:
    def test_suppressed_sequence_skips_voice(self, mock_voice, brand_loader):
        sid = _make_seq()
        db.set_sequence_status(sid, "suppressed")
        _retry_voice_job(sid, "brand_a")
        assert len(mock_voice.calls) == 0

    def test_blacklisted_phone_skips_voice(self, mock_voice, brand_loader):
        phone = "+91BLACKLISTED"
        intent = {**_INTENT, "customer_phone": phone}
        sid = db.create_sequence("brand_a", phone, "Test", "cart_abandoned", intent)
        db.add_to_blacklist(phone, "opted_out")
        _retry_voice_job(sid, "brand_a")
        assert len(mock_voice.calls) == 0

    def test_valid_sequence_triggers_send_voice(self, mock_voice, brand_loader):
        sid = _make_seq()
        _retry_voice_job(sid, "brand_a")
        assert len(mock_voice.calls) == 1
        assert mock_voice.calls[0]["sequence_id"] == sid


# ---------------------------------------------------------------------------
# WhatsApp fallback message content
# ---------------------------------------------------------------------------

class TestFallbackMessageContent:
    def _seq_dict(self, sid, phone="+91TEST0001"):
        return {"id": sid, "brand_id": "brand_a", "phone": phone, "name": "Priya"}

    def test_voicemail_message_has_name_and_link(self, mock_whatsapp, brand_loader):
        sid = _make_seq()
        _send_voicemail_whatsapp(self._seq_dict(sid))
        sent = [m for m in mock_whatsapp.items if m["intent_event"] == "voicemail_followup"]
        assert len(sent) == 1
        assert "Priya" in sent[0]["message"]
        assert "https://example.com/cart" in sent[0]["message"]

    def test_no_answer_message_has_name_and_link(self, mock_whatsapp, brand_loader):
        sid = _make_seq()
        _send_no_answer_whatsapp(self._seq_dict(sid))
        sent = [m for m in mock_whatsapp.items if m["intent_event"] == "no_answer_followup"]
        assert len(sent) == 1
        assert "Priya" in sent[0]["message"]
        assert "https://example.com/cart" in sent[0]["message"]
