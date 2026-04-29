from app.channels.base import BaseChannel
from app.whatsapp_sender import send_whatsapp


class WhatsAppChannel(BaseChannel):
    def send(self, recipient: str, message: str, event_tag: str) -> dict:
        return send_whatsapp(recipient, message, event_tag)
