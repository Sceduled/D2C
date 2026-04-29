#!/usr/bin/env python3
"""
D2C Agentic Recovery — Client Onboarding CLI

Run: python onboard.py

Collects brand details interactively, generates a brand config JSON,
and prints the exact webhook URLs + API key to hand to the client.
New client setup time: under 2 minutes.
"""

import json
import uuid
from pathlib import Path

BRANDS_DIR = Path(__file__).parent / "configs" / "brands"
SEP = "=" * 62


def ask(prompt: str, default: str = "") -> str:
    hint = f" [{default}]" if default else ""
    val = input(f"{prompt}{hint}: ").strip()
    return val if val else default


def main() -> None:
    print(f"\n{SEP}")
    print("  D2C Agentic Recovery — Client Onboarding")
    print(SEP + "\n")

    brand_id = ask("Brand ID (snake_case, e.g. acne_lab)").lower().replace(" ", "_")
    if not brand_id:
        print("Brand ID is required. Exiting.")
        return

    brand_name   = ask("Brand display name", brand_id.replace("_", " ").title())
    brand_voice  = ask(
        "Brand voice description",
        "Warm and helpful. Conversational Indian English. No exclamation marks.",
    )
    product_logic = ask("Product catalog / logic (what you sell, key use cases, pairings)")
    checkout_url  = ask("Checkout URL", "https://yourbrand.myshopify.com/cart")
    language      = ask("Language (English / Hindi / Tamil / Telugu / etc.)", "English")
    voice_on      = ask("Enable voice call fallback? (yes/no)", "yes").lower().startswith("y")
    email_on      = ask("Enable email fallback? (yes/no)", "no").lower().startswith("y")
    api_key       = str(uuid.uuid4())

    config = {
        "brand_name": brand_name,
        "brand_voice": brand_voice,
        "product_logic": product_logic,
        "checkout_url": checkout_url,
        "language": language,
        "voice_enabled": voice_on,
        "email_fallback_enabled": email_on,
        "api_key": api_key,
    }

    BRANDS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = BRANDS_DIR / f"{brand_id}.json"
    with out_path.open("w", encoding="utf-8") as f:
        json.dump(config, f, indent=2, ensure_ascii=False)

    print(f"\n  Brand config saved → {out_path}")

    print(f"\n{SEP}")
    print("  WEBHOOK URLS  (replace YOUR_SERVER_URL with your domain)")
    print(SEP)
    base = "https://YOUR_SERVER_URL"
    print(f"\n  Shopify  (Admin › Settings › Notifications › Webhooks)")
    print(f"    Cart abandoned  →  POST  {base}/webhooks/{brand_id}/shopify/cart-abandoned")
    print(f"    Order created   →  POST  {base}/webhooks/{brand_id}/shopify/order-created")
    print(f"\n  WooCommerce  (WooCommerce › Settings › Advanced › Webhooks)")
    print(f"    Cart abandoned  →  POST  {base}/webhooks/{brand_id}/woocommerce/cart-abandoned")
    print(f"    Order created   →  POST  {base}/webhooks/{brand_id}/woocommerce/order-created")
    print(f"\n  AiSensy opt-out reply webhook")
    print(f"    Incoming msg    →  POST  {base}/webhooks/{brand_id}/whatsapp/opted-out")
    print(f"\n  Twilio voice status callback")
    print(f"    Call status     →  POST  {base}/webhooks/twilio/call-status")

    print(f"\n{SEP}")
    print("  CREDENTIALS TO SHARE WITH CLIENT")
    print(SEP)
    print(f"\n  X-D2C-Api-Key header value : {api_key}")
    print(f"  Brand ID                   : {brand_id}")
    print(f"\n  AiSensy setup:")
    print(f"    Campaign name  →  cart_recovery_v1  (or update AISENSY_CAMPAIGN_NAME in .env)")
    print(f"    Template params: [message_body]")
    if voice_on:
        print(f"\n  Twilio setup:")
        print(f"    Set TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_FROM_NUMBER in .env")
        print(f"    Set PUBLIC_BASE_URL to your server's public URL")
    print()


if __name__ == "__main__":
    main()
