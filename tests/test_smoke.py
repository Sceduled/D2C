"""Verify the conftest fixtures work end-to-end before adding hundreds of tests."""

def test_db_isolated(isolated_db):
    assert isolated_db.exists()
    from app.db import create_sequence, get_sequence
    sid = create_sequence("brand_x", "+91", "A", "cart_abandoned", {"x": 1})
    assert get_sequence(sid)["brand_id"] == "brand_x"


def test_brand_loader(brand_loader, brand):
    from app.brand_loader import load_brand
    assert load_brand()["brand_name"] == "TressaLab"


def test_make_intent(make_intent):
    intent = make_intent(customer_phone="+1")
    assert intent.customer_phone == "+1"
    assert intent.event_type == "cart_abandoned"


def test_mock_groq(mock_groq):
    # app.llm.chat is patched to the mock — verify it returns stubbed text
    from app.llm import chat
    result = chat("fast", "sys", "user")
    assert result == mock_groq.default_text


def test_mock_whatsapp(mock_whatsapp):
    from app.main import send_whatsapp  # patched in main
    res = send_whatsapp("+91", "hi", "test")
    assert res["status"] == "stubbed"
    assert mock_whatsapp.items[0]["intent_event"] == "test"


def test_mock_scheduler(mock_scheduler):
    from app.scheduler import _scheduler
    _scheduler.add_job(lambda: None, id="x")
    assert _scheduler.get_job("x") is not None
