"""Map focused domain queries to the existing BM25/hybrid knowledge stack."""

from collections import defaultdict
from collections.abc import Callable
from copy import copy

from flight_baggage_agent.application.ports.agent import Topic
from flight_baggage_agent.application.ports.baggage import Capability
from flight_baggage_agent.application.ports.retriever import GuideMatch, ResearchBatch, SearchOptions, SearchResponse
from flight_baggage_agent.domain.models.evidence import Evidence
from flight_baggage_agent.domain.models.retrieval import SearchQuery

from ..metadata.schema import (
    DocumentChunk,
    SourceDocumentMetadata,
)
from .baggage_scopes import Selection, select_vocabulary
from .semantic_index import SemanticIndex, Vocabulary
from .semantic_search import lookup_nodes, resolve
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
        # Allocate from the whole snapshot in source and reading order. Queries never
        # allocate codes, even when the first result is in the middle of a document.
        nav = retriever.navigation
        documents = sorted(retriever.docs_by_id)
        units = {
            "D": documents,
            "H": (e.key for sid in documents for e in nav.by_document.get(sid, ())),
            "C": (c.chunk_id for sid in documents for c in
                  sorted(nav.by_source.get(sid, ()), key=lambda c: c.chunk_index)),
        }
        self._references = {
            kind: {key: f"{kind}{i}" for i, key in enumerate(keys, 1)}
            for kind, keys in units.items()
        }
        self.search_options = SearchOptions()
        self.semantic_index: SemanticIndex | None = None
        self._selection: Selection | None = None
        self._vocabulary: Vocabulary | None = None
        self.on_retrieval: Callable[[SearchQuery, RetrievalResponse], None] | None = None

    def for_capability(self, capability: Capability) -> "KnowledgeRetrievalAdapter":
        if self._selection is not None:
            raise ValueError("Cần chọn phạm vi từ kho đầy đủ.")
        if capability is Capability.AGENT:
            return self
        view = copy(self)
        view._selection = Selection.build(self.retriever.navigation, capability)
        if self.semantic_index is not None:
            view._vocabulary = select_vocabulary(self.semantic_index.vocab, capability)
        return view

    def _visible(self, chunk_id):
        return self._selection is None or chunk_id in self._selection.chunks

    def _complete(self, key):
        return self._selection is None or key in self._selection.complete

    def reference(self, kind: str, key: str) -> str:
        try:
            return self._references[kind][key]
        except KeyError:
            raise ValueError("Mã không thuộc phiên bản kho đang dùng.") from None

    def topics(self) -> tuple[Topic, ...]:
        if self.semantic_index is None:
            return ()
        vocab = self._vocabulary or self.semantic_index.vocab
        questions = defaultdict(list)
        for qid, owner in vocab.owners.items():
            questions[owner].append(vocab.questions[qid])
        return tuple(
            Topic(node.labels, tuple(questions[node.key]))
            for node in sorted(vocab.nodes.values(), key=lambda n: n.path)
        )

    def lookup_ontology(self, terms: tuple[str, ...], options: SearchOptions) -> tuple[Topic, ...]:
        index = self.semantic_index
        if index is None or not options.ontology:
            return ()
        vocab = self._vocabulary or index.vocab
        # No external encoder or document lookup. Use the same scoped aliases as expansion.
        keys = lookup_nodes(index, terms, options, vocabulary=self._vocabulary)
        questions = defaultdict(list)
        # An example attached only to an item can introduce an unrelated action.
        remaining = options.hints if options.suggestions and options.doc2query else 0
        if remaining:
            actions = {key for key in keys if vocab.nodes[key].path[0] == "A"}
            for qid, owner in vocab.owners.items():
                if owner in actions and len(questions[owner]) < 2:
                    questions[owner].append(vocab.questions[qid])
                    remaining -= 1
                    if not remaining:
                        break
        return tuple(Topic(vocab.nodes[key].labels, tuple(questions[key])) for key in keys)

    def search(self, query: SearchQuery) -> SearchResponse:
        return self._search(query, encode=True)

    def search_many(self, queries: list[SearchQuery], options: SearchOptions) -> ResearchBatch:
        if options.thresholds is not None:
            # The parallel planner has already picked topics and scoped each question.
            # Never reinterpret the plan or add a second set of semantic queries.
            results = tuple(
                (q, self._search(q, encode=True, rerank=False, thresholds=options.thresholds))
                for q in queries
            )
            return ResearchBatch(results=results)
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
            results.append((query, self._search(
                query, vector, encode=not dense, thresholds=options.thresholds,
            )))
        directions = resolve(index, inputs, options, vocabulary=self._vocabulary)
        for key, text in directions.expansions:
            query = queries[0].model_copy(update={"query_id": "expanded/" + key, "query_text": text})
            results.append((query, self._search(
                query, index.vector(key), encode=False, rerank=False, thresholds=options.thresholds,
            )))
        mode = "lexical"
        if dense:
            mode = "hybrid" if all(v is not None for _, v in inputs) else "degraded"
        return ResearchBatch(
            results=tuple(results), semantic_mode=mode,
            concepts=directions.concepts if options.suggestions else (),
            questions=directions.suggestions if options.suggestions else (),
        )

    def _search(self, query, vector=None, *, encode: bool, rerank=True, thresholds=None):
        payload = query.model_dump(mode="json", exclude={"query_id"})
        response = self.retriever.retrieve(
            RetrievalQuery.model_validate({**payload, "query_vector": vector}),
            encode=encode, rerank=rerank, thresholds=thresholds, selection=self._selection,
        )
        if self.on_retrieval is not None:
            self.on_retrieval(query, response)
        return SearchResponse(
            hits=tuple(
                _evidence(hit)
                for hit in response.hits
                if query.accepts_baggage(hit.document.scope.baggage_scope.value)
            ),
            guides=tuple(
                GuideMatch(
                    anchor=_passage(self.retriever.docs_by_id[g.source_id], self._center(g.anchor_id)),
                    section_id=g.section_id, title=g.title, summary=g.summary,
                    page_start=g.page_start, page_end=g.page_end,
                )
                for g in response.guides
            ),
            navigation={
                hit.chunk.chunk_id: {"match_level": hit.match_level, **self.chunk_info(hit.chunk.chunk_id)}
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
        if center is None or not self._visible(chunk_id) or not public_document(self.retriever.docs_by_id[center.source_id]):
            raise ValueError("Không đọc được nguồn này.")
        return center

    def chunk_info(self, chunk_id):
        center = self._center(chunk_id)
        nav = self.retriever.navigation
        info = {
            "summary": nav.chunk_summaries.get(chunk_id, ""),
            "doc_summary": nav.summaries.get(center.source_id, "") if self._complete(center.source_id) else "",
        }
        section = nav.sections.get(nav.reading_section.get(chunk_id))
        if section:
            info.update(section_id=section.key, section_title=section.title,
                        section_summary=nav.section_summary(section) if self._complete(section.key) else "")
        return info

    def read_summary(self, chunk_id):
        center = self._center(chunk_id)
        nav = self.retriever.navigation
        summary = nav.summaries.get(center.source_id)
        if not summary or not self._complete(center.source_id):
            raise ValueError("Tài liệu chưa có tóm tắt.")
        return {"title": self.retriever.docs_by_id[center.source_id].title, "summary": summary}

    def read_outline(self, chunk_id):
        center = self._center(chunk_id)
        nav = self.retriever.navigation
        sections = []
        for entry in nav.by_document.get(center.source_id, ()):
            if any(
                c.chunk_id in nav.citable and self._visible(c.chunk_id) for c in nav.group(entry)
            ):
                group = nav.by_source[center.source_id]
                sections.append(
                    {
                        "section_id": entry.key,
                        "summary": nav.section_summary(entry) if self._complete(entry.key) else "",
                        "title": entry.title,
                        "page_start": group[entry.start].locator.page_start,
                        "page_end": group[entry.end].locator.page_end,
                        "current": entry.start <= center.chunk_index <= entry.end,
                    }
                )
        if not sections:
            raise ValueError("Tài liệu chưa có mục lục.")
        return sections

    def read_document(self, chunk_id, *, section_id=None, chunk_radius=None):
        center = self._center(chunk_id)
        doc = self.retriever.docs_by_id[center.source_id]
        nav = self.retriever.navigation
        group = nav.by_source[doc.source_id]
        if section_id is not None:
            entry = nav.sections.get(section_id)
            if not entry or entry.source_id != doc.source_id:
                raise ValueError("Đề mục không thuộc tài liệu của mã đã chọn.")
            group = nav.group(entry)
        else:
            radius = 1 if chunk_radius is None else chunk_radius
            group = [c for c in group if abs(c.chunk_index - center.chunk_index) <= radius]
        return tuple(
            _passage(doc, c)
            for c in group
            if c.chunk_id in nav.citable and self._visible(c.chunk_id)
            and (
                doc.scope.baggage_scope.value == "both"
                or c.baggage_scope.value in ("both", doc.scope.baggage_scope.value)
            )
        )

    def neighbours(self, chunk_id: str) -> dict[str, Evidence]:
        center = self._center(chunk_id).chunk_index
        return {
            "previous" if self._center(e.chunk_id).chunk_index < center else "next": e
            for e in self.read_document(chunk_id, chunk_radius=1) if e.chunk_id != chunk_id
        }
