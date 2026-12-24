"""Map focused domain queries to the existing BM25/hybrid knowledge stack."""

from collections import defaultdict
from collections.abc import Callable

from flight_baggage_agent.application.ports.agent import Topic
from flight_baggage_agent.application.ports.retriever import ResearchBatch, SearchOptions, SearchResponse
from flight_baggage_agent.domain.models.evidence import Evidence
from flight_baggage_agent.domain.models.retrieval import SearchQuery

from ..metadata.schema import (
    DocumentChunk,
    SourceDocumentMetadata,
)
from .semantic_index import SemanticIndex
from .semantic_search import resolve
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
        self.search_options = SearchOptions()
        self.semantic_index: SemanticIndex | None = None
        self.on_retrieval: Callable[[SearchQuery, RetrievalResponse], None] | None = None

    def topics(self) -> tuple[Topic, ...]:
        if self.semantic_index is None:
            return ()
        vocab = self.semantic_index.vocab
        questions = defaultdict(list)
        for qid, owner in vocab.owners.items():
            questions[owner].append(vocab.questions[qid])
        return tuple(
            Topic(node.labels, tuple(questions[node.key]))
            for node in sorted(vocab.nodes.values(), key=lambda n: n.path)
        )

    def search(self, query: SearchQuery) -> SearchResponse:
        return self._search(query, encode=True)

    def search_many(self, queries: list[SearchQuery], options: SearchOptions) -> ResearchBatch:
        # One batch always shares the same verified segment and filters.
        index = self.semantic_index
        if index is None or not queries:
            raise ValueError("Chưa cấu hình chỉ mục ngữ nghĩa.")
        encoder = self.retriever.query_encoder
        dense = index.vectors.is_available
        if dense and (
            encoder is None or encoder.model_name != index.vectors.model_name
            or encoder.dimension != index.vectors.dimension
            or self.retriever.vector.model_name != index.vectors.model_name
        ):
            raise ValueError("Cần cùng model embedding cho tài liệu và Ontology.")
        inputs, results = [], []
        for query in queries:
            vector = encoder.encode_query(query.query_text) if dense else None
            inputs.append((query.query_text, vector))
            results.append((query, self._search(query, vector, encode=not dense)))
        directions = resolve(index, inputs, options)
        for key, text in directions.expansions:
            query = queries[0].model_copy(update={"query_id": "expanded/" + key, "query_text": text})
            results.append((query, self._search(query, index.vector(key), encode=False, rerank=False)))
        mode = "lexical"
        if dense:
            mode = "hybrid" if all(v is not None for _, v in inputs) else "degraded"
        return ResearchBatch(
            results=tuple(results), semantic_mode=mode,
            concepts=directions.concepts if options.suggestions else (),
            questions=directions.suggestions if options.suggestions else (),
        )

    def _search(self, query, vector=None, *, encode: bool, rerank=True):
        payload = query.model_dump(mode="json", exclude={"query_id"})
        response = self.retriever.retrieve(
            RetrievalQuery.model_validate({**payload, "query_vector": vector}),
            encode=encode, rerank=rerank,
        )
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
            rerank_model=response.rerank_model,
            rerank_error=response.rerank_error,
            rerank_cost_usd=response.rerank_cost_usd,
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
