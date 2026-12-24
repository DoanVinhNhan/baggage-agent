"""Boundaries for a single conversation. Provider history stays opaque to the domain."""

from dataclasses import dataclass
from typing import Literal, Protocol

from flight_baggage_agent.application.ports.retriever import ResearchBatch, Retriever, SearchOptions
from flight_baggage_agent.domain.models.evidence import Evidence
from flight_baggage_agent.domain.models.retrieval import SearchQuery


@dataclass(frozen=True)
class Call:
    name: str
    args: dict
    id: str | None = None


ToolChoice = Literal["required", "auto", "none"]


class Chat(Protocol):
    def fork(
        self, instructions: str, functions: list[dict], *, history: tuple[tuple[str, str], ...] = ()
    ) -> "Chat":
        """New isolated transcript, same model and accounting for this passenger turn."""
        ...

    def reset_context(self, instructions: str, history: tuple[tuple[str, str], ...]) -> None:
        """Keep the current turn's usage, replacing model messages with dialogue only."""
        ...

    def replace_question(self, question: str) -> None:
        """Refresh the evidence attached to the current question, keeping tool exchanges."""
        ...

    def set_functions(self, functions: list[dict]) -> None: ...

    def step(
        self, question: str | None, results: list[dict], *, tool_choice: ToolChoice = "required"
    ) -> list[Call] | str: ...


class AgentModel(Protocol):
    def start(
        self, instructions: str, functions: list[dict], *, history: tuple[tuple[str, str], ...] = ()
    ) -> Chat: ...


@dataclass(frozen=True)
class Topic:
    path: tuple[str, ...]
    questions: tuple[str, ...] = ()


class Library(Retriever, Protocol):
    def topics(self) -> tuple[Topic, ...]: ...

    def search_many(self, queries: list[SearchQuery], options: SearchOptions) -> ResearchBatch: ...

    def read_summary(self, chunk_id: str) -> dict: ...

    def read_outline(self, chunk_id: str) -> list[dict]: ...

    def read_document(
        self,
        chunk_id: str,
        *,
        section_id: str | None,
        page_radius: int | None,
        chunk_radius: int | None
    ) -> tuple[Evidence, ...]: ...

    def neighbours(self, chunk_id: str) -> tuple[Evidence, ...]: ...


@dataclass(frozen=True)
class WebHit:
    title: str
    url: str
    excerpt: str


class WebSearch(Protocol):
    def search(self, query: str) -> list[WebHit]: ...
