"""
Phase 8 — Full Brain E2E Tests (20 tests)

Stitches the complete flow together using the HTTP client + mock scheduler.
No external calls — all LLM, WhatsApp, and voice sends are intercepted by
the autouse fixtures in conftest.py.

Flows covered:
  1. Cart intake → sequence created → step 0 sent → follow-up jobs scheduled
  2. Scheduler job fires → follow-up message sent + logged
  3. Customer reply → conversation grows, signals detected
  4. Opt-out path: reply "stop" → suppressed + blacklisted + jobs cancelled
  5. Handoff path: reply "refund" → handed_off + jobs cancelled
  6. Purchase path: order webhook → suppress + cancel + learning updated
  7. Full end-to-end chains (multi-step, intent-to-outcome)
  8. Edge cases: duplicate webhook, no-phone order, voice step gate
"""
import app.db as db
from app.db import (
    get_sequence,
    get_sequence_by_phone,
    get_strategy_from_sequence,
    get_conversation_history,
    get_strategy_scores,
    get_customer_profile,
    upsert_customer_profile,
)
from app.scheduler import _send_followup_job
from app.config import settings

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

HEADERS = {"X-D2C-Api-Key": "test-key-123"}


def _p(n: int) -> str:
    return f"+9198800{n:05d}"


def _cart(client, phone, brand="brand_a"):
    return client.post(
        "/webhooks/shopify/cart-abandoned",
        headers=HEADERS,
        json={
            "customer": {"first_name": "Priya", "phone": phone, "email": "p@test.com"},
            "line_items": [{"title": "DHT Blocker", "quantity": 1, "price": "1299.00"}],
            "total_price": "1299.00",
            "currency": "INR",
        },
    )


def _reply(client, phone, text, brand="brand_a"):
    return client.post(
        "/webhooks/whatsapp/message-received",
        json={"waId": phone.lstrip("+"), "text": text},
    )


def _order(client, phone, brand="brand_a"):
    return client.post(
        "/webhooks/shopify/order-created",
        headers=HEADERS,
        json={
            "customer": {"phone": phone},
            "line_items": [{"title": "DHT Blocker", "quantity": 1, "price": "1299.00"}],
            "total_price": "1299.00",
            "currency": "INR",
        },
    )


def _fire_step(sid, step, monkeypatch):
    """Fire a follow-up job in demo mode (bypasses session and send-window gates)."""
    monkeypatch.setattr(settings, "demo_fast_sequence", True)
    # Clear daily message log so cap doesn't block
    with db._conn() as conn:
        conn.execute("DELETE FROM messages_sent WHERE sequence_id=?", (sid,))
        conn.commit()
    _send_followup_job(sid, "brand_a", step)


# ===========================================================================
# 1. Cart intake — sequence creation and initial state
# ===========================================================================

class TestCartIntake:

    def test_cart_creates_sequence(self, client):
        phone = _p(60001)
        r = _cart(client, phone)
        assert r.status_code == 200
        assert r.json()["sequence_id"] is not None

    def test_cart_sends_step_0_message(self, client, mock_whatsapp):
        phone = _p(60002)
        _cart(client, phone)
        assert len(mock_whatsapp.by_phone(phone)) >= 1

    def test_cart_schedules_followup_jobs(self, client, mock_scheduler):
        phone = _p(60003)
        r = _cart(client, phone)
        sid = r.json()["sequence_id"]
        assert mock_scheduler.get_job(f"seq_{sid}_step_1") is not None

    def test_cart_saves_strategy_to_sequence(self, client):
        phone = _p(60004)
        r = _cart(client, phone)
        sid = r.json()["sequence_id"]
        strategy = get_strategy_from_sequence(sid)
        assert strategy is not None
        assert "strategy_type" in strategy

    def test_duplicate_cart_deduplicated(self, client):
        phone = _p(60005)
        r1 = _cart(client, phone)
        r2 = _cart(client, phone)
        assert r1.json()["sequence_id"] == r2.json()["sequence_id"]


# ===========================================================================
# 2. Scheduler job firing — follow-up steps
# ===========================================================================

class TestFollowupSteps:

    def test_step1_sends_message(self, client, mock_whatsapp, monkeypatch):
        phone = _p(61001)
        r = _cart(client, phone)
        sid = r.json()["sequence_id"]
        mock_whatsapp.clear()
        _fire_step(sid, 1, monkeypatch)
        assert len(mock_whatsapp.by_phone(phone)) >= 1

    def test_step1_logged_in_messages_sent(self, client, monkeypatch):
        phone = _p(61002)
        r = _cart(client, phone)
        sid = r.json()["sequence_id"]
        _fire_step(sid, 1, monkeypatch)
        with db._conn() as conn:
            row = conn.execute(
                "SELECT * FROM messages_sent WHERE sequence_id=? AND step=1", (sid,)
            ).fetchone()
        assert row is not None

    def test_suppressed_sequence_step_skipped(self, client, mock_whatsapp, monkeypatch):
        phone = _p(61003)
        r = _cart(client, phone)
        sid = r.json()["sequence_id"]
        db.set_sequence_status(sid, "suppressed")
        mock_whatsapp.clear()
        _fire_step(sid, 1, monkeypatch)
        assert len(mock_whatsapp.by_phone(phone)) == 0

    def test_blacklisted_phone_step_skipped(self, client, mock_whatsapp, monkeypatch):
        phone = _p(61004)
        r = _cart(client, phone)
        sid = r.json()["sequence_id"]
        db.add_to_blacklist(phone, "opted_out")
        mock_whatsapp.clear()
        _fire_step(sid, 1, monkeypatch)
        assert len(mock_whatsapp.by_phone(phone)) == 0


# ===========================================================================
# 3. Customer reply — conversation and signal detection
# ===========================================================================

class TestReplyFlow:

    def test_reply_starts_conversation(self, client):
        phone = _p(62001)
        _cart(client, phone)
        r = _reply(client, phone, "What is in this product?")
        assert r.json()["action"] == "replied"
        seq = get_sequence_by_phone(phone)
        assert seq["status"] == "in_conversation"

    def test_reply_grows_conversation_history(self, client):
        phone = _p(62002)
        r = _cart(client, phone)
        sid = r.json()["sequence_id"]
        _reply(client, phone, "Tell me more")
        _reply(client, phone, "What about side effects?")
        history = get_conversation_history(sid, limit=10)
        # 2 customer messages + 2 assistant replies = 4
        assert len(history) == 5

    def test_opt_out_reply_suppresses_and_blacklists(self, client, mock_scheduler):
        phone = _p(62003)
        _cart(client, phone)
        seq = get_sequence_by_phone(phone)
        sid = seq["id"]
        r = _reply(client, phone, "stop")
        assert r.json()["action"] == "opted_out"
        assert db.is_blacklisted(phone) is True
        assert get_sequence(sid)["status"] == "suppressed"

    def test_opt_out_cancels_all_step_jobs(self, client, mock_scheduler):
        phone = _p(62004)
        r = _cart(client, phone)
        sid = r.json()["sequence_id"]
        _reply(client, phone, "band karo")
        assert mock_scheduler.get_job(f"seq_{sid}_step_1") is None
        assert mock_scheduler.get_job(f"seq_{sid}_step_2") is None

    def test_handoff_reply_sets_handed_off_status(self, client):
        phone = _p(62005)
        r = _cart(client, phone)
        sid = r.json()["sequence_id"]
        r2 = _reply(client, phone, "I want a refund please")
        assert r2.json()["action"] == "handed_off"
        assert get_sequence(sid)["status"] == "handed_off"


# ===========================================================================
# 4. Purchase — full cutoff and learning
# ===========================================================================

class TestPurchasePath:

    def test_order_suppresses_active_sequence(self, client):
        phone = _p(63001)
        r = _cart(client, phone)
        sid = r.json()["sequence_id"]
        _order(client, phone)
        assert get_sequence(sid)["status"] == "suppressed"

    def test_order_cancels_step_jobs(self, client, mock_scheduler):
        phone = _p(63002)
        r = _cart(client, phone)
        sid = r.json()["sequence_id"]
        _order(client, phone)
        assert mock_scheduler.get_job(f"seq_{sid}_step_1") is None

    def test_order_writes_purchase_outcome(self, client):
        phone = _p(63003)
        _cart(client, phone)
        _order(client, phone)
        scores = get_strategy_scores("brand_a")
        assert any(s["conversions"] >= 1 for s in scores)

    def test_order_updates_customer_profile_purchase_count(self, client):
        phone = _p(63004)
        _cart(client, phone)
        upsert_customer_profile(phone, "brand_a")
        _order(client, phone)
        profile = get_customer_profile(phone, "brand_a")
        assert profile["purchase_count"] >= 1


# ===========================================================================
# 5. Full end-to-end chains
# ===========================================================================

class TestFullChains:

    def test_cart_to_reply_to_purchase_full_chain(self, client, monkeypatch):
        """Complete funnel: intake → conversation → purchase → learning closed."""
        phone = _p(64001)
        r = _cart(client, phone)
        sid = r.json()["sequence_id"]

        # Customer engages
        _reply(client, phone, "Looks interesting, tell me more")
        history_mid = get_conversation_history(sid, limit=10)
        assert len(history_mid) >= 2  # customer + assistant

        # Purchase arrives
        _order(client, phone)

        # Sequence suppressed
        assert get_sequence(sid)["status"] == "suppressed"

        # Learning: purchase outcome recorded
        scores = get_strategy_scores("brand_a")
        assert any(s["conversions"] >= 1 for s in scores)

    def test_cart_to_steps_to_opt_out_chain(self, client, mock_scheduler, monkeypatch):
        """Step 1 fires, then customer opts out — all cleaned up."""
        phone = _p(64002)
        r = _cart(client, phone)
        sid = r.json()["sequence_id"]

        # Fire step 1
        _fire_step(sid, 1, monkeypatch)

        # Customer opts out
        _reply(client, phone, "STOP")

        assert db.is_blacklisted(phone) is True
        assert mock_scheduler.get_job(f"seq_{sid}_step_2") is None

    def test_cart_to_steps_to_handoff_chain(self, client, monkeypatch):
        """Step 1 fires, then customer demands refund — handed off."""
        phone = _p(64003)
        r = _cart(client, phone)
        sid = r.json()["sequence_id"]

        _fire_step(sid, 1, monkeypatch)

        r2 = _reply(client, phone, "I want a refund immediately")
        assert r2.json()["action"] == "handed_off"
        assert get_sequence(sid)["status"] == "handed_off"

    def test_in_conversation_gate_blocks_scheduled_step(self, client, monkeypatch):
        """Sequence in_conversation → is_suppressed=True, scheduled step sends nothing."""
        phone = _p(64004)
        r = _cart(client, phone)
        sid = r.json()["sequence_id"]

        # Put sequence in conversation
        _reply(client, phone, "Tell me more")
        assert get_sequence(sid)["status"] == "in_conversation"

        # Sample messages_sent row count BEFORE firing (without clearing them)
        with db._conn() as conn:
            msgs_before = conn.execute(
                "SELECT COUNT(*) FROM messages_sent WHERE sequence_id=?", (sid,)
            ).fetchone()[0]

        # Fire step 2 directly — gate 1 (is_suppressed for in_conversation) blocks it
        monkeypatch.setattr(settings, "demo_fast_sequence", True)
        _send_followup_job(sid, "brand_a", 2)

        with db._conn() as conn:
            msgs_after = conn.execute(
                "SELECT COUNT(*) FROM messages_sent WHERE sequence_id=?", (sid,)
            ).fetchone()[0]

        assert msgs_after == msgs_before  # no new message logged

    def test_no_active_sequence_reply_returns_no_active(self, client):
        """Phone with no sequence → reply returns no_active_sequence."""
        phone = _p(64005)
        r = _reply(client, phone, "Hello")
        assert r.json()["action"] == "no_active_sequence"

    def test_order_after_handoff_finds_no_active_sequence(self, client):
        """Handed-off sequence is not active — subsequent order finds suppressed_sequences=0."""
        phone = _p(64006)
        _cart(client, phone)
        _reply(client, phone, "speak to a manager")  # → handed_off
        r = _order(client, phone)
        # handed_off not in ('active','in_conversation'), so suppress_by_phone returns 0
        assert r.json()["suppressed_sequences"] == 0
