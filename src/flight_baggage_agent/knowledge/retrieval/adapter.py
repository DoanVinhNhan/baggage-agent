"""Map focused domain queries to the existing BM25/hybrid knowledge stack."""

from collections.abc import Callable

from flight_baggage_agent.application.ports.retriever import SearchResponse
from flight_baggage_agent.domain.models.evidence import Evidence
from flight_baggage_agent.domain.models.retrieval import SearchQuery

from ..metadata.schema import (
    DocumentChunk,
    SourceDocumentMetadata,
)
from .navigation import public_document
from .retriever import KnowledgeRetriever, RetrievalQuery, RetrievalResponse, RetrievedHit


def _evidence(hit: RetrievedHit) -> Evidence:
    return _passage(hit.document, hit.chunk)


def _passage(doc: SourceDocumentMetadata, chunk: DocumentChunk) -> Evidence:
    return Evidence(
        evidence_id=chunk.chunk_id,
        source_id=doc.source_id,
        chunk_id=chunk.chunk_id,
        title=doc.title,
        publisher=doc.publisher,
        version=doc.version,
        locator=chunk.locator.format_locator(),
        url=doc.official_url,
        effective_from=doc.effective_from,
        effective_to=doc.effective_to,
        effective_status=doc.effective_status.value,
        verification_status=doc.verification_status.value,
        authority_tier=doc.authority_tier.value,
        excerpt=chunk.text,
        baggage_scope=(
            doc.scope.baggage_scope.value
            if chunk.baggage_scope.value == "both"
            else chunk.baggage_scope.value
        ),
        public_for_llm=public_document(doc),
        review_overdue=doc.is_stale(),
        carriers=tuple(doc.scope.carriers or chunk.carriers),
        countries=tuple(doc.scope.countries),
        airports=tuple(doc.scope.airports),
        route_types=tuple(t.value for t in doc.scope.route_types),
    )


class KnowledgeRetrievalAdapter:
    def __init__(self, retriever: KnowledgeRetriever):
        self.retriever = retriever
        self.on_retrieval: Callable[[SearchQuery, RetrievalResponse], None] | None = None

    def search(self, query: SearchQuery) -> SearchResponse:
        payload = query.model_dump(mode="json", exclude={"query_id"})
        response = self.retriever.retrieve(RetrievalQuery.model_validate(payload))
        if self.on_retrieval is not None:
            self.on_retrieval(query, response)
        return SearchResponse(
            hits=tuple(
                _evidence(hit)
                for hit in response.hits
                if query.accepts_baggage(hit.document.scope.baggage_scope.value)
            ),
            navigation={
                hit.chunk.chunk_id: {
                    "match_level": hit.match_level,
                    **(
                        {"section_id": hit.section_id, "section_title": hit.section_title}
                        if hit.section_id
                        else {}
                    ),
                }
                for hit in response.hits
            },
            retrieval_mode=response.retrieval_mode,
            fallback_reason=response.fallback_reason,
            freshness_warning=response.freshness_warning,
            conflict_warning=response.conflict_warning,
            filtered_outdated_sources=tuple(response.filtered_outdated_sources),
        )

    def _center(self, chunk_id):
        center = self.retriever.chunks_by_id.get(chunk_id)
        if center is None or not public_document(self.retriever.docs_by_id[center.source_id]):
            raise ValueError("Không đọc được nguồn này.")
        return center

    def read_summary(self, chunk_id):
        center = self._center(chunk_id)
        nav = self.retriever.navigation
        summary = nav.summaries.get(center.source_id)
        if not summary:
            raise ValueError("Tài liệu chưa có tóm tắt.")
        return {"title": self.retriever.docs_by_id[center.source_id].title, "summary": summary}

    def read_outline(self, chunk_id):
        center = self._center(chunk_id)
        nav = self.retriever.navigation
        sections = []
        for entry in nav.entries["section"].values():
            if entry.source_id == center.source_id and any(
                c.chunk_id in nav.citable for c in nav.group(entry)
            ):
                group = nav.by_source[center.source_id]
                sections.append(
                    {
                        "section_id": entry.key,
                        "title": entry.title,
                        "page_start": group[entry.start].locator.page_start,
                        "page_end": group[entry.end].locator.page_end,
                        "current": entry.start <= center.chunk_index <= entry.end,
                    }
                )
        if not sections:
            raise ValueError("Tài liệu chưa có mục lục.")
        return sections

    def read_document(self, chunk_id, *, section_id=None, page_radius=None, chunk_radius=None):
        center = self._center(chunk_id)
        doc = self.retriever.docs_by_id[center.source_id]
        nav = self.retriever.navigation
        group = nav.by_source[doc.source_id]
        if section_id is not None:
            entry = nav.entries["section"].get(section_id)
            if not entry or entry.source_id != doc.source_id:
                raise ValueError("Đề mục không thuộc tài liệu của mã đã chọn.")
            group = nav.group(entry)
        elif page_radius is not None:
            first = center.locator.page_start - page_radius
            last = center.locator.page_end + page_radius
            group = [
                c for c in group if c.locator.page_start <= last and c.locator.page_end >= first
            ]
        else:
            radius = 1 if chunk_radius is None else chunk_radius
            group = [c for c in group if abs(c.chunk_index - center.chunk_index) <= radius]
        return tuple(
            _passage(doc, c)
            for c in group
            if c.chunk_id in nav.citable
            and (
                doc.scope.baggage_scope.value == "both"
                or c.baggage_scope.value in ("both", doc.scope.baggage_scope.value)
            )
        )

    def neighbours(self, chunk_id: str) -> tuple[Evidence, ...]:
        return tuple(e for e in self.read_document(chunk_id) if e.chunk_id != chunk_id)
