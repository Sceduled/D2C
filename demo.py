"""
Full end-to-end demo (Phases 1–5).

With DEMO_FAST_SEQUENCE=true in .env, follow-ups fire at:
  10s  — Step 1 (educational WhatsApp)
  20s  — Step 2 (social proof WhatsApp)
  30s  — Step 3 (final nudge WhatsApp + link)
  40s  — Step 4 (voice call fallback, logged to logs/voice_calls.jsonl)

Run:
    python demo.py
"""

import dataclasses
import time

from app.brand_loader import load_brand
from app.db import init_db, suppress_by_phone, log_message, create_sequence
from app.intent_parser import parse_quiz_completed, parse_shopify_cart_abandoned
from app.message_generator import generate_recovery_message
from app.scheduler import schedule_sequence, start as start_scheduler, stop as stop_scheduler
from app.whatsapp_sender import send_whatsapp


def run():
    init_db()
    start_scheduler()

    brand = load_brand("demo_haircare")

    # --- Demo 1: Quiz completed — full 4-step sequence ---
    print("\n=== DEMO 1: Quiz completed (no purchase -> full sequence) ===")
    quiz_payload = {
        "name": "Priya",
        "phone": "+919876543210",
        "email": "priya@example.com",
        "answers": {
            "scalp_type": "dry",
            "concern": "thinning",
            "age_band": "25_35",
            "duration_of_concern": "6_months",
        },
    }
    intent = parse_quiz_completed(quiz_payload)
    message = generate_recovery_message(intent, brand)
    print(f"\nStep 0 (initial):\n{'-'*60}\n{message}\n{'-'*60}")

    result = send_whatsapp(intent.customer_phone, message, intent.event_type)
    seq_id = create_sequence("demo_haircare", intent.customer_phone, intent.customer_name,
                             intent.event_type, dataclasses.asdict(intent))
    log_message(seq_id, 0, message, result["status"])
    schedule_sequence(seq_id, "demo_haircare")
    print(f"\nSequence {seq_id} scheduled.")
    print("Follow-ups: Step 1 @ 10s | Step 2 @ 20s | Step 3 @ 30s | Step 4 voice @ 40s")

    # --- Demo 2: Cart abandoned — suppressed by purchase before any follow-up ---
    print("\n=== DEMO 2: Cart abandoned — suppressed by purchase ===")
    cart_payload = {
        "customer": {"first_name": "Rohan", "phone": "+919812345678", "orders_count": 0},
        "currency": "INR",
        "line_items": [
            {"title": "DHT Blocker Tablets", "variant_title": "90-day pack", "quantity": 1, "price": "1499"},
            {"title": "Scalp Serum", "variant_title": "50ml", "quantity": 1, "price": "899"},
        ],
    }
    intent2 = parse_shopify_cart_abandoned(cart_payload)
    message2 = generate_recovery_message(intent2, brand)
    print(f"\nStep 0 (initial):\n{'-'*60}\n{message2}\n{'-'*60}")

    result2 = send_whatsapp(intent2.customer_phone, message2, intent2.event_type)
    seq_id2 = create_sequence("demo_haircare", intent2.customer_phone, intent2.customer_name,
                              intent2.event_type, dataclasses.asdict(intent2))
    log_message(seq_id2, 0, message2, result2["status"])
    schedule_sequence(seq_id2, "demo_haircare")
    print(f"\nSequence {seq_id2} scheduled. Simulating Rohan purchasing in 5s...")

    time.sleep(5)
    suppressed = suppress_by_phone("+919812345678")
    print(f"Purchase detected -> suppressed {suppressed} sequence(s) for Rohan. No further messages.")

    # Wait to see Priya's full 4-step sequence including voice call
    print("\nWaiting for Priya's sequence (Steps 1-4)...")
    print("Watch for [scheduler] log lines. Voice call logged to logs/voice_calls.jsonl.\n")
    time.sleep(50)

    stop_scheduler()
    print("\nDone.")
    print("  WhatsApp logs : logs/whatsapp_sent.jsonl")
    print("  Voice logs    : logs/voice_calls.jsonl")
    print("  Database      : data/sequences.db")
    print("  Dashboard     : uvicorn app.main:app --reload -> http://127.0.0.1:8000/dashboard")


if __name__ == "__main__":
    run()
