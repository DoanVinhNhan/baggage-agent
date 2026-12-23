"""Boundaries for a single conversation. Provider history stays opaque to the domain."""

from dataclasses import dataclass
from typing import Literal, Protocol

from flight_baggage_agent.application.ports.retriever import Retriever
from flight_baggage_agent.domain.models.evidence import Evidence


@dataclass(frozen=True)
class Call:
    name: str
    args: dict
    id: str | None = None


ToolChoice = Literal["required", "auto", "none"]


class Chat(Protocol):
    def step(
        self, question: str | None, results: list[dict], *, tool_choice: ToolChoice = "required"
    ) -> list[Call] | str: ...


class AgentModel(Protocol):
    def start(self, instructions: str, functions: list[dict]) -> Chat: ...


class Library(Retriever, Protocol):
    def neighbours(self, chunk_id: str) -> tuple[Evidence, ...]: ...


@dataclass(frozen=True)
class WebHit:
    title: str
    url: str
    excerpt: str


class WebSearch(Protocol):
    def search(self, query: str) -> list[WebHit]: ...
