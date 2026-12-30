"""Boundaries for a single conversation. Provider history stays opaque to the domain."""

from dataclasses import dataclass, field
from typing import Callable, Literal, Protocol

from flight_baggage_agent.application.ports.baggage import Capability
from flight_baggage_agent.application.ports.retriever import ResearchBatch, Retriever, SearchOptions
from flight_baggage_agent.domain.models.evidence import Evidence
from flight_baggage_agent.domain.models.retrieval import SearchQuery


@dataclass(frozen=True)
class InputImage:
    """Original passenger image, without a local filename or remote URL."""

    media_type: Literal["image/jpeg", "image/png", "image/webp"]
    data: bytes = field(repr=False)

    def __post_init__(self):
        if self.media_type not in ("image/jpeg", "image/png", "image/webp") or not self.data:
            raise ValueError("Cần ảnh JPEG, PNG hoặc WebP có nội dung.")


# Same order as the passenger messages, with the current turn last.
ImageTurns = tuple[tuple[InputImage, ...], ...]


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

    def map_tool_results(self, project: Callable[[dict], dict]) -> None:
        """Refresh previous tool results, preserving model messages and call IDs."""
        ...

    def step(
        self, question: str | None, results: list[dict], *, tool_choice: ToolChoice = "required",
        json_output: bool = False,
    ) -> list[Call] | str: ...


class AgentModel(Protocol):
    def start(
        self, instructions: str, functions: list[dict], *,
        history: tuple[tuple[str, str], ...] = (), images: ImageTurns = (),
    ) -> Chat: ...


@dataclass(frozen=True)
class Topic:
    path: tuple[str, ...]
    questions: tuple[str, ...] = ()


class Library(Retriever, Protocol):
    def for_capability(self, capability: Capability) -> "Library":
        """Select a view for one call without modifying shared indexes."""
        ...

    def reference(self, kind: str, key: str) -> str: ...

    def topics(self) -> tuple[Topic, ...]: ...

    def lookup_ontology(self, terms: tuple[str, ...], options: SearchOptions) -> tuple[Topic, ...]:
        """Local navigation within this capability, without fetching evidence."""
        ...

    def search_many(self, queries: list[SearchQuery], options: SearchOptions) -> ResearchBatch: ...

    def chunk_info(self, chunk_id: str) -> dict[str, str]: ...

    def read_summary(self, chunk_id: str) -> dict: ...

    def read_outline(self, chunk_id: str) -> list[dict]: ...

    def read_document(
        self,
        chunk_id: str,
        *,
        section_id: str | None,
        chunk_radius: int | None
    ) -> tuple[Evidence, ...]: ...

    def neighbours(self, chunk_id: str) -> dict[str, Evidence]: ...


@dataclass(frozen=True)
class WebHit:
    title: str
    url: str
    excerpt: str


class WebSearch(Protocol):
    def search(self, query: str) -> list[WebHit]: ...
