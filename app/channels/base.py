from abc import ABC, abstractmethod


class BaseChannel(ABC):
    @abstractmethod
    def send(self, recipient: str, message: str, event_tag: str) -> dict: ...
