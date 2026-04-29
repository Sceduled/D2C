"""
Tests for the four new production-readiness features:
  1. Persistent APScheduler job store (start() creates SQLAlchemy-backed scheduler)
  2. Rate limiting (limiter uses "disabled" key when rate_limit_enabled=False)
  3. Consent capture (record/check/revoke, consent gate in _intake, quiz auto-consent)
  4. Dead-retry alerting (_alert_dead_retries sends Sentry + email)
"""

import json
import pytest
from unittest.mock import MagicMock, patch

from app import db


HEADERS = {"X-D2C-Api-Key": "test-key-123"}


# ---------------------------------------------------------------------------
# 1. Persistent job store — start() wires SQLAlchemy job store
# ---------------------------------------------------------------------------

class TestPersistentJobStore:
    def test_start_creates_sqlalchemy_backed_scheduler(self, isolated_db, monkeypatch):
        """start() must create a BackgroundScheduler with a SQLAlchemy job store."""
        import app.scheduler as sch
        from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore

        created_with: dict = {}

        class _FakeScheduler:
            running = False
            def __init__(self, jobstores=None, job_defaults=None, timezone=None):
                created_with["jobstores"] = jobstores
            def start(self): pass
            def add_job(self, *a, **kw): pass

        monkeypatch.setattr("app.scheduler.BackgroundScheduler", _FakeScheduler)
        sch._scheduler = None
        sch.start()

        assert "default" in created_with["jobstores"]
        assert isinstance(created_with["jobstores"]["default"], SQLAlchemyJobStore)

        sch.stop()  # harmless on fake scheduler

    def test_stop_is_safe_when_scheduler_not_running(self, mock_scheduler):
        from app.scheduler import stop
        mock_scheduler.running = False
        stop()  # must not raise


# ---------------------------------------------------------------------------
# 2. Rate limiting — _rate_key returns "disabled" when rate_limit_enabled=False
# ---------------------------------------------------------------------------

class TestRateLimiting:
    def test_rate_key_disabled_when_feature_off(self, monkeypatch):
        from app.main import _rate_key
        from app.config import settings
        monkeypatch.setattr(settings, "rate_limit_enabled", False)

        fake_request = MagicMock()
        key = _rate_key(fake_request)
        assert key == "disabled"

    def test_rate_key_uses_ip_when_enabled(self, monkeypatch):
        from app.main import _rate_key
        from app.config import settings
        monkeypatch.setattr(settings, "rate_limit_enabled", True)

        fake_request = MagicMock()
        fake_request.client.host = "1.2.3.4"
        # slowapi's get_remote_address reads request.client.host
        with patch("app.main.get_remote_address", return_value="1.2.3.4"):
            key = _rate_key(fake_request)
        assert key == "1.2.3.4"

    def test_webhook_endpoints_accept_requests_with_limiter_disabled(
        self, client, mock_whatsapp, mock_scheduler
    ):
        """With rate_limit_enabled=False the key is always 'disabled' — no real limit fires."""
        r = client.post(
            "/webhooks/shopify/cart-abandoned",
            json={
                "customer": {"first_name": "X", "phone": "+919876543210"},
                "line_items": [],
            },
            headers=HEADERS,
        )
        assert r.status_code == 200


# ---------------------------------------------------------------------------
# 3. Consent capture
# ---------------------------------------------------------------------------

class TestConsentDB:
    def test_record_and_check(self):
        db.record_consent("+919876543210", "brand_a", "checkout_checkbox")
        assert db.has_consent("+919876543210", "brand_a")

    def test_revoke_removes_consent(self):
        db.record_consent("+919876543210", "brand_a", "checkout_checkbox")
        db.revoke_consent("+919876543210", "brand_a")
        assert not db.has_consent("+919876543210", "brand_a")

    def test_no_consent_by_default(self):
        assert not db.has_consent("+919876543210", "brand_a")

    def test_consent_is_brand_scoped(self):
        db.record_consent("+919876543210", "brand_a", "checkout_checkbox")
        assert not db.has_consent("+919876543210", "brand_b")

    def test_has_consent_false_for_empty_phone(self):
        assert not db.has_consent("", "brand_a")

    def test_upsert_overwrites_source(self):
        db.record_consent("+919876543210", "brand_a", "quiz_submit")
        db.record_consent("+919876543210", "brand_a", "checkout_checkbox")
        # Row still exists; no duplicate-key error
        assert db.has_consent("+919876543210", "brand_a")


class TestConsentGateInIntake:
    def test_intake_blocked_when_consent_required_and_missing(
        self, client, mock_whatsapp, mock_scheduler, brand_loader, brand
    ):
        brand["consent_required"] = True
        r = client.post(
            "/webhooks/shopify/cart-abandoned",
            json={
                "customer": {"first_name": "A", "phone": "+919876500001"},
                "line_items": [],
            },
            headers=HEADERS,
        )
        assert r.status_code == 200
        assert r.json()["send_result"]["status"] == "blocked_no_consent"
        assert len(mock_whatsapp.items) == 0

    def test_intake_proceeds_when_consent_given(
        self, client, mock_whatsapp, mock_scheduler, brand_loader, brand
    ):
        brand["consent_required"] = True
        db.record_consent("+919876500002", "brand_a", "checkout_checkbox")
        r = client.post(
            "/webhooks/shopify/cart-abandoned",
            json={
                "customer": {"first_name": "B", "phone": "+919876500002"},
                "line_items": [],
            },
            headers=HEADERS,
        )
        assert r.status_code == 200
        assert r.json()["send_result"]["status"] != "blocked_no_consent"

    def test_intake_proceeds_when_consent_not_required(
        self, client, mock_whatsapp, mock_scheduler
    ):
        r = client.post(
            "/webhooks/shopify/cart-abandoned",
            json={
                "customer": {"first_name": "C", "phone": "+919876543210"},
                "line_items": [],
            },
            headers=HEADERS,
        )
        assert r.status_code == 200
        assert r.json()["send_result"]["status"] != "blocked_no_consent"


class TestConsentWebhook:
    def test_records_consent_via_endpoint(self, client):
        r = client.post(
            "/webhooks/consent",
            json={"phone": "+919876543210", "source": "checkout_checkbox"},
            headers=HEADERS,
        )
        assert r.status_code == 200
        assert r.json()["consented"] is True
        assert db.has_consent("+919876543210", "brand_a")

    def test_normalises_phone_on_consent_endpoint(self, client):
        r = client.post(
            "/webhooks/consent",
            json={"phone": "9876543210", "source": "quiz_submit"},
            headers=HEADERS,
        )
        assert r.status_code == 200
        assert db.has_consent("+919876543210", "brand_a")

    def test_missing_phone_returns_422(self, client):
        r = client.post(
            "/webhooks/consent",
            json={"source": "checkout_checkbox"},
            headers=HEADERS,
        )
        assert r.status_code == 422

    def test_opt_out_revokes_consent(self, client, mock_whatsapp):
        db.record_consent("+919876500003", "brand_a", "checkout_checkbox")
        client.post(
            "/webhooks/whatsapp/opted-out",
            json={"phone": "+919876500003"},
        )
        assert not db.has_consent("+919876500003", "brand_a")


class TestQuizAutoConsent:
    def test_quiz_completion_auto_records_consent(
        self, client, mock_whatsapp, mock_scheduler
    ):
        r = client.post(
            "/webhooks/quiz-completed",
            json={
                "name": "Test",
                "phone": "+919876543210",
                "email": "t@x.com",
                "answers": {"concern": "thinning"},
            },
            headers=HEADERS,
        )
        assert r.status_code == 200
        assert db.has_consent("+919876543210", "brand_a")

    def test_quiz_without_phone_does_not_crash(
        self, client, mock_whatsapp, mock_scheduler
    ):
        r = client.post(
            "/webhooks/quiz-completed",
            json={"name": "Anonymous", "answers": {}},
            headers=HEADERS,
        )
        assert r.status_code == 200


# ---------------------------------------------------------------------------
# 4. Admin endpoints
# ---------------------------------------------------------------------------

class TestAdminEndpoints:
    def _headers(self, key="admin-secret"):
        return {"X-Admin-Key": key}

    def test_list_sequences_requires_admin_key(self, client):
        r = client.get("/admin/sequences")
        assert r.status_code in (401, 503)

    def test_list_sequences_returns_empty_for_new_brand(self, client, monkeypatch):
        from app.config import settings
        monkeypatch.setattr(settings, "admin_api_key", "admin-secret")
        r = client.get("/admin/sequences", headers=self._headers())
        assert r.status_code == 200
        assert r.json()["sequences"] == []

    def test_cancel_sequence(self, client, mock_scheduler, monkeypatch):
        from app.config import settings
        monkeypatch.setattr(settings, "admin_api_key", "admin-secret")

        sid = db.create_sequence("brand_a", "+919876543210", "X", "cart_abandoned", {
            "event_type": "cart_abandoned", "customer_name": "X",
            "customer_phone": "+919876543210", "customer_email": None,
            "cart_items": [], "cart_value": 0.0, "currency": "INR",
            "quiz_answers": {}, "is_repeat_customer": False, "raw": {},
        })

        r = client.post(f"/admin/sequences/{sid}/cancel",
                        headers=self._headers())
        assert r.status_code == 200
        assert r.json()["cancelled"] is True
        assert db.get_sequence(sid)["status"] == "suppressed"

    def test_cancel_nonexistent_sequence_returns_404(self, client, mock_scheduler, monkeypatch):
        from app.config import settings
        monkeypatch.setattr(settings, "admin_api_key", "admin-secret")
        r = client.post("/admin/sequences/99999999/cancel",
                        headers=self._headers())
        assert r.status_code == 404

    def test_suppress_phone(self, client, monkeypatch):
        from app.config import settings
        monkeypatch.setattr(settings, "admin_api_key", "admin-secret")

        db.create_sequence("brand_a", "+919876543210", "X", "cart_abandoned", {
            "event_type": "cart_abandoned", "customer_name": "X",
            "customer_phone": "+919876543210", "customer_email": None,
            "cart_items": [], "cart_value": 0.0, "currency": "INR",
            "quiz_answers": {}, "is_repeat_customer": False, "raw": {},
        })

        r = client.post("/admin/phones/+919876543210/suppress",
                        headers=self._headers())
        assert r.status_code == 200
        assert r.json()["suppressed_sequences"] == 1


# ---------------------------------------------------------------------------
# 5. Dead-retry alerting
# ---------------------------------------------------------------------------

class TestDeadRetryAlert:
    def test_sentry_capture_called_when_sentry_initialized(self, monkeypatch):
        captured = []
        mock_sentry = MagicMock()
        mock_sentry.is_initialized.return_value = True
        mock_sentry.capture_message.side_effect = lambda *a, **kw: captured.append(kw)
        monkeypatch.setitem(__import__("sys").modules, "sentry_sdk", mock_sentry)

        from app.scheduler import _alert_dead_retries
        _alert_dead_retries([{"id": 1, "phone": "+919876543210", "channel": "whatsapp"}])
        assert len(captured) == 1

    def test_alert_skips_gracefully_when_sentry_not_configured(self):
        from app.scheduler import _alert_dead_retries
        # Should not raise even when sentry_sdk is not initialized
        _alert_dead_retries([{"id": 1, "phone": "+919876543210", "channel": "whatsapp"}])

    def test_retry_processor_triggers_alert_on_dead_items(
        self, mock_whatsapp, mock_sendgrid, monkeypatch
    ):
        alerted: list = []
        monkeypatch.setattr("app.scheduler._alert_dead_retries",
                            lambda items: alerted.extend(items))

        # Insert item with attempts=3, status='pending', due immediately.
        # _retry_processor_job will compute attempts+1=4 → advance_retry(id,4) → dead.
        rid = db.add_retry_item(None, 0, "whatsapp", "+919876543210", "test msg")
        from app.db import DB_PATH
        import sqlite3
        conn = sqlite3.connect(DB_PATH)
        conn.execute(
            "UPDATE retry_queue SET attempts=3, next_retry_at='2000-01-01T00:00:00' WHERE id=?",
            (rid,),
        )
        conn.commit()
        conn.close()

        mock_whatsapp.force_status = "error"
        from app.scheduler import _retry_processor_job
        _retry_processor_job()

        assert len(alerted) == 1
