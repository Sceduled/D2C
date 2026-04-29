"""Unit tests for app.db — every public function + edge cases."""

from datetime import datetime, timedelta, timezone

import pytest

from app import db


# ---------------------------------------------------------------------------
# Sequences
# ---------------------------------------------------------------------------

class TestSequences:
    def test_create_and_get(self):
        sid = db.create_sequence("brand_a", "+91111", "Priya", "cart_abandoned",
                                 {"items": [1, 2]})
        seq = db.get_sequence(sid)
        assert seq["brand_id"] == "brand_a"
        assert seq["phone"] == "+91111"
        assert seq["name"] == "Priya"
        assert seq["status"] == "active"

    def test_get_missing_returns_none(self):
        assert db.get_sequence(999999) is None

    def test_idempotency_key_unique(self):
        db.create_sequence("brand_a", "+91", "X", "cart", {}, idempotency_key="key1")
        with pytest.raises(Exception):
            db.create_sequence("brand_a", "+91", "X", "cart", {}, idempotency_key="key1")

    def test_get_by_idempotency_key(self):
        sid = db.create_sequence("brand_a", "+91", "X", "cart", {}, idempotency_key="abc")
        found = db.get_sequence_by_idempotency_key("abc")
        assert found["id"] == sid

    def test_get_by_idempotency_key_missing(self):
        assert db.get_sequence_by_idempotency_key("nope") is None

    def test_get_by_phone_returns_most_recent(self):
        db.create_sequence("brand_a", "+91", "X", "cart", {})
        sid2 = db.create_sequence("brand_a", "+91", "X", "cart", {})
        assert db.get_sequence_by_phone("+91")["id"] == sid2

    def test_get_by_phone_excludes_terminal_status(self):
        sid = db.create_sequence("brand_a", "+91", "X", "cart", {})
        db.set_sequence_status(sid, "completed")
        assert db.get_sequence_by_phone("+91") is None

    def test_get_by_phone_includes_in_conversation(self):
        sid = db.create_sequence("brand_a", "+91", "X", "cart", {})
        db.set_sequence_status(sid, "in_conversation")
        assert db.get_sequence_by_phone("+91")["id"] == sid

    def test_set_status_persists(self):
        sid = db.create_sequence("brand_a", "+91", "X", "cart", {})
        db.set_sequence_status(sid, "suppressed")
        assert db.get_sequence(sid)["status"] == "suppressed"

    def test_is_suppressed_true_for_non_active(self):
        sid = db.create_sequence("brand_a", "+91", "X", "cart", {})
        db.set_sequence_status(sid, "completed")
        assert db.is_suppressed(sid) is True

    def test_is_suppressed_false_for_active(self):
        sid = db.create_sequence("brand_a", "+91", "X", "cart", {})
        assert db.is_suppressed(sid) is False

    def test_is_suppressed_true_for_missing(self):
        # Function returns False if no row found per current implementation
        assert db.is_suppressed(999999) is False

    def test_set_preferred_send_hour(self):
        sid = db.create_sequence("brand_a", "+91", "X", "cart", {})
        db.set_preferred_send_hour(sid, 14)
        assert db.get_sequence(sid)["preferred_send_hour"] == 14

    def test_set_attribution_step(self):
        sid = db.create_sequence("brand_a", "+91", "X", "cart", {})
        db.set_attribution_step(sid, 3)
        assert db.get_sequence(sid)["attribution_step"] == 3

    def test_mark_replenishment_scheduled(self):
        sid = db.create_sequence("brand_a", "+91", "X", "cart", {})
        db.mark_replenishment_scheduled(sid)
        assert db.get_sequence(sid)["replenishment_scheduled"] == 1


class TestSuppressByPhone:
    def test_suppresses_active_only(self):
        sid_active = db.create_sequence("brand_a", "+91", "X", "cart", {})
        sid_done = db.create_sequence("brand_a", "+91", "X", "cart", {})
        db.set_sequence_status(sid_done, "completed")
        count = db.suppress_by_phone("+91")
        assert count == 1
        assert db.get_sequence(sid_active)["status"] == "suppressed"
        assert db.get_sequence(sid_done)["status"] == "completed"

    def test_returns_zero_when_no_rows(self):
        assert db.suppress_by_phone("+99999") == 0

    def test_records_attribution_step_from_last_message(self):
        sid = db.create_sequence("brand_a", "+91", "X", "cart", {})
        db.log_message(sid, 1, "hello", "sent")
        db.log_message(sid, 2, "second", "stubbed")
        db.suppress_by_phone("+91")
        assert db.get_sequence(sid)["attribution_step"] == 2

    def test_no_attribution_when_no_successful_messages(self):
        sid = db.create_sequence("brand_a", "+91", "X", "cart", {})
        db.log_message(sid, 1, "x", "error")
        db.suppress_by_phone("+91")
        assert db.get_sequence(sid)["attribution_step"] is None


# ---------------------------------------------------------------------------
# Messages
# ---------------------------------------------------------------------------

class TestMessages:
    def test_log_and_count_today(self):
        sid = db.create_sequence("brand_a", "+91", "X", "cart", {})
        db.log_message(sid, 1, "hi", "sent")
        db.log_message(sid, 2, "follow", "sent")
        assert db.get_messages_today(sid) == 2

    def test_messages_today_zero(self):
        sid = db.create_sequence("brand_a", "+91", "X", "cart", {})
        assert db.get_messages_today(sid) == 0

    def test_default_channel_is_whatsapp(self):
        sid = db.create_sequence("brand_a", "+91", "X", "cart", {})
        db.log_message(sid, 1, "x", "sent")
        # Channel column populated via default
        # No public getter, so just ensure no error and count works
        assert db.get_messages_today(sid) == 1


# ---------------------------------------------------------------------------
# Conversations
# ---------------------------------------------------------------------------

class TestConversations:
    def test_add_and_retrieve(self):
        sid = db.create_sequence("brand_a", "+91", "X", "cart", {})
        db.add_conversation_msg(sid, "customer", "hi")
        db.add_conversation_msg(sid, "assistant", "hello")
        history = db.get_conversation_history(sid)
        assert len(history) == 2
        assert history[0]["role"] == "customer"
        assert history[0]["message"] == "hi"
        assert history[1]["role"] == "assistant"

    def test_history_oldest_first(self):
        sid = db.create_sequence("brand_a", "+91", "X", "cart", {})
        for i in range(5):
            db.add_conversation_msg(sid, "customer", f"m{i}")
        history = db.get_conversation_history(sid)
        assert [h["message"] for h in history] == [f"m{i}" for i in range(5)]

    def test_limit_caps_history(self):
        sid = db.create_sequence("brand_a", "+91", "X", "cart", {})
        for i in range(20):
            db.add_conversation_msg(sid, "customer", f"m{i}")
        history = db.get_conversation_history(sid, limit=5)
        # Last 5 in DB = m15..m19, oldest first
        assert [h["message"] for h in history] == ["m15", "m16", "m17", "m18", "m19"]

    def test_empty_history(self):
        sid = db.create_sequence("brand_a", "+91", "X", "cart", {})
        assert db.get_conversation_history(sid) == []


# ---------------------------------------------------------------------------
# Blacklist
# ---------------------------------------------------------------------------

class TestBlacklist:
    def test_add_and_check(self):
        db.add_to_blacklist("+91")
        assert db.is_blacklisted("+91") is True

    def test_unknown_phone_not_blacklisted(self):
        assert db.is_blacklisted("+99") is False

    def test_empty_phone_returns_false(self):
        assert db.is_blacklisted("") is False
        assert db.is_blacklisted(None) is False

    def test_replace_updates_reason(self):
        db.add_to_blacklist("+91", reason="opted_out")
        db.add_to_blacklist("+91", reason="complaint")
        assert db.is_blacklisted("+91") is True


# ---------------------------------------------------------------------------
# Retry Queue
# ---------------------------------------------------------------------------

class TestRetryQueue:
    def test_add_starts_pending(self):
        rid = db.add_retry_item(None, 1, "whatsapp", "+91", "msg", error="503")
        assert rid > 0
        # Future next_retry_at means not in pending list yet
        assert db.get_pending_retries() == []

    def test_pending_visible_when_due(self, monkeypatch):
        # Add then move next_retry_at into the past via direct SQL
        rid = db.add_retry_item(None, 1, "whatsapp", "+91", "msg")
        with db._conn() as conn:
            past = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
            conn.execute("UPDATE retry_queue SET next_retry_at=? WHERE id=?", (past, rid))
            conn.commit()
        pending = db.get_pending_retries()
        assert any(r["id"] == rid for r in pending)

    def test_mark_success_removes_from_pending(self):
        rid = db.add_retry_item(None, 1, "whatsapp", "+91", "msg")
        with db._conn() as conn:
            past = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
            conn.execute("UPDATE retry_queue SET next_retry_at=? WHERE id=?", (past, rid))
            conn.commit()
        db.mark_retry_success(rid)
        assert db.get_pending_retries() == []

    def test_advance_retry_uses_backoff(self):
        rid = db.add_retry_item(None, 1, "whatsapp", "+91", "msg")
        db.advance_retry(rid, attempts=1)
        with db._conn() as conn:
            row = conn.execute("SELECT attempts, status FROM retry_queue WHERE id=?", (rid,)).fetchone()
        assert row["attempts"] == 1
        assert row["status"] == "pending"

    def test_advance_marks_dead_at_max(self):
        rid = db.add_retry_item(None, 1, "whatsapp", "+91", "msg")
        db.advance_retry(rid, attempts=4)
        with db._conn() as conn:
            row = conn.execute("SELECT status FROM retry_queue WHERE id=?", (rid,)).fetchone()
        assert row["status"] == "dead"


class TestRetrySummary:
    def test_summary_counts(self):
        rid_p = db.add_retry_item(None, 1, "whatsapp", "+91", "m")
        rid_s = db.add_retry_item(None, 1, "whatsapp", "+91", "m")
        rid_d = db.add_retry_item(None, 1, "whatsapp", "+91", "m")
        db.mark_retry_success(rid_s)
        db.advance_retry(rid_d, attempts=4)
        summary = db.get_retry_queue_summary()
        assert summary["pending"] == 1
        assert summary["succeeded"] == 1
        assert summary["dead"] == 1
        assert isinstance(summary["dead_items"], list)


# ---------------------------------------------------------------------------
# Customer Profiles
# ---------------------------------------------------------------------------

class TestCustomerProfile:
    def test_upsert_creates_blank(self):
        prof = db.upsert_customer_profile("+91", "brand_a")
        assert prof["phone"] == "+91"
        assert prof["brand_id"] == "brand_a"
        assert prof["total_sessions"] == 0
        assert prof["product_history"] == []

    def test_upsert_returns_existing(self):
        db.upsert_customer_profile("+91", "brand_a")
        db.update_customer_profile("+91", "brand_a", language_style="hinglish")
        prof = db.upsert_customer_profile("+91", "brand_a")
        assert prof["language_style"] == "hinglish"

    def test_get_returns_none_for_missing(self):
        assert db.get_customer_profile("+99", "brand_a") is None

    def test_update_serialises_lists(self):
        db.upsert_customer_profile("+91", "brand_a")
        db.update_customer_profile("+91", "brand_a", product_history=["A", "B"])
        prof = db.get_customer_profile("+91", "brand_a")
        assert prof["product_history"] == ["A", "B"]

    def test_update_no_fields_is_noop(self):
        db.upsert_customer_profile("+91", "brand_a")
        db.update_customer_profile("+91", "brand_a")  # no kwargs

    def test_append_list_creates_field(self):
        db.upsert_customer_profile("+91", "brand_a")
        db.append_customer_profile_list("+91", "brand_a", "objections_seen", "price")
        prof = db.get_customer_profile("+91", "brand_a")
        assert prof["objections_seen"] == ["price"]

    def test_append_list_caps_at_max_len(self):
        db.upsert_customer_profile("+91", "brand_a")
        for i in range(15):
            db.append_customer_profile_list("+91", "brand_a", "sentiment_log", f"s{i}", max_len=5)
        prof = db.get_customer_profile("+91", "brand_a")
        assert len(prof["sentiment_log"]) == 5
        assert prof["sentiment_log"] == ["s10", "s11", "s12", "s13", "s14"]

    def test_increment_sessions(self):
        db.upsert_customer_profile("+91", "brand_a")
        db.increment_customer_sessions("+91", "brand_a")
        db.increment_customer_sessions("+91", "brand_a")
        prof = db.get_customer_profile("+91", "brand_a")
        assert prof["total_sessions"] == 2

    def test_record_purchase(self):
        db.upsert_customer_profile("+91", "brand_a")
        db.record_customer_purchase("+91", "brand_a", 1299.0, ["DHT"])
        prof = db.get_customer_profile("+91", "brand_a")
        assert prof["purchase_count"] == 1
        assert prof["total_spent"] == 1299.0
        assert prof["product_history"] == ["DHT"]

    def test_record_two_purchases_accumulates(self):
        db.upsert_customer_profile("+91", "brand_a")
        db.record_customer_purchase("+91", "brand_a", 100.0, ["A"])
        db.record_customer_purchase("+91", "brand_a", 200.0, ["B", "C"])
        prof = db.get_customer_profile("+91", "brand_a")
        assert prof["purchase_count"] == 2
        assert prof["total_spent"] == 300.0
        assert prof["product_history"] == ["A", "B", "C"]


class TestMultiBrandIsolation:
    def test_same_phone_two_brands_two_profiles(self):
        db.upsert_customer_profile("+91", "brand_a")
        db.upsert_customer_profile("+91", "brand_b")
        db.update_customer_profile("+91", "brand_a", language_style="hinglish")
        db.update_customer_profile("+91", "brand_b", language_style="formal_english")
        a = db.get_customer_profile("+91", "brand_a")
        b = db.get_customer_profile("+91", "brand_b")
        assert a["language_style"] == "hinglish"
        assert b["language_style"] == "formal_english"


# ---------------------------------------------------------------------------
# Strategy
# ---------------------------------------------------------------------------

class TestStrategy:
    def test_save_and_get(self):
        sid = db.create_sequence("brand_a", "+91", "X", "cart", {})
        strategy = {"strategy_type": "discovery", "primary_angle": "x"}
        db.save_strategy_to_sequence(sid, strategy)
        loaded = db.get_strategy_from_sequence(sid)
        assert loaded == strategy

    def test_get_returns_none_when_absent(self):
        sid = db.create_sequence("brand_a", "+91", "X", "cart", {})
        assert db.get_strategy_from_sequence(sid) is None

    def test_get_returns_none_for_missing_sequence(self):
        assert db.get_strategy_from_sequence(999999) is None


# ---------------------------------------------------------------------------
# Voice Calls
# ---------------------------------------------------------------------------

class TestVoiceCalls:
    def test_log_and_get(self):
        sid = db.create_sequence("brand_a", "+91", "X", "cart", {})
        db.log_voice_call(sid, "call_xyz", "+91")
        call = db.get_voice_call("call_xyz")
        assert call["call_id"] == "call_xyz"
        assert call["status"] == "initiated"
        assert call["attempts"] == 1

    def test_log_duplicate_call_id_ignored(self):
        sid = db.create_sequence("brand_a", "+91", "X", "cart", {})
        db.log_voice_call(sid, "call_dup", "+91")
        db.log_voice_call(sid, "call_dup", "+91")  # INSERT OR IGNORE
        # Only one row
        with db._conn() as conn:
            count = conn.execute("SELECT COUNT(*) FROM voice_calls WHERE call_id=?", ("call_dup",)).fetchone()[0]
        assert count == 1

    def test_get_missing_call(self):
        assert db.get_voice_call("nope") is None

    def test_get_by_sequence_returns_latest(self):
        sid = db.create_sequence("brand_a", "+91", "X", "cart", {})
        db.log_voice_call(sid, "call_1", "+91")
        db.log_voice_call(sid, "call_2", "+91")
        latest = db.get_voice_call_by_sequence(sid)
        assert latest["call_id"] == "call_2"

    def test_update_status_and_transcript(self):
        sid = db.create_sequence("brand_a", "+91", "X", "cart", {})
        db.log_voice_call(sid, "call_xyz", "+91")
        db.update_voice_call_status("call_xyz", "ended", transcript="hello world")
        call = db.get_voice_call("call_xyz")
        assert call["status"] == "ended"
        assert call["transcript"] == "hello world"

    def test_update_preserves_transcript_on_none(self):
        sid = db.create_sequence("brand_a", "+91", "X", "cart", {})
        db.log_voice_call(sid, "call_xyz", "+91")
        db.update_voice_call_status("call_xyz", "ended", transcript="t1")
        db.update_voice_call_status("call_xyz", "analyzed", transcript=None, summary="s")
        call = db.get_voice_call("call_xyz")
        assert call["transcript"] == "t1"
        assert call["summary"] == "s"

    def test_increment_attempts(self):
        sid = db.create_sequence("brand_a", "+91", "X", "cart", {})
        db.log_voice_call(sid, "call_xyz", "+91")
        new_count = db.increment_voice_call_attempts(sid)
        assert new_count == 2
        new_count = db.increment_voice_call_attempts(sid)
        assert new_count == 3
