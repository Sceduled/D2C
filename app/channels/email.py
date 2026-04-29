"""
Email fallback channel via SendGrid.
Used when a customer has no phone number but has an email address,
and the brand has email_fallback_enabled: true in its config.

Logs to logs/emails_sent.jsonl in dev mode (send_live=false).
"""

import json
from datetime import datetime, timezone
from pathlib import Path

from app.channels.base import BaseChannel
from app.config import settings

LOG_PATH = Path(__file__).parent.parent.parent / "logs" / "emails_sent.jsonl"
LOG_PATH.parent.mkdir(exist_ok=True)


def _log(record: dict) -> None:
    record["logged_at"] = datetime.now(timezone.utc).isoformat()
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


class EmailChannel(BaseChannel):
    def send(self, recipient: str, message: str, event_tag: str) -> dict:
        if not recipient:
            record = {"status": "skipped", "reason": "no_email", "event_tag": event_tag}
            _log(record)
            return record

        if not settings.send_live or not settings.sendgrid_api_key:
            record = {"status": "stubbed", "email": recipient, "message": message, "event_tag": event_tag}
            _log(record)
            return record

        try:
            import sendgrid
            from sendgrid.helpers.mail import Mail
            sg = sendgrid.SendGridAPIClient(api_key=settings.sendgrid_api_key)
            mail = Mail(
                from_email=settings.sendgrid_from_email,
                to_emails=recipient,
                subject="A note from us",
                plain_text_content=message,
            )
            resp = sg.send(mail)
            record = {
                "status": "sent",
                "email": recipient,
                "sg_status": resp.status_code,
                "event_tag": event_tag,
            }
        except Exception as e:
            record = {"status": "error", "email": recipient, "error": str(e), "event_tag": event_tag}
        _log(record)
        return record
