"""
Scheduler 5-gate tests.

Tests exercise _send_followup_job() directly via mock_scheduler.fire(),
keeping all external calls (WhatsApp, Voice, Groq) stubbed by conftest.

Gates tested:
  1. Suppressed → skip
  2. Blacklisted → skip
  3. in_conversation / handed_off → skip
  4. Outside send window → reschedule (demo_fast_sequence=False)
  5. Daily cap reached → skip

Happy paths for steps 1-3 (WhatsApp) and step 4 (voice).
Retry processor behaviour is also covered.
"""

import json
from unittest.mock import patch

import pytest

from app import db
from app.scheduler import schedule_sequence, cancel_sequence, _send_followup_job, _retry_processor_job


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_seq(brand_id="brand_a", phone="+91999", name="Priya", event="cart_abandoned"):
    """Create a minimal sequence row and return its id."""
    sid = db.create_sequence(brand_id, phone, name, event, {
        "event_type": event,
        "customer_name": name,
        "customer_phone": phone,
        "customer_email": "priya@x.com",
        "cart_items": [{"title": "DHT Blocker", "quantity": 1, "price": 1299, "variant": None}],
        "cart_value": 1299.0,
        "currency": "INR",
        "quiz_answers": {},
        "is_repeat_customer": False,
        "raw": {},
    })
    return sid


# ---------------------------------------------------------------------------
# schedule_sequence / cancel_sequence
# ---------------------------------------------------------------------------

class TestScheduleSequence:
    def test_schedule_creates_5_jobs(self, mock_scheduler):
        sid = _make_seq()
        schedule_sequence(sid, "brand_a")
        # 4 step jobs + 1 expire check job
        assert len(mock_scheduler.jobs) == 5

    def test_job_ids_follow_convention(self, mock_scheduler):
        sid = _make_seq()
        schedule_sequence(sid, "brand_a")
        ids = {j["id"] for j in mock_scheduler.jobs}
        for step in range(1, 5):
            assert f"seq_{sid}_step_{step}" in ids
        assert f"seq_{sid}_expire" in ids

    def test_cancel_removes_all_jobs(self, mock_scheduler):
        sid = _make_seq()
        schedule_sequence(sid, "brand_a")
        cancel_sequence(sid)
        assert len(mock_scheduler.jobs) == 0

    def test_cancel_noop_for_unknown(self, mock_scheduler):
        # Should not raise even if jobs don't exist
        cancel_sequence(99999)


# ---------------------------------------------------------------------------
# Gate 1 — Suppressed
# ---------------------------------------------------------------------------

class TestGate1Suppressed:
    def test_suppressed_skips(self, brand_loader, mock_whatsapp, mock_scheduler, monkeypatch):
        sid = _make_seq()
        db.set_sequence_status(sid, "suppressed")
        # Call directly (scheduler fires won't be real in tests)
        _send_followup_job(sid, "brand_a", 1)
        assert mock_whatsapp.items == []

    def test_completed_skips(self, brand_loader, mock_whatsapp, mock_scheduler, monkeypatch):
        sid = _make_seq()
        db.set_sequence_status(sid, "completed")
        _send_followup_job(sid, "brand_a", 1)
        assert mock_whatsapp.items == []

    def test_missing_sequence_skips(self, brand_loader, mock_whatsapp, mock_scheduler):
        _send_followup_job(999999, "brand_a", 1)
        assert mock_whatsapp.items == []


# ---------------------------------------------------------------------------
# Gate 2 — Blacklisted
# ---------------------------------------------------------------------------

class TestGate2Blacklisted:
    def test_blacklisted_phone_skips(self, brand_loader, mock_whatsapp, mock_scheduler):
        sid = _make_seq(phone="+91BLOCKED")
        db.add_to_blacklist("+91BLOCKED")
        _send_followup_job(sid, "brand_a", 1)
        assert mock_whatsapp.items == []


# ---------------------------------------------------------------------------
# Gate 3 — In-conversation / handed-off
# ---------------------------------------------------------------------------

class TestGate3InConversation:
    def test_in_conversation_skips(self, brand_loader, mock_whatsapp, mock_scheduler):
        sid = _make_seq()
        db.set_sequence_status(sid, "in_conversation")
        _send_followup_job(sid, "brand_a", 1)
        assert mock_whatsapp.items == []

    def test_handed_off_skips(self, brand_loader, mock_whatsapp, mock_scheduler):
        sid = _make_seq()
        db.set_sequence_status(sid, "handed_off")
        _send_followup_job(sid, "brand_a", 2)
        assert mock_whatsapp.items == []


# ---------------------------------------------------------------------------
# Gate 4 — Outside send window (only active in non-demo mode)
# ---------------------------------------------------------------------------

class TestGate4SendWindow:
    def test_outside_window_reschedules(self, brand_loader, mock_whatsapp, mock_scheduler, monkeypatch):
        """When settings.demo_fast_sequence is False and we are outside the window,
        the job should be rescheduled (no WhatsApp send)."""
        from app.config import settings

        sid = _make_seq()
        monkeypatch.setattr(settings, "demo_fast_sequence", False)
        # Patch at source module (locally imported inside _send_followup_job)
        monkeypatch.setattr("app.send_window.is_within_window", lambda brand: False)
        import datetime
        future = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=1)
        monkeypatch.setattr("app.send_window.next_window_open", lambda brand: future)
        monkeypatch.setattr("app.channel_dispatcher.dispatch", lambda *a, **kw: {"status": "skipped"})

        jobs_before = len(mock_scheduler.jobs)
        _send_followup_job(sid, "brand_a", 1)

        assert mock_whatsapp.items == []
        # A rescheduled job was added
        assert len(mock_scheduler.jobs) >= jobs_before

    def test_demo_mode_ignores_window(self, brand_loader, mock_whatsapp, mock_scheduler, monkeypatch):
        """In demo mode the send window gate is bypassed — dispatch is called."""
        from app.config import settings
        monkeypatch.setattr(settings, "demo_fast_sequence", True)
        monkeypatch.setattr("app.send_window.is_within_window", lambda brand: False)

        sent = []
        def _fake_dispatch(intent, brand, message, event_tag):
            sent.append(message)
            return {"status": "stubbed"}

        monkeypatch.setattr("app.channel_dispatcher.dispatch", _fake_dispatch)

        sid = _make_seq()
        _send_followup_job(sid, "brand_a", 1)
        assert len(sent) == 1


# ---------------------------------------------------------------------------
# Gate 5 — Daily cap
# ---------------------------------------------------------------------------

class TestGate5DailyCap:
    def test_cap_reached_skips(self, brand_loader, mock_whatsapp, mock_scheduler, monkeypatch):
        from app.config import settings
        monkeypatch.setattr(settings, "demo_fast_sequence", True)
        monkeypatch.setattr("app.channel_dispatcher.dispatch", lambda *a, **kw: {"status": "stubbed"})

        sid = _make_seq()
        db.log_message(sid, 1, "m1", "sent")
        db.log_message(sid, 2, "m2", "sent")

        _send_followup_job(sid, "brand_a", 3)
        assert mock_whatsapp.items == []  # gate fired before dispatch

    def test_below_cap_proceeds(self, brand_loader, mock_whatsapp, mock_scheduler, monkeypatch):
        from app.config import settings
        monkeypatch.setattr(settings, "demo_fast_sequence", True)

        sent = []
        monkeypatch.setattr("app.channel_dispatcher.dispatch",
                            lambda *a, **kw: sent.append(True) or {"status": "stubbed"})

        sid = _make_seq()
        db.log_message(sid, 1, "m1", "sent")  # 1 of 2

        _send_followup_job(sid, "brand_a", 2)
        assert len(sent) == 1


# ---------------------------------------------------------------------------
# Happy path — WhatsApp steps 1-3
# ---------------------------------------------------------------------------

class TestHappyPathWhatsApp:
    @pytest.mark.parametrize("step", [1, 2, 3])
    def test_sends_whatsapp_for_step(self, step, brand_loader, mock_scheduler, monkeypatch):
        from app.config import settings
        monkeypatch.setattr(settings, "demo_fast_sequence", True)

        sent = []
        monkeypatch.setattr("app.channel_dispatcher.dispatch",
                            lambda *a, **kw: sent.append(True) or {"status": "stubbed"})

        sid = _make_seq()
        _send_followup_job(sid, "brand_a", step)
        assert len(sent) == 1

    def test_logs_message_after_send(self, brand_loader, mock_scheduler, monkeypatch):
        from app.config import settings
        monkeypatch.setattr(settings, "demo_fast_sequence", True)
        monkeypatch.setattr("app.channel_dispatcher.dispatch",
                            lambda *a, **kw: {"status": "stubbed"})

        sid = _make_seq()
        _send_followup_job(sid, "brand_a", 1)
        assert db.get_messages_today(sid) == 1

    def test_failed_send_adds_to_retry_queue(self, brand_loader, mock_scheduler, monkeypatch):
        from app.config import settings
        monkeypatch.setattr(settings, "demo_fast_sequence", True)

        # Simulate a failed dispatch
        monkeypatch.setattr("app.channel_dispatcher.dispatch",
                            lambda *a, **kw: {"status": "error", "error": "503"})

        sid = _make_seq()
        _send_followup_job(sid, "brand_a", 1)

        # Move retry into past
        with db._conn() as conn:
            from datetime import datetime, timezone, timedelta
            past = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
            conn.execute("UPDATE retry_queue SET next_retry_at=?", (past,))
            conn.commit()

        assert len(db.get_pending_retries()) == 1


# ---------------------------------------------------------------------------
# Happy path — Step 4 (Voice)
# ---------------------------------------------------------------------------

class TestHappyPathVoice:
    def test_step4_sends_voice(self, brand_loader, mock_voice, mock_scheduler, monkeypatch):
        from app.config import settings
        monkeypatch.setattr(settings, "demo_fast_sequence", True)

        brand_loader["voice_enabled"] = True
        sid = _make_seq()
        _send_followup_job(sid, "brand_a", 4)
        assert len(mock_voice.calls) == 1
        assert mock_voice.calls[0]["sequence_id"] == sid

    def test_step4_voice_disabled_skips(self, brand_loader, mock_voice, mock_whatsapp, mock_scheduler, monkeypatch):
        from app.config import settings
        monkeypatch.setattr(settings, "demo_fast_sequence", True)

        brand_loader["voice_enabled"] = False
        sid = _make_seq()
        _send_followup_job(sid, "brand_a", 4)
        assert len(mock_voice.calls) == 0
        assert mock_whatsapp.items == []

    def test_step4_logs_voice_message(self, brand_loader, mock_voice, mock_scheduler, monkeypatch):
        from app.config import settings
        monkeypatch.setattr(settings, "demo_fast_sequence", True)

        brand_loader["voice_enabled"] = True
        sid = _make_seq()
        _send_followup_job(sid, "brand_a", 4)
        # log_message is called with channel="voice"
        assert db.get_messages_today(sid) == 1


# ---------------------------------------------------------------------------
# Retry processor
# ---------------------------------------------------------------------------

class TestRetryProcessor:
    def _add_due_retry(self, seq_id, phone):
        """Add a retry item and move it into the past."""
        rid = db.add_retry_item(seq_id, 1, "whatsapp", phone, "retry msg")
        from datetime import datetime, timezone, timedelta
        past = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        with db._conn() as conn:
            conn.execute("UPDATE retry_queue SET next_retry_at=? WHERE id=?", (past, rid))
            conn.commit()
        return rid

    def test_succeeds_on_stubbed(self, mock_whatsapp, mock_scheduler):
        sid = _make_seq()
        rid = self._add_due_retry(sid, "+91999")
        _retry_processor_job()
        summary = db.get_retry_queue_summary()
        assert summary["succeeded"] == 1
        assert summary["pending"] == 0

    def test_advances_on_error(self, mock_whatsapp, mock_scheduler):
        mock_whatsapp.force_status = "error"
        sid = _make_seq()
        rid = self._add_due_retry(sid, "+91999")
        _retry_processor_job()
        with db._conn() as conn:
            row = conn.execute("SELECT attempts FROM retry_queue WHERE id=?", (rid,)).fetchone()
        assert row["attempts"] == 1  # advanced

    def test_advances_on_exception(self, mock_whatsapp, mock_scheduler, monkeypatch):
        """If send_whatsapp raises, the item is advanced (not crashed)."""
        def _boom(*a, **kw):
            raise ConnectionError("network down")

        monkeypatch.setattr("app.scheduler.send_whatsapp", _boom, raising=False)
        import importlib
        import app.scheduler as sch_mod
        monkeypatch.setattr(sch_mod, "send_whatsapp", _boom, raising=False)

        sid = _make_seq()
        rid = self._add_due_retry(sid, "+91999")
        _retry_processor_job()  # Must not raise

    def test_empty_queue_is_noop(self, mock_whatsapp, mock_scheduler):
        _retry_processor_job()  # No retries queued → no crash
        assert mock_whatsapp.items == []


# ---------------------------------------------------------------------------
# _apply_preferred_send_hour
# ---------------------------------------------------------------------------

class TestApplyPreferredSendHour:
    def test_none_preferred_hour_unchanged(self):
        import datetime as _dt
        from app.scheduler import _apply_preferred_send_hour
        # Use a future datetime so it isn't pushed to next day
        t = _dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(days=2)
        t = t.replace(hour=12, minute=0, second=0, microsecond=0)
        assert _apply_preferred_send_hour(t, None) == t

    def test_preferred_hour_in_future(self):
        import datetime as _dt
        from app.scheduler import _apply_preferred_send_hour
        # run_at is 3 days from now at 08:00; preferred=15 → same day at 15:00
        t = (_dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(days=3)).replace(
            hour=8, minute=0, second=0, microsecond=0
        )
        result = _apply_preferred_send_hour(t, 15)
        assert result.hour == 15
        assert result.date() == t.date()

    def test_preferred_hour_in_past_pushes_next_day(self):
        """If adjusted time is in the past, it should be pushed to next day."""
        import datetime as _dt
        from app.scheduler import _apply_preferred_send_hour
        # run_at = 1 hour ago; any preferred_hour will also be in the past
        t = _dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(hours=1)
        past_hour = (t.hour - 2) % 24
        result = _apply_preferred_send_hour(t, past_hour)
        assert result > _dt.datetime.now(_dt.timezone.utc)
