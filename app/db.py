"""
Dual-mode data store — SQLite (default / tests) and PostgreSQL (production).
Set DATABASE_URL env-var to switch to PostgreSQL.

Tables: sequences, messages_sent, conversations, blacklist, retry_queue,
        customer_profiles, voice_calls, consents,
        strategy_outcomes, successful_conversations,
        handoffs, hot_lead_signals
"""

import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path(__file__).parent.parent / "data" / "sequences.db"


def _pg_mode() -> bool:
    from app.config import settings
    return bool(settings.database_url)


# ---------------------------------------------------------------------------
# PostgreSQL thin-wrapper (keeps the _conn() interface uniform)
# ---------------------------------------------------------------------------

class _PgRow(dict):
    """dict-like row that also supports integer indexing (like sqlite3.Row)."""
    def __getitem__(self, key):
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


class _PgResult:
    def __init__(self, cursor):
        self._cur = cursor

    def fetchone(self):
        try:
            row = self._cur.fetchone()
        except Exception:
            return None
        return _PgRow(row) if row else None

    def fetchall(self):
        try:
            rows = self._cur.fetchall()
        except Exception:
            return []
        return [_PgRow(r) for r in (rows or [])]

    @property
    def rowcount(self):
        return self._cur.rowcount

    @property
    def lastrowid(self):
        return None  # callers use RETURNING id in PG mode


class _PgConn:
    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql: str, params=()):
        import psycopg2.extras

        cur = self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        pg_sql = sql.replace("?", "%s")

        # INSERT OR IGNORE INTO → INSERT INTO ... ON CONFLICT DO NOTHING
        if re.search(r"\bINSERT\s+OR\s+IGNORE\b", pg_sql, re.IGNORECASE):
            pg_sql = re.sub(r"\bINSERT\s+OR\s+IGNORE\s+INTO\b",
                            "INSERT INTO", pg_sql, flags=re.IGNORECASE)
            pg_sql = pg_sql.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"

        # DATE(col) = %s → LEFT(col, 10) = %s  (ISO-text timestamps)
        pg_sql = re.sub(r"\bDATE\((\w+)\)\b", r"LEFT(\1, 10)", pg_sql)

        cur.execute(pg_sql, params if params else None)
        return _PgResult(cur)

    def commit(self):
        self._conn.commit()


@contextmanager
def _conn():
    if _pg_mode():
        import psycopg2
        from app.config import settings
        raw = psycopg2.connect(settings.database_url)
        raw.autocommit = False
        try:
            yield _PgConn(raw)
        finally:
            raw.close()
    else:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# Schema init
# ---------------------------------------------------------------------------

_TABLES_SQLITE = [
    """CREATE TABLE IF NOT EXISTS sequences (
        id                      INTEGER PRIMARY KEY AUTOINCREMENT,
        brand_id                TEXT    NOT NULL,
        phone                   TEXT,
        name                    TEXT,
        intent_event            TEXT,
        intent_json             TEXT,
        status                  TEXT    DEFAULT 'active',
        idempotency_key         TEXT    UNIQUE,
        variant                 TEXT    DEFAULT 'control',
        preferred_send_hour     INTEGER,
        attribution_step        INTEGER,
        replenishment_scheduled INTEGER DEFAULT 0,
        strategy_json           TEXT,
        created_at              TEXT    NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS messages_sent (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        sequence_id INTEGER NOT NULL REFERENCES sequences(id),
        step        INTEGER NOT NULL,
        message     TEXT,
        send_status TEXT,
        channel     TEXT    DEFAULT 'whatsapp',
        sent_at     TEXT    NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS blacklist (
        phone       TEXT PRIMARY KEY,
        reason      TEXT,
        sequence_id INTEGER,
        raw_message TEXT,
        created_at  TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS conversations (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        sequence_id INTEGER NOT NULL REFERENCES sequences(id),
        role        TEXT    NOT NULL,
        message     TEXT    NOT NULL,
        created_at  TEXT    NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS customer_profiles (
        phone              TEXT    NOT NULL,
        brand_id           TEXT    NOT NULL,
        total_sessions     INTEGER DEFAULT 0,
        purchase_count     INTEGER DEFAULT 0,
        total_spent        REAL    DEFAULT 0,
        product_history    TEXT    DEFAULT '[]',
        objections_seen    TEXT    DEFAULT '[]',
        sentiment_log      TEXT    DEFAULT '[]',
        language_style     TEXT    DEFAULT 'indian_english',
        preferred_hour     INTEGER,
        what_worked        TEXT,
        what_didnt_work    TEXT,
        last_session_brief TEXT,
        last_seen_at       TEXT,
        created_at         TEXT    NOT NULL,
        updated_at         TEXT    NOT NULL,
        PRIMARY KEY (phone, brand_id)
    )""",
    """CREATE TABLE IF NOT EXISTS voice_calls (
        id                   INTEGER PRIMARY KEY AUTOINCREMENT,
        sequence_id          INTEGER REFERENCES sequences(id),
        call_id              TEXT    UNIQUE,
        phone                TEXT,
        status               TEXT    DEFAULT 'initiated',
        attempts             INTEGER DEFAULT 1,
        transcript           TEXT,
        summary              TEXT,
        disconnection_reason TEXT,
        created_at           TEXT    NOT NULL,
        updated_at           TEXT    NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS retry_queue (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        sequence_id  INTEGER REFERENCES sequences(id),
        step         INTEGER,
        channel      TEXT,
        phone        TEXT,
        message      TEXT,
        attempts     INTEGER DEFAULT 0,
        max_attempts INTEGER DEFAULT 4,
        next_retry_at TEXT NOT NULL,
        status       TEXT    DEFAULT 'pending',
        error_log    TEXT,
        created_at   TEXT    NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS consents (
        phone      TEXT NOT NULL,
        brand_id   TEXT NOT NULL,
        source     TEXT NOT NULL DEFAULT 'unknown',
        created_at TEXT NOT NULL,
        PRIMARY KEY (phone, brand_id)
    )""",
    # Learning layer 1 — strategy outcome tracking
    """CREATE TABLE IF NOT EXISTS strategy_outcomes (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        brand_id         TEXT    NOT NULL,
        strategy_type    TEXT    NOT NULL,
        customer_segment TEXT    NOT NULL DEFAULT 'unknown',
        outcome          TEXT    NOT NULL,
        attribution_step INTEGER,
        sequence_id      INTEGER REFERENCES sequences(id),
        created_at       TEXT    NOT NULL
    )""",
    # Learning layer 2 — store successful conversations as few-shot examples
    """CREATE TABLE IF NOT EXISTS successful_conversations (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        brand_id         TEXT    NOT NULL,
        strategy_type    TEXT    NOT NULL,
        customer_segment TEXT    NOT NULL DEFAULT 'unknown',
        conversation     TEXT    NOT NULL,
        outcome          TEXT    NOT NULL DEFAULT 'purchase',
        created_at       TEXT    NOT NULL
    )""",
    # Handoff audit trail
    """CREATE TABLE IF NOT EXISTS handoffs (
        id                  INTEGER PRIMARY KEY AUTOINCREMENT,
        sequence_id         INTEGER REFERENCES sequences(id),
        trigger_phrase      TEXT,
        conversation_brief  TEXT,
        created_at          TEXT NOT NULL
    )""",
    # Hot lead signals (buying intent detected mid-conversation)
    """CREATE TABLE IF NOT EXISTS hot_lead_signals (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        sequence_id INTEGER REFERENCES sequences(id),
        signal_text TEXT,
        source      TEXT,
        detected_at TEXT NOT NULL
    )""",
]

_TABLES_PG = [
    """CREATE TABLE IF NOT EXISTS sequences (
        id                      BIGSERIAL PRIMARY KEY,
        brand_id                TEXT    NOT NULL,
        phone                   TEXT,
        name                    TEXT,
        intent_event            TEXT,
        intent_json             TEXT,
        status                  TEXT    DEFAULT 'active',
        idempotency_key         TEXT    UNIQUE,
        variant                 TEXT    DEFAULT 'control',
        preferred_send_hour     INTEGER,
        attribution_step        INTEGER,
        replenishment_scheduled INTEGER DEFAULT 0,
        strategy_json           TEXT,
        created_at              TEXT    NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS messages_sent (
        id          BIGSERIAL PRIMARY KEY,
        sequence_id BIGINT  NOT NULL REFERENCES sequences(id),
        step        INTEGER NOT NULL,
        message     TEXT,
        send_status TEXT,
        channel     TEXT    DEFAULT 'whatsapp',
        sent_at     TEXT    NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS blacklist (
        phone       TEXT PRIMARY KEY,
        reason      TEXT,
        sequence_id BIGINT,
        raw_message TEXT,
        created_at  TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS conversations (
        id          BIGSERIAL PRIMARY KEY,
        sequence_id BIGINT  NOT NULL REFERENCES sequences(id),
        role        TEXT    NOT NULL,
        message     TEXT    NOT NULL,
        created_at  TEXT    NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS customer_profiles (
        phone              TEXT    NOT NULL,
        brand_id           TEXT    NOT NULL,
        total_sessions     INTEGER DEFAULT 0,
        purchase_count     INTEGER DEFAULT 0,
        total_spent        REAL    DEFAULT 0,
        product_history    TEXT    DEFAULT '[]',
        objections_seen    TEXT    DEFAULT '[]',
        sentiment_log      TEXT    DEFAULT '[]',
        language_style     TEXT    DEFAULT 'indian_english',
        preferred_hour     INTEGER,
        what_worked        TEXT,
        what_didnt_work    TEXT,
        last_session_brief TEXT,
        last_seen_at       TEXT,
        created_at         TEXT    NOT NULL,
        updated_at         TEXT    NOT NULL,
        PRIMARY KEY (phone, brand_id)
    )""",
    """CREATE TABLE IF NOT EXISTS voice_calls (
        id                   BIGSERIAL PRIMARY KEY,
        sequence_id          BIGINT  REFERENCES sequences(id),
        call_id              TEXT    UNIQUE,
        phone                TEXT,
        status               TEXT    DEFAULT 'initiated',
        attempts             INTEGER DEFAULT 1,
        transcript           TEXT,
        summary              TEXT,
        disconnection_reason TEXT,
        created_at           TEXT    NOT NULL,
        updated_at           TEXT    NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS retry_queue (
        id           BIGSERIAL PRIMARY KEY,
        sequence_id  BIGINT  REFERENCES sequences(id),
        step         INTEGER,
        channel      TEXT,
        phone        TEXT,
        message      TEXT,
        attempts     INTEGER DEFAULT 0,
        max_attempts INTEGER DEFAULT 4,
        next_retry_at TEXT NOT NULL,
        status       TEXT    DEFAULT 'pending',
        error_log    TEXT,
        created_at   TEXT    NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS consents (
        phone      TEXT NOT NULL,
        brand_id   TEXT NOT NULL,
        source     TEXT DEFAULT 'unknown',
        created_at TEXT NOT NULL,
        PRIMARY KEY (phone, brand_id)
    )""",
    """CREATE TABLE IF NOT EXISTS strategy_outcomes (
        id               BIGSERIAL PRIMARY KEY,
        brand_id         TEXT    NOT NULL,
        strategy_type    TEXT    NOT NULL,
        customer_segment TEXT    NOT NULL DEFAULT 'unknown',
        outcome          TEXT    NOT NULL,
        attribution_step INTEGER,
        sequence_id      BIGINT  REFERENCES sequences(id),
        created_at       TEXT    NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS successful_conversations (
        id               BIGSERIAL PRIMARY KEY,
        brand_id         TEXT    NOT NULL,
        strategy_type    TEXT    NOT NULL,
        customer_segment TEXT    NOT NULL DEFAULT 'unknown',
        conversation     TEXT    NOT NULL,
        outcome          TEXT    NOT NULL DEFAULT 'purchase',
        created_at       TEXT    NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS handoffs (
        id                  BIGSERIAL PRIMARY KEY,
        sequence_id         BIGINT  REFERENCES sequences(id),
        trigger_phrase      TEXT,
        conversation_brief  TEXT,
        created_at          TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS hot_lead_signals (
        id          BIGSERIAL PRIMARY KEY,
        sequence_id BIGINT  REFERENCES sequences(id),
        signal_text TEXT,
        source      TEXT,
        detected_at TEXT NOT NULL
    )""",
]


def init_db() -> None:
    if _pg_mode():
        _init_pg()
    else:
        _init_sqlite()


def _init_sqlite() -> None:
    DB_PATH.parent.mkdir(exist_ok=True)
    with _conn() as conn:
        for stmt in _TABLES_SQLITE:
            conn.execute(stmt)
        # Migrations for existing DBs lacking newer columns
        for migration in [
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_voice_calls_call_id ON voice_calls(call_id)",
            "ALTER TABLE sequences ADD COLUMN strategy_json TEXT",
            "ALTER TABLE messages_sent ADD COLUMN channel TEXT DEFAULT 'whatsapp'",
            "ALTER TABLE sequences ADD COLUMN idempotency_key TEXT",
            "ALTER TABLE sequences ADD COLUMN variant TEXT DEFAULT 'control'",
            "ALTER TABLE sequences ADD COLUMN preferred_send_hour INTEGER",
            "ALTER TABLE sequences ADD COLUMN attribution_step INTEGER",
            "ALTER TABLE sequences ADD COLUMN replenishment_scheduled INTEGER DEFAULT 0",
            "ALTER TABLE voice_calls ADD COLUMN disconnection_reason TEXT",
            "ALTER TABLE blacklist ADD COLUMN sequence_id INTEGER",
            "ALTER TABLE blacklist ADD COLUMN raw_message TEXT",
            "ALTER TABLE customer_profiles ADD COLUMN last_session_brief TEXT",
        ]:
            try:
                conn.execute(migration)
            except sqlite3.OperationalError:
                pass
        conn.commit()


def _init_pg() -> None:
    import psycopg2
    from app.config import settings
    conn = psycopg2.connect(settings.database_url)
    conn.autocommit = True
    cur = conn.cursor()
    for stmt in _TABLES_PG:
        cur.execute(stmt)
    # Idempotent index
    cur.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_voice_calls_call_id ON voice_calls(call_id)"
    )
    # Column migrations for existing PG databases
    for migration in [
        "ALTER TABLE voice_calls ADD COLUMN IF NOT EXISTS disconnection_reason TEXT",
        "ALTER TABLE blacklist ADD COLUMN IF NOT EXISTS sequence_id BIGINT",
        "ALTER TABLE blacklist ADD COLUMN IF NOT EXISTS raw_message TEXT",
        "ALTER TABLE customer_profiles ADD COLUMN IF NOT EXISTS last_session_brief TEXT",
    ]:
        try:
            cur.execute(migration)
        except Exception:
            pass
    conn.close()


# ---------------------------------------------------------------------------
# Sequences
# ---------------------------------------------------------------------------

def create_sequence(brand_id: str, phone: str | None, name: str | None,
                    intent_event: str, intent_dict: dict,
                    idempotency_key: str | None = None,
                    variant: str = "control") -> int:
    now = datetime.now(timezone.utc).isoformat()
    sql = (
        "INSERT INTO sequences "
        "(brand_id, phone, name, intent_event, intent_json, idempotency_key, variant, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
    )
    params = (brand_id, phone, name, intent_event, json.dumps(intent_dict),
              idempotency_key, variant, now)
    if _pg_mode():
        with _conn() as conn:
            row = conn.execute(sql + " RETURNING id", params).fetchone()
            conn.commit()
            return row["id"]
    else:
        with _conn() as conn:
            cur = conn.execute(sql, params)
            conn.commit()
            return cur.lastrowid


def get_sequence(sequence_id: int) -> dict | None:
    with _conn() as conn:
        row = conn.execute(
            "SELECT * FROM sequences WHERE id = ?", (sequence_id,)
        ).fetchone()
        return dict(row) if row else None


def get_sequence_by_phone(phone: str) -> dict | None:
    """Most recent active or in_conversation sequence for this phone."""
    with _conn() as conn:
        row = conn.execute(
            "SELECT * FROM sequences WHERE phone = ? AND status IN ('active', 'in_conversation') "
            "ORDER BY id DESC LIMIT 1",
            (phone,),
        ).fetchone()
        return dict(row) if row else None


def get_sequence_by_idempotency_key(key: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute(
            "SELECT * FROM sequences WHERE idempotency_key = ?", (key,)
        ).fetchone()
        return dict(row) if row else None


def set_sequence_status(sequence_id: int, status: str) -> None:
    with _conn() as conn:
        conn.execute(
            "UPDATE sequences SET status = ? WHERE id = ?", (status, sequence_id)
        )
        conn.commit()


def set_preferred_send_hour(sequence_id: int, hour: int) -> None:
    with _conn() as conn:
        conn.execute(
            "UPDATE sequences SET preferred_send_hour = ? WHERE id = ?",
            (hour, sequence_id),
        )
        conn.commit()


def set_attribution_step(sequence_id: int, step: int) -> None:
    with _conn() as conn:
        conn.execute(
            "UPDATE sequences SET attribution_step = ? WHERE id = ?",
            (step, sequence_id),
        )
        conn.commit()


def mark_replenishment_scheduled(sequence_id: int) -> None:
    with _conn() as conn:
        conn.execute(
            "UPDATE sequences SET replenishment_scheduled = 1 WHERE id = ?",
            (sequence_id,),
        )
        conn.commit()


def is_suppressed(sequence_id: int) -> bool:
    with _conn() as conn:
        row = conn.execute(
            "SELECT status FROM sequences WHERE id = ?", (sequence_id,)
        ).fetchone()
        return row is not None and row["status"] != "active"


def get_active_sequence_ids_by_phone(phone: str) -> list[int]:
    """Return IDs of all active/in_conversation sequences for this phone."""
    with _conn() as conn:
        rows = conn.execute(
            "SELECT id FROM sequences WHERE phone = ? AND status IN ('active', 'in_conversation')",
            (phone,),
        ).fetchall()
        return [row["id"] for row in rows]


def get_quiz_answers_by_phone(phone: str) -> dict:
    """Quiz answers from the most recent quiz_completed sequence (any status — answers don't expire)."""
    with _conn() as conn:
        row = conn.execute(
            "SELECT intent_json FROM sequences "
            "WHERE phone = ? AND intent_event = 'quiz_completed' "
            "ORDER BY id DESC LIMIT 1",
            (phone,),
        ).fetchone()
    if not row or not row["intent_json"]:
        return {}
    try:
        return json.loads(row["intent_json"]).get("quiz_answers") or {}
    except Exception:
        return {}


def get_active_quiz_sequence_id_by_phone(phone: str) -> int | None:
    """ID of any active/in_conversation quiz_completed sequence for this phone."""
    with _conn() as conn:
        row = conn.execute(
            "SELECT id FROM sequences "
            "WHERE phone = ? AND intent_event = 'quiz_completed' "
            "AND status IN ('active', 'in_conversation') "
            "ORDER BY id DESC LIMIT 1",
            (phone,),
        ).fetchone()
    return row["id"] if row else None


def suppress_by_phone(phone: str) -> int:
    """Mark all active/in_conversation sequences for this phone as suppressed."""
    with _conn() as conn:
        rows = conn.execute(
            "SELECT id FROM sequences WHERE phone = ? AND status IN ('active', 'in_conversation')",
            (phone,),
        ).fetchall()
        if not rows:
            return 0
        for row in rows:
            seq_id = row["id"]
            last_msg = conn.execute(
                "SELECT step FROM messages_sent WHERE sequence_id = ? "
                "AND send_status IN ('sent', 'stubbed') ORDER BY id DESC LIMIT 1",
                (seq_id,),
            ).fetchone()
            if last_msg:
                conn.execute(
                    "UPDATE sequences SET attribution_step = ? WHERE id = ?",
                    (last_msg["step"], seq_id),
                )
        cur = conn.execute(
            "UPDATE sequences SET status = 'suppressed' "
            "WHERE phone = ? AND status IN ('active', 'in_conversation')",
            (phone,),
        )
        conn.commit()
        return cur.rowcount


# ---------------------------------------------------------------------------
# Messages
# ---------------------------------------------------------------------------

def log_message(sequence_id: int, step: int, message: str, send_status: str,
                channel: str = "whatsapp") -> None:
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        conn.execute(
            "INSERT INTO messages_sent (sequence_id, step, message, send_status, channel, sent_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (sequence_id, step, message, send_status, channel, now),
        )
        conn.commit()


def get_messages_today(sequence_id: int) -> int:
    """Count messages sent today (UTC) for this sequence."""
    today = datetime.now(timezone.utc).date().isoformat()
    with _conn() as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM messages_sent WHERE sequence_id = ? AND DATE(sent_at) = ?",
            (sequence_id, today),
        ).fetchone()[0]


# ---------------------------------------------------------------------------
# Conversations (bidirectional chat history)
# ---------------------------------------------------------------------------

def add_conversation_msg(sequence_id: int, role: str, message: str) -> None:
    """role: 'customer' or 'assistant'"""
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        conn.execute(
            "INSERT INTO conversations (sequence_id, role, message, created_at) VALUES (?, ?, ?, ?)",
            (sequence_id, role, message, now),
        )
        conn.commit()


def get_conversation_history(sequence_id: int, limit: int = 10) -> list[dict]:
    """Returns last `limit` turns, oldest first."""
    with _conn() as conn:
        rows = conn.execute(
            "SELECT role, message FROM conversations WHERE sequence_id = ? "
            "ORDER BY id DESC LIMIT ?",
            (sequence_id, limit),
        ).fetchall()
        return [{"role": r["role"], "message": r["message"]} for r in reversed(rows)]


def get_last_customer_reply_time(sequence_id: int) -> datetime | None:
    """Return the UTC datetime of the most recent customer reply, or None."""
    with _conn() as conn:
        row = conn.execute(
            "SELECT created_at FROM conversations "
            "WHERE sequence_id=? AND role='customer' ORDER BY id DESC LIMIT 1",
            (sequence_id,),
        ).fetchone()
        if row:
            return datetime.fromisoformat(row["created_at"]).replace(tzinfo=timezone.utc)
        return None


# ---------------------------------------------------------------------------
# Blacklist
# ---------------------------------------------------------------------------

def add_to_blacklist(phone: str, reason: str = "opted_out",
                     sequence_id: int | None = None,
                     raw_message: str | None = None) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        if _pg_mode():
            conn.execute(
                "INSERT INTO blacklist (phone, reason, sequence_id, raw_message, created_at) "
                "VALUES (?,?,?,?,?) "
                "ON CONFLICT (phone) DO UPDATE SET reason=EXCLUDED.reason, "
                "sequence_id=EXCLUDED.sequence_id, raw_message=EXCLUDED.raw_message, "
                "created_at=EXCLUDED.created_at",
                (phone, reason, sequence_id, raw_message, now),
            )
        else:
            conn.execute(
                "INSERT OR REPLACE INTO blacklist "
                "(phone, reason, sequence_id, raw_message, created_at) VALUES (?,?,?,?,?)",
                (phone, reason, sequence_id, raw_message, now),
            )
        conn.commit()


def is_blacklisted(phone: str) -> bool:
    if not phone:
        return False
    with _conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM blacklist WHERE phone = ?", (phone,)
        ).fetchone()
        return row is not None


# ---------------------------------------------------------------------------
# Retry Queue
# ---------------------------------------------------------------------------

def add_retry_item(sequence_id: int | None, step: int, channel: str,
                   phone: str, message: str, error: str = "") -> int:
    """Add a failed send to the retry queue. Returns retry item id."""
    from datetime import timedelta
    now = datetime.now(timezone.utc)
    next_retry = (now + timedelta(minutes=5)).isoformat()
    sql = (
        "INSERT INTO retry_queue "
        "(sequence_id, step, channel, phone, message, attempts, next_retry_at, status, error_log, created_at) "
        "VALUES (?, ?, ?, ?, ?, 0, ?, 'pending', ?, ?)"
    )
    params = (sequence_id, step, channel, phone, message, next_retry, error, now.isoformat())
    if _pg_mode():
        with _conn() as conn:
            row = conn.execute(sql + " RETURNING id", params).fetchone()
            conn.commit()
            return row["id"]
    else:
        with _conn() as conn:
            cur = conn.execute(sql, params)
            conn.commit()
            return cur.lastrowid


def get_pending_retries() -> list[dict]:
    """Fetch all retry items due for retry right now."""
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        rows = conn.execute(
            "SELECT * FROM retry_queue WHERE status = 'pending' AND next_retry_at <= ?",
            (now,),
        ).fetchall()
        return [dict(r) for r in rows]


def mark_retry_success(retry_id: int) -> None:
    with _conn() as conn:
        conn.execute(
            "UPDATE retry_queue SET status = 'succeeded' WHERE id = ?", (retry_id,)
        )
        conn.commit()


def advance_retry(retry_id: int, attempts: int) -> None:
    """Exponential backoff: 5m → 30m → 2h → dead."""
    from datetime import timedelta
    backoff = [5, 30, 120, 0]  # minutes; 0 = dead
    from datetime import datetime as _dt
    now = _dt.now(timezone.utc)
    if attempts >= 4:
        _mark_retry_dead(retry_id)
        return
    minutes = backoff[attempts] if attempts < len(backoff) else 0
    if minutes == 0:
        _mark_retry_dead(retry_id)
        return
    next_retry = (now + timedelta(minutes=minutes)).isoformat()
    with _conn() as conn:
        conn.execute(
            "UPDATE retry_queue SET attempts = ?, next_retry_at = ? WHERE id = ?",
            (attempts, next_retry, retry_id),
        )
        conn.commit()


def _mark_retry_dead(retry_id: int) -> None:
    with _conn() as conn:
        conn.execute(
            "UPDATE retry_queue SET status = 'dead' WHERE id = ?", (retry_id,)
        )
        conn.commit()


# ---------------------------------------------------------------------------
# Customer Profiles
# ---------------------------------------------------------------------------

def get_customer_profile(phone: str, brand_id: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute(
            "SELECT * FROM customer_profiles WHERE phone=? AND brand_id=?",
            (phone, brand_id),
        ).fetchone()
        if not row:
            return None
        p = dict(row)
        for key in ("product_history", "objections_seen", "sentiment_log"):
            try:
                p[key] = json.loads(p[key] or "[]")
            except Exception:
                p[key] = []
        return p


def upsert_customer_profile(phone: str, brand_id: str) -> dict:
    """Get existing profile or create a blank one. Returns the profile dict."""
    existing = get_customer_profile(phone, brand_id)
    if existing:
        return existing
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO customer_profiles "
            "(phone, brand_id, created_at, updated_at, last_seen_at) VALUES (?,?,?,?,?)",
            (phone, brand_id, now, now, now),
        )
        conn.commit()
    return get_customer_profile(phone, brand_id) or {}


def update_customer_profile(phone: str, brand_id: str, **fields) -> None:
    """Update arbitrary fields on a customer profile."""
    if not fields:
        return
    now = datetime.now(timezone.utc).isoformat()
    serialised = {}
    for k, v in fields.items():
        serialised[k] = json.dumps(v) if isinstance(v, (list, dict)) else v
    serialised["updated_at"] = now

    cols = ", ".join(f"{k}=?" for k in serialised)
    vals = list(serialised.values()) + [phone, brand_id]
    with _conn() as conn:
        conn.execute(
            f"UPDATE customer_profiles SET {cols} WHERE phone=? AND brand_id=?",
            vals,
        )
        conn.commit()


def append_customer_profile_list(phone: str, brand_id: str,
                                  field: str, value: str, max_len: int = 20) -> None:
    """Append a value to a JSON-array field, capped at max_len."""
    profile = get_customer_profile(phone, brand_id) or {}
    lst = profile.get(field, [])
    if not isinstance(lst, list):
        lst = []
    lst.append(value)
    if len(lst) > max_len:
        lst = lst[-max_len:]
    update_customer_profile(phone, brand_id, **{field: lst})


def increment_customer_sessions(phone: str, brand_id: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        conn.execute(
            "UPDATE customer_profiles SET total_sessions=total_sessions+1, "
            "last_seen_at=?, updated_at=? WHERE phone=? AND brand_id=?",
            (now, now, phone, brand_id),
        )
        conn.commit()


def record_customer_purchase(phone: str, brand_id: str,
                              order_value: float, products: list[str]) -> None:
    profile = get_customer_profile(phone, brand_id) or {}
    history = profile.get("product_history", [])
    if not isinstance(history, list):
        history = []
    history.extend(products)
    history = history[-50:]
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        conn.execute(
            "UPDATE customer_profiles SET "
            "purchase_count=purchase_count+1, "
            "total_spent=total_spent+?, "
            "product_history=?, "
            "last_seen_at=?, updated_at=? "
            "WHERE phone=? AND brand_id=?",
            (order_value, json.dumps(history), now, now, phone, brand_id),
        )
        conn.commit()


def save_strategy_to_sequence(sequence_id: int, strategy: dict) -> None:
    with _conn() as conn:
        conn.execute(
            "UPDATE sequences SET strategy_json=? WHERE id=?",
            (json.dumps(strategy), sequence_id),
        )
        conn.commit()


def get_strategy_from_sequence(sequence_id: int) -> dict | None:
    with _conn() as conn:
        row = conn.execute(
            "SELECT strategy_json FROM sequences WHERE id=?", (sequence_id,)
        ).fetchone()
        if row and row["strategy_json"]:
            try:
                return json.loads(row["strategy_json"])
            except Exception:
                return None
        return None


# ---------------------------------------------------------------------------
# Voice Calls
# ---------------------------------------------------------------------------

def log_voice_call(sequence_id: int, call_id: str, phone: str) -> None:
    """Record a new outbound call attempt."""
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO voice_calls "
            "(sequence_id, call_id, phone, status, attempts, created_at, updated_at) "
            "VALUES (?, ?, ?, 'initiated', 1, ?, ?)",
            (sequence_id, call_id, phone, now, now),
        )
        conn.commit()


def get_voice_call(call_id: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute(
            "SELECT * FROM voice_calls WHERE call_id = ?", (call_id,)
        ).fetchone()
        return dict(row) if row else None


def get_voice_call_by_sequence(sequence_id: int) -> dict | None:
    with _conn() as conn:
        row = conn.execute(
            "SELECT * FROM voice_calls WHERE sequence_id = ? ORDER BY id DESC LIMIT 1",
            (sequence_id,),
        ).fetchone()
        return dict(row) if row else None


def update_voice_call_status(call_id: str, status: str,
                              transcript: str | None = None,
                              summary: str | None = None,
                              disconnection_reason: str | None = None) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        conn.execute(
            "UPDATE voice_calls SET status=?, transcript=COALESCE(?,transcript), "
            "summary=COALESCE(?,summary), "
            "disconnection_reason=COALESCE(?,disconnection_reason), "
            "updated_at=? WHERE call_id=?",
            (status, transcript, summary, disconnection_reason, now, call_id),
        )
        conn.commit()


def increment_voice_call_attempts(sequence_id: int) -> int:
    """Bump attempt count, return new count."""
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        conn.execute(
            "UPDATE voice_calls SET attempts = attempts + 1, updated_at = ? "
            "WHERE sequence_id = ? AND id = ("
            "  SELECT id FROM voice_calls WHERE sequence_id = ? ORDER BY id DESC LIMIT 1"
            ")",
            (now, sequence_id, sequence_id),
        )
        conn.commit()
        row = conn.execute(
            "SELECT attempts FROM voice_calls WHERE sequence_id = ? ORDER BY id DESC LIMIT 1",
            (sequence_id,),
        ).fetchone()
        return row["attempts"] if row else 1


def get_retry_queue_summary(brand_id: str | None = None) -> dict:
    brand_filter = "AND s.brand_id = ?" if brand_id else ""
    brand_args = (brand_id,) if brand_id else ()
    with _conn() as conn:
        pending = conn.execute(
            "SELECT COUNT(*) FROM retry_queue rq "
            "LEFT JOIN sequences s ON s.id = rq.sequence_id "
            f"WHERE rq.status = 'pending' {brand_filter}",
            brand_args,
        ).fetchone()[0]
        dead = conn.execute(
            "SELECT COUNT(*) FROM retry_queue rq "
            "LEFT JOIN sequences s ON s.id = rq.sequence_id "
            f"WHERE rq.status = 'dead' {brand_filter}",
            brand_args,
        ).fetchone()[0]
        succeeded = conn.execute(
            "SELECT COUNT(*) FROM retry_queue rq "
            "LEFT JOIN sequences s ON s.id = rq.sequence_id "
            f"WHERE rq.status = 'succeeded' {brand_filter}",
            brand_args,
        ).fetchone()[0]
        dead_items = conn.execute(
            "SELECT rq.*, s.name, s.brand_id FROM retry_queue rq "
            "LEFT JOIN sequences s ON s.id = rq.sequence_id "
            f"WHERE rq.status = 'dead' {brand_filter} ORDER BY rq.id DESC LIMIT 20",
            brand_args,
        ).fetchall()
        return {
            "pending": pending,
            "dead": dead,
            "succeeded": succeeded,
            "dead_items": [dict(r) for r in dead_items],
        }


# ---------------------------------------------------------------------------
# Consents
# ---------------------------------------------------------------------------

def record_consent(phone: str, brand_id: str, source: str = "unknown") -> None:
    """Record that a customer has given marketing consent for this brand."""
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        if _pg_mode():
            conn.execute(
                "INSERT INTO consents (phone, brand_id, source, created_at) VALUES (?,?,?,?) "
                "ON CONFLICT (phone, brand_id) DO UPDATE SET source=EXCLUDED.source, created_at=EXCLUDED.created_at",
                (phone, brand_id, source, now),
            )
        else:
            conn.execute(
                "INSERT OR REPLACE INTO consents (phone, brand_id, source, created_at) VALUES (?,?,?,?)",
                (phone, brand_id, source, now),
            )
        conn.commit()


def has_consent(phone: str, brand_id: str) -> bool:
    """Return True if this phone has an active consent record for the brand."""
    if not phone:
        return False
    with _conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM consents WHERE phone=? AND brand_id=?",
            (phone, brand_id),
        ).fetchone()
        return row is not None


def revoke_consent(phone: str, brand_id: str) -> None:
    """Remove consent record (e.g. on opt-out)."""
    with _conn() as conn:
        conn.execute(
            "DELETE FROM consents WHERE phone=? AND brand_id=?",
            (phone, brand_id),
        )
        conn.commit()


# ---------------------------------------------------------------------------
# Learning Layer — Outcome tracking & few-shot memory
# ---------------------------------------------------------------------------

def record_strategy_outcome(
    brand_id: str,
    sequence_id: int,
    strategy_type: str,
    outcome: str,                  # "purchase" | "opted_out" | "no_reply" | "engaged"
    customer_segment: str = "unknown",
    attribution_step: int | None = None,
) -> None:
    """Record what happened at the end of a sequence — feeds strategy scoring."""
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        conn.execute(
            "INSERT INTO strategy_outcomes "
            "(brand_id, strategy_type, customer_segment, outcome, attribution_step, sequence_id, created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (brand_id, strategy_type, customer_segment, outcome, attribution_step, sequence_id, now),
        )
        conn.commit()


def get_strategy_scores(brand_id: str) -> list[dict]:
    """
    Return conversion rates per strategy type for this brand.
    Used by the strategist to weight strategy selection.
    """
    with _conn() as conn:
        rows = conn.execute(
            """
            SELECT
                strategy_type,
                COUNT(*) AS total,
                SUM(CASE WHEN outcome='purchase' THEN 1 ELSE 0 END) AS conversions,
                SUM(CASE WHEN outcome='opted_out' THEN 1 ELSE 0 END) AS opt_outs,
                SUM(CASE WHEN outcome='engaged' THEN 1 ELSE 0 END) AS engagements,
                CAST(SUM(CASE WHEN outcome='purchase' THEN 1 ELSE 0 END) AS REAL)
                    / COUNT(*) AS conversion_rate
            FROM strategy_outcomes
            WHERE brand_id=?
            GROUP BY strategy_type
            ORDER BY conversion_rate DESC
            """,
            (brand_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_segment_best_strategy(brand_id: str, segment: str) -> str | None:
    """
    Return the strategy_type with highest conversion for this brand+segment.
    Returns None if not enough data yet (< 5 samples).
    """
    with _conn() as conn:
        row = conn.execute(
            """
            SELECT strategy_type,
                   COUNT(*) AS total,
                   CAST(SUM(CASE WHEN outcome='purchase' THEN 1 ELSE 0 END) AS REAL)
                       / COUNT(*) AS conversion_rate
            FROM strategy_outcomes
            WHERE brand_id=? AND customer_segment=?
            GROUP BY strategy_type
            HAVING COUNT(*) >= 5
            ORDER BY conversion_rate DESC
            LIMIT 1
            """,
            (brand_id, segment),
        ).fetchone()
        return row["strategy_type"] if row else None


def save_successful_conversation(
    brand_id: str,
    strategy_type: str,
    conversation: list[dict],
    customer_segment: str = "unknown",
    outcome: str = "purchase",
) -> None:
    """
    Persist a full conversation that ended in purchase/engagement.
    These become few-shot examples injected into future LLM prompts.
    """
    now = datetime.now(timezone.utc).isoformat()
    convo_text = "\n".join(
        f"{'Customer' if t['role'] == 'customer' else 'Agent'}: {t['message']}"
        for t in conversation
    )
    with _conn() as conn:
        conn.execute(
            "INSERT INTO successful_conversations "
            "(brand_id, strategy_type, customer_segment, conversation, outcome, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (brand_id, strategy_type, customer_segment, convo_text, outcome, now),
        )
        conn.commit()


def save_session_brief(phone: str, brand_id: str, brief: str) -> None:
    """Persist the end-of-sequence narrative brief for the next session's strategist."""
    update_customer_profile(phone, brand_id, last_session_brief=brief)


def get_ab_variant_scores(brand_id: str) -> list[dict]:
    """
    Return per-variant conversion rates for this brand.
    Only includes variants with >= 10 sequences (insufficient data → empty list).
    Used by _pick_variant() to auto-shift A/B weights toward the winning variant.
    """
    with _conn() as conn:
        rows = conn.execute(
            """
            SELECT s.variant,
                   COUNT(DISTINCT s.id) AS total,
                   COUNT(DISTINCT so.sequence_id) AS conversions,
                   CAST(COUNT(DISTINCT so.sequence_id) AS REAL)
                       / COUNT(DISTINCT s.id) AS conversion_rate
            FROM sequences s
            LEFT JOIN strategy_outcomes so
                   ON so.sequence_id = s.id AND so.outcome = 'purchase'
            WHERE s.brand_id = ? AND s.variant IS NOT NULL
            GROUP BY s.variant
            HAVING COUNT(DISTINCT s.id) >= 10
            ORDER BY conversion_rate DESC
            """,
            (brand_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def log_handoff(sequence_id: int, trigger_phrase: str,
                conversation_brief: str = "") -> None:
    """Record a human-handoff event with the trigger phrase and AI-generated brief."""
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        conn.execute(
            "INSERT INTO handoffs (sequence_id, trigger_phrase, conversation_brief, created_at) "
            "VALUES (?,?,?,?)",
            (sequence_id, trigger_phrase, conversation_brief, now),
        )
        conn.commit()


def log_hot_lead_signal(sequence_id: int, signal_text: str,
                         source: str = "whatsapp") -> None:
    """Record a detected buying-intent signal for later review."""
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        conn.execute(
            "INSERT INTO hot_lead_signals (sequence_id, signal_text, source, detected_at) "
            "VALUES (?,?,?,?)",
            (sequence_id, signal_text, source, now),
        )
        conn.commit()


def get_few_shot_examples(
    brand_id: str,
    strategy_type: str,
    customer_segment: str = "unknown",
    limit: int = 2,
) -> list[str]:
    """
    Fetch the best past conversations as few-shot examples for LLM prompts.
    Tries exact segment match first, falls back to any segment for this strategy.
    """
    with _conn() as conn:
        # Try exact segment match first
        rows = conn.execute(
            "SELECT conversation FROM successful_conversations "
            "WHERE brand_id=? AND strategy_type=? AND customer_segment=? "
            "ORDER BY id DESC LIMIT ?",
            (brand_id, strategy_type, customer_segment, limit),
        ).fetchall()
        if not rows:
            # Fallback — any segment for this strategy
            rows = conn.execute(
                "SELECT conversation FROM successful_conversations "
                "WHERE brand_id=? AND strategy_type=? "
                "ORDER BY id DESC LIMIT ?",
                (brand_id, strategy_type, limit),
            ).fetchall()
        return [r["conversation"] for r in rows]
