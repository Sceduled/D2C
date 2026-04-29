"""
Generic outbound webhook CRM adapter.

POSTs a structured JSON payload to any URL on every CRM event.
Works out-of-the-box with Zapier, Make (Integromat), n8n, or any HTTP trigger.

Brand config:
  "crm": {
    "provider": "webhook",
    "webhook_url": "https://hooks.zapier.com/hooks/catch/...",
    "webhook_secret": "optional-shared-secret"
  }

If webhook_secret is set, an HMAC-SHA256 signature is added as the
X-D2C-Signature header so the receiver can verify authenticity.
"""

import hashlib
import hmac
import json
from datetime import datetime, timezone

import httpx
from app.crm.base import BaseCRM


class GenericWebhookCRM(BaseCRM):
    def __init__(self, config: dict) -> None:
        self._url    = config["webhook_url"]
        self._secret = config.get("webhook_secret", "")

    def push_event(self, event_type: str, payload: dict) -> None:
        if not self._url:
            return

        body = json.dumps(
            {"event_type": event_type, "sent_at": datetime.now(timezone.utc).isoformat(),
             **payload},
            ensure_ascii=False,
        )

        headers = {"Content-Type": "application/json"}
        if self._secret:
            sig = hmac.new(
                self._secret.encode(), body.encode(), hashlib.sha256
            ).hexdigest()
            headers["X-D2C-Signature"] = sig

        httpx.post(self._url, content=body, headers=headers, timeout=10)
