"""Internal conversation envelopes. The partner's business payload is free text."""

from datetime import datetime, timezone
from typing import Annotated, Literal, Protocol
from uuid import uuid4

from pydantic import AwareDatetime, Field

from flight_baggage_agent.domain.models.base import DomainModel, RawText, Text

Service = Literal["weather", "travel", "food", "news"]


class Endpoint(DomainModel):
    agent_id: Annotated[str, Field(pattern="^[A-Za-z0-9_-]{1,100}$")]
    capability: str


class Health(DomainModel):
    endpoint: Endpoint
    online: bool = False
    healthy: bool = False
    expires_at: datetime

    def ready(self, now: datetime) -> bool:
        return bool(self.online and self.healthy and self.expires_at.tzinfo and self.expires_at > now)


def new_id() -> str:
    return str(uuid4())


class Message(DomainModel):
    version: Literal["1"] = "1"
    conversation_id: Text
    message_id: Text = Field(default_factory=new_id)
    trace_id: Text
    timestamp: AwareDatetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Request(Message):
    via: tuple[str, ...] = ()
    service: Service
    question: Annotated[RawText, Field(max_length=12000)]
    reply_to: Text | None = None


class Reply(Message):
    endpoint: Endpoint
    reply_to: Text
    text: Annotated[RawText, Field(max_length=12000)]
    expires_at: AwareDatetime | None = None
    simulated: bool = False


class Partners(Protocol):
    """The adapter authenticates the sender, translates envelopes and bounds network waits."""

    def health(self) -> tuple[Health, ...]: ...

    def query(self, endpoint: Endpoint, request: Request) -> Reply: ...
