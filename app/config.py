from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # ── Brand identity ────────────────────────────────────────────────────────
    brand_id: str = "yourbrand"              # internal slug used in DB
    brand_name: str = "YourBrand"           # display name in admin UI
    brand_voice: str = "Warm and helpful."
    advisor_name: str = "Alex"
    advisor_intro: str = "Alex here from YourBrand"
    checkout_url: str = ""
    product_logic: str = ""

    # ── Outreach rules ────────────────────────────────────────────────────────
    timezone: str = "Asia/Kolkata"
    send_window_start: int = 9
    send_window_end: int = 21
    max_messages_per_day: int = 2
    max_conversation_turns: int = 10
    replenishment_delay_days: int = 45
    consent_required: bool = False
    voice_enabled: bool = True
    voice_consent_required: bool = False
    human_handoff_email: str = ""

    # ── Webhook auth ──────────────────────────────────────────────────────────
    webhook_api_key: str = ""   # sent as X-D2C-Api-Key on incoming webhooks

    # ── LLM ──────────────────────────────────────────────────────────────────
    groq_api_key: str = ""
    anthropic_api_key: str = ""
    openai_api_key: str = ""

    # ── WhatsApp providers ────────────────────────────────────────────────────
    aisensy_api_key: str = ""
    aisensy_campaign_name: str = "cart_recovery_v1"
    wati_api_endpoint: str = ""
    wati_access_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_access_token: str = ""

    # ── Ecommerce ─────────────────────────────────────────────────────────────
    shopify_webhook_secret: str = ""

    # ── Voice (Bolna AI) ──────────────────────────────────────────────────────
    bolna_api_key: str = ""
    bolna_agent_id: str = ""
    bolna_from_number: str = ""
    public_base_url: str = "http://localhost:8000"

    # ── Email ─────────────────────────────────────────────────────────────────
    sendgrid_api_key: str = ""
    sendgrid_from_email: str = "noreply@yourbrand.com"

    # ── Misc ──────────────────────────────────────────────────────────────────
    send_live: bool = False
    demo_fast_sequence: bool = False
    trai_dnd_api_key: str = ""
    sentry_dsn: str = ""
    rate_limit_enabled: bool = True
    admin_api_key: str = ""
    ops_alert_email: str = ""
    database_url: str = ""


settings = Settings()
