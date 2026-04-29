from app.channels.base import BaseChannel
from app.voice_sender import send_voice


class VoiceChannel(BaseChannel):
    def __init__(self, sequence_id: int):
        self.sequence_id = sequence_id

    def send(self, recipient: str, message: str, event_tag: str) -> dict:
        return send_voice(recipient, message, self.sequence_id)
