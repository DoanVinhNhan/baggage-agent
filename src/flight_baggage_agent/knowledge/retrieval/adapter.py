"""Map focused domain queries to the existing BM25/hybrid knowledge stack."""

from collections.abc import Callable

from flight_baggage_agent.application.ports.retriever import SearchResponse
from flight_baggage_agent.domain.models.evidence import Evidence
from flight_baggage_agent.domain.models.retrieval import SearchQuery

from ..metadata.schema import (
    DocCategory,
    DocumentChunk,
    SourceDocumentMetadata,
    UsageRights,
)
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
        public_for_llm=(
            doc.usage_rights in {UsageRights.PUBLIC, UsageRights.PUBLIC_GUIDANCE_ONLY}
            and doc.doc_category
            not in {DocCategory.PROJECT_SPECIFICATION, DocCategory.TECHNICAL_INTEGRATION}
        ),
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
                if hit.document.scope.baggage_scope.value in ("both", query.baggage_type)
            ),
            retrieval_mode=response.retrieval_mode,
            fallback_reason=response.fallback_reason,
            freshness_warning=response.freshness_warning,
            conflict_warning=response.conflict_warning,
            filtered_outdated_sources=tuple(response.filtered_outdated_sources),
        )

    def neighbours(self, chunk_id: str) -> tuple[Evidence, ...]:
        center = self.retriever.chunks_by_id[chunk_id]
        doc = self.retriever.docs_by_id[center.source_id]
        return tuple(
            _passage(doc, chunk)
            for chunk in self.retriever.chunks
            if chunk.source_id == center.source_id
            and (
                doc.scope.baggage_scope.value == "both"
                or chunk.baggage_scope.value in ("both", doc.scope.baggage_scope.value)
            )
            and abs(chunk.chunk_index - center.chunk_index) == 1
        )
