"""Map focused domain queries to the existing BM25/hybrid knowledge stack."""

from flight_baggage_agent.application.ports.retriever import SearchResponse
from flight_baggage_agent.domain.models.evidence import Evidence
from flight_baggage_agent.domain.models.retrieval import SearchQuery

from .retriever import KnowledgeRetriever, RetrievalQuery, RetrievedHit


def _evidence(hit: RetrievedHit) -> Evidence:
    doc, chunk = hit.document, hit.chunk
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
        baggage_scope=chunk.baggage_scope.value,
    )


class KnowledgeRetrievalAdapter:
    def __init__(self, retriever: KnowledgeRetriever):
        self.retriever = retriever

    def search(self, query: SearchQuery) -> SearchResponse:
        payload = query.model_dump(mode="json", exclude={"query_id"})
        response = self.retriever.retrieve(RetrievalQuery.model_validate(payload))
        return SearchResponse(
            hits=tuple(_evidence(hit) for hit in response.hits),
            retrieval_mode=response.retrieval_mode,
            fallback_reason=response.fallback_reason,
            freshness_warning=response.freshness_warning,
            conflict_warning=response.conflict_warning,
            filtered_outdated_sources=tuple(response.filtered_outdated_sources),
        )
