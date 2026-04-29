from abc import ABC, abstractmethod


class BaseCRM(ABC):
    """
    Standard CRM interface. All adapters implement push_event().

    Standard payload keys:
        phone, name, email, brand_id, brand_name,
        cart_value, currency, intent_event, sequence_id, timestamp

    event_type values:
        "sequence_started"   — new recovery sequence created
        "sequence_recovered" — customer purchased (order webhook fired)
        "sequence_handed_off"— escalated to human agent
        "contact_opted_out"  — customer sent STOP
        "conversation_reply" — customer replied and AI responded
    """

    @abstractmethod
    def push_event(self, event_type: str, payload: dict) -> None: ...
