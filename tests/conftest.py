"""
Shared pytest fixtures.

Critical: every test gets a fresh SQLite DB at a temp path, and all external
calls (Groq, AiSensy, Bolna, SendGrid) are mocked by default. Tests that need
specific responses opt in via the helper APIs on the mock fixtures.
"""

from __future__ import annotations

import json
import sys
import types
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import MagicMock

import pytest


# ---------------------------------------------------------------------------
# DB isolation — every test gets a fresh sqlite file
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    """Point app.db.DB_PATH at a temp file and force SQLite mode. Run init_db()."""
    db_file = tmp_path / "test_sequences.db"

    import app.db as db_mod
    monkeypatch.setattr(db_mod, "DB_PATH", db_file)

    import app.dashboard as dash_mod
    monkeypatch.setattr(dash_mod, "DB_PATH", db_file)

    # Force SQLite mode — don't let a real DATABASE_URL bleed into tests
    from app.config import settings
    monkeypatch.setattr(settings, "database_url", "")

    db_mod.init_db()
    yield db_file


# ---------------------------------------------------------------------------
# Brand fixture
# ---------------------------------------------------------------------------

DEMO_BRAND = {
    "brand_id": "brand_a",
    "brand_name": "TressaLab",
    "brand_voice": "Warm, expert, no-hype.",
    "product_logic": "DHT Blocker tablet, Scalp Serum, Biotin Gummies kit.",
    "product_graph": {
        "dht_blocker": {
            "name": "DHT Blocker Tablet",
            "category": "oral_treatment",
            "concern": ["thinning"],
            "pairs_with": ["scalp_serum"],
            "synergy": "boosts absorption",
            "leads_to_at_days": {"biotin_gummies": 45},
            "reorder_at_days": 90,
            "price_inr": 1299,
        },
        "scalp_serum": {
            "name": "Scalp Serum",
            "category": "topical",
            "concern": ["dry_scalp"],
            "pairs_with": ["dht_blocker"],
            "leads_to_at_days": {},
            "reorder_at_days": 60,
            "price_inr": 899,
        },
    },
    "checkout_url": "https://example.com/cart",
    "language": "English",
    "voice_enabled": True,
    "email_fallback_enabled": False,
    "api_key": "test-key-123",
    "timezone": "Asia/Kolkata",
    "send_window_start": 9,
    "send_window_end": 21,
    "max_messages_per_day": 2,
    "max_conversation_turns": 10,
    "replenishment_delay_days": 45,
    "forbidden_words": [],
    "human_handoff_email": "",
    "ab_test": {"enabled": False, "variants": ["control"], "weights": [1]},
    "crm": {"provider": None},
}


@pytest.fixture
def brand():
    """Return a fresh deep copy of the demo brand config (mutable per test)."""
    return json.loads(json.dumps(DEMO_BRAND))


@pytest.fixture
def brand_loader(monkeypatch, brand):
    """Patch load_brand in every module that imports it."""
    def _load() -> dict:
        return brand

    monkeypatch.setattr("app.brand_loader.load_brand", _load)
    # Modules that did `from app.brand_loader import load_brand` at import time
    for mod in ("app.main", "app.auth", "app.voice_handler", "app.scheduler",
                "app.replenishment", "app.followup_generator", "app.message_generator"):
        try:
            __import__(mod)
            monkeypatch.setattr(f"{mod}.load_brand", _load, raising=False)
        except Exception:
            pass
    return brand


# ---------------------------------------------------------------------------
# IntentSignal factory
# ---------------------------------------------------------------------------

@pytest.fixture
def make_intent():
    from app.intent_parser import IntentSignal

    def _make(**overrides):
        defaults = dict(
            event_type="cart_abandoned",
            customer_name="Priya",
            customer_phone="+919876543210",
            customer_email="priya@example.com",
            cart_items=[{"title": "DHT Blocker Tablet", "quantity": 1, "price": 1299, "variant": None}],
            cart_value=1299.0,
            currency="INR",
            quiz_answers={},
            is_repeat_customer=False,
            raw={},
        )
        defaults.update(overrides)
        return IntentSignal(**defaults)
    return _make


# ---------------------------------------------------------------------------
# Mocked LLM — patches app.llm.chat and app.llm.chat_messages centrally
# ---------------------------------------------------------------------------

class _MockGroqClient:
    """
    Intercepts app.llm.chat / chat_messages calls.
    Tests can queue specific responses or set raise_exc to simulate failures.

    Captured per-call state:
      last_call_system   — system prompt string
      last_call_user     — user prompt string (chat) or joined messages (chat_messages)
    """
    calls: list[dict] = []
    queued: list[str] = []
    default_text = "Generic stubbed message body."
    raise_exc: Exception | None = None
    last_call_system: str = ""
    last_call_user: str = ""
    last_call_messages: list = []   # full messages list from chat_messages()

    @classmethod
    def reset(cls):
        cls.calls.clear()
        cls.queued.clear()
        cls.default_text = "Generic stubbed message body."
        cls.raise_exc = None
        cls.last_call_system = ""
        cls.last_call_user = ""
        cls.last_call_messages = []

    @classmethod
    def queue(cls, text: str):
        cls.queued.append(text)

    @classmethod
    def _respond(cls, tier: str) -> str:
        cls.calls.append({"tier": tier})
        if cls.raise_exc:
            raise cls.raise_exc
        if cls.queued:
            return cls.queued.pop(0)
        return cls.default_text


@pytest.fixture(autouse=True)
def mock_groq(monkeypatch):
    _MockGroqClient.reset()
    import app.llm as llm_mod

    def _fake_chat(tier, system, user, **_kw):
        _MockGroqClient.last_call_system = system
        _MockGroqClient.last_call_user = user
        return _MockGroqClient._respond(tier)

    def _fake_chat_messages(tier, system, messages, **_kw):
        _MockGroqClient.last_call_system = system
        _MockGroqClient.last_call_messages = messages
        _MockGroqClient.last_call_user = "\n".join(
            m.get("content", "") for m in messages
        )
        return _MockGroqClient._respond(tier)

    monkeypatch.setattr(llm_mod, "chat", _fake_chat)
    monkeypatch.setattr(llm_mod, "chat_messages", _fake_chat_messages)

    # Also patch any module that imported chat/chat_messages before monkeypatching
    for mod_name in (
        "app.strategist",
        "app.message_generator",
        "app.followup_generator",
        "app.conversation_agent",
        "app.replenishment",
    ):
        try:
            mod = __import__(mod_name, fromlist=["chat", "chat_messages"])
            if hasattr(mod, "chat"):
                monkeypatch.setattr(mod, "chat", _fake_chat, raising=False)
            if hasattr(mod, "chat_messages"):
                monkeypatch.setattr(mod, "chat_messages", _fake_chat_messages, raising=False)
        except Exception:
            pass

    yield _MockGroqClient


# ---------------------------------------------------------------------------
# Mocked WhatsApp / AiSensy
# ---------------------------------------------------------------------------

class _SentMessages:
    def __init__(self):
        self.items: list[dict] = []
        self.force_status: str | None = None
        self.force_error: str = ""

    def append(self, **kw):
        self.items.append(kw)

    def by_event(self, tag: str) -> list[dict]:
        return [m for m in self.items if m.get("intent_event") == tag]

    def by_phone(self, phone: str) -> list[dict]:
        return [m for m in self.items if m.get("phone") == phone]

    def clear(self):
        self.items.clear()


@pytest.fixture(autouse=True)
def mock_whatsapp(monkeypatch):
    sent = _SentMessages()

    def _fake_send(phone, message, intent_event):
        if sent.force_status == "error":
            record = {
                "status": "error",
                "phone": phone,
                "message": message,
                "intent_event": intent_event,
                "error": sent.force_error or "stubbed error",
            }
        else:
            record = {
                "status": sent.force_status or "stubbed",
                "phone": phone,
                "message": message,
                "intent_event": intent_event,
            }
        sent.append(**record)
        return record

    for mod_name in (
        "app.whatsapp_sender",
        "app.main",
        "app.scheduler",
        "app.voice_handler",
        "app.replenishment",
    ):
        try:
            __import__(mod_name)
            monkeypatch.setattr(f"{mod_name}.send_whatsapp", _fake_send, raising=False)
        except Exception:
            pass

    yield sent


# ---------------------------------------------------------------------------
# Mocked Bolna voice sender
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def mock_voice(monkeypatch):
    state = types.SimpleNamespace(calls=[], fetched=[], fetch_response=None)

    def _fake_send_voice(phone, script, sequence_id, user_data=None):
        execution_id = f"stub_{sequence_id}_exec"
        record = {
            "status": "stubbed",
            "phone": phone,
            "execution_id": execution_id,
            "script_preview": (script or "")[:120],
            "sequence_id": sequence_id,
        }
        state.calls.append(record)
        if phone:
            from app.db import log_voice_call
            log_voice_call(sequence_id, execution_id, phone)
        return record

    def _fake_fetch(execution_id):
        state.fetched.append(execution_id)
        return state.fetch_response

    for mod_name in ("app.voice_sender", "app.scheduler", "app.voice_handler"):
        try:
            __import__(mod_name)
            monkeypatch.setattr(f"{mod_name}.send_voice", _fake_send_voice, raising=False)
            monkeypatch.setattr(f"{mod_name}.fetch_execution", _fake_fetch, raising=False)
        except Exception:
            pass

    yield state


# ---------------------------------------------------------------------------
# Mocked SendGrid
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def mock_sendgrid(monkeypatch):
    sent: list[str] = []

    class _FakeSG:
        def __init__(self, *a, **kw):
            pass

        def send(self, mail):
            sent.append(getattr(mail, "subject", ""))
            return MagicMock(status_code=202)

    fake_helpers_mail = types.ModuleType("sendgrid.helpers.mail")
    fake_helpers_mail.Mail = MagicMock()

    fake_helpers = types.ModuleType("sendgrid.helpers")
    fake_helpers.mail = fake_helpers_mail

    fake_sg = types.ModuleType("sendgrid")
    fake_sg.SendGridAPIClient = _FakeSG
    fake_sg.helpers = fake_helpers

    monkeypatch.setitem(sys.modules, "sendgrid", fake_sg)
    monkeypatch.setitem(sys.modules, "sendgrid.helpers", fake_helpers)
    monkeypatch.setitem(sys.modules, "sendgrid.helpers.mail", fake_helpers_mail)

    yield sent


# ---------------------------------------------------------------------------
# Mocked APScheduler — record add_job calls without firing real timers
# ---------------------------------------------------------------------------

class _StubScheduler:
    def __init__(self):
        self.jobs: list[dict] = []
        self.running = False

    def start(self):
        self.running = True

    def shutdown(self, wait=True):
        self.running = False

    def add_job(self, func, trigger=None, run_date=None, args=None,
                id=None, replace_existing=False, minutes=None, **kw):
        if replace_existing:
            self.jobs = [j for j in self.jobs if j["id"] != id]
        self.jobs.append({
            "id": id, "func": func, "trigger": trigger,
            "run_date": run_date, "args": list(args or []),
            "minutes": minutes,
        })

    def get_job(self, job_id):
        for j in self.jobs:
            if j["id"] == job_id:
                return j
        return None

    def remove_job(self, job_id):
        self.jobs = [j for j in self.jobs if j["id"] != job_id]

    def fire(self, job_id):
        for j in self.jobs:
            if j["id"] == job_id:
                return j["func"](*j["args"])
        raise KeyError(job_id)

    def fire_matching(self, prefix: str):
        matching = [j for j in self.jobs if j["id"].startswith(prefix)]
        return [j["func"](*j["args"]) for j in matching]


@pytest.fixture(autouse=True)
def mock_scheduler(monkeypatch):
    stub = _StubScheduler()
    import app.scheduler as sch
    monkeypatch.setattr(sch, "_scheduler", stub)
    yield stub


# ---------------------------------------------------------------------------
# FastAPI TestClient
# ---------------------------------------------------------------------------

@asynccontextmanager
async def _noop_lifespan(_app):
    yield


@pytest.fixture
def client(brand_loader, monkeypatch):
    """FastAPI TestClient. Bypasses lifespan since DB is already initialised."""
    from fastapi.testclient import TestClient
    from app.main import app

    app.router.lifespan_context = _noop_lifespan
    with TestClient(app) as c:
        yield c
