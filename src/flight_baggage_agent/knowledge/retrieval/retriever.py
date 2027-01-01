"""Hybrid knowledge retriever with strict cabin/checked, temporal, and carrier filtering."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from pathlib import Path
from typing import Any, Literal
from unicodedata import normalize

from pydantic import BaseModel, ConfigDict, Field

from flight_baggage_agent.application.ports.retriever import CandidateThresholds
from flight_baggage_agent.knowledge.metadata.schema import (
    BaggageScope,
    DocCategory,
    DocumentChunk,
    EffectiveStatus,
    SourceCatalog,
    SourceDocumentMetadata,
    VerificationStatus,
)
from flight_baggage_agent.knowledge.ontology.matcher import OntologyMatcher
from flight_baggage_agent.knowledge.retrieval.baggage_scopes import Selection
from flight_baggage_agent.knowledge.retrieval.bm25_index import BM25Index, content_hash
from flight_baggage_agent.knowledge.retrieval.chunk_previews import (
    FILENAME as CHUNK_FILE, SECTION_FILENAME, load_previews, load_sections,
)
from flight_baggage_agent.knowledge.retrieval.navigation import LEVELS, Navigation, public_document
from flight_baggage_agent.knowledge.retrieval.openrouter_reranker import OpenRouterReranker
from flight_baggage_agent.knowledge.retrieval.query_encoder import QueryEncoder
from flight_baggage_agent.knowledge.retrieval.vector_index import VectorIndex


class RetrievalQuery(BaseModel):
    model_config = ConfigDict(frozen=True)

    query_text: str = Field(min_length=1)
    reliable_aliases_only: bool = False
    baggage_type: BaggageScope | None = None
    carrier: str | None = Field(
        default=None, description="Mã IATA hãng khai thác, ví dụ 'VN' hoặc 'VJ'"
    )
    country: str | None = Field(default=None, description="Mã quốc gia ISO alpha-2, ví dụ 'VN'")
    flight_date: date | None = None
    doc_categories: list[DocCategory] | None = None
    include_inactive: bool = False
    top_k: int = Field(default=5, ge=1, le=50)
    query_vector: list[float] | None = None
    level: Literal["auto", "document", "section", "chunk"] = "chunk"


class RetrievedHit(BaseModel):
    model_config = ConfigDict(frozen=True)

    chunk: DocumentChunk
    document: SourceDocumentMetadata
    score: float
    rerank_score: float | None = None
    bm25_score: float = 0.0
    vector_score: float = 0.0
    contract_source: dict[str, Any]
    match_level: str = "chunk"
    section_id: str | None = None
    section_title: str | None = None
    level_scores: dict[str, float] = Field(default_factory=dict)


class RetrievedGuide(BaseModel):
    """A document or heading that passed its own threshold."""

    anchor_id: str
    source_id: str
    section_id: str | None = None
    title: str
    summary: str = ""
    page_start: int
    page_end: int


class RetrievalResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    query_text: str
    rerank_model: str | None = None
    rerank_error: str | None = None
    rerank_cost_usd: float | None = None
    expanded_terms: list[str] = Field(default_factory=list)
    hits: list[RetrievedHit] = Field(default_factory=list)
    guides: list[RetrievedGuide] = Field(default_factory=list)
    filtered_outdated_sources: list[str] = Field(default_factory=list)
    has_multi_tier_sources: bool = False
    conflict_warning: str | None = None
    retrieval_mode: Literal["hybrid", "bm25_only", "bm25_fallback"] = "bm25_only"
    fallback_reason: str | None = None
    stale_sources: list[str] = Field(default_factory=list)
    unverified_sources: list[str] = Field(default_factory=list)
    partially_repealed_sources: list[str] = Field(default_factory=list)
    freshness_warning: str | None = None


def _baggage_compatible(chunk_scope: BaggageScope, requested: BaggageScope | None) -> bool:
    """Enforce zero cross-contamination between cabin and checked baggage."""
    if requested is None or requested == BaggageScope.BOTH:
        return True
    if requested == BaggageScope.CABIN:
        return chunk_scope in {BaggageScope.CABIN, BaggageScope.BOTH}
    if requested == BaggageScope.CHECKED:
        return chunk_scope in {BaggageScope.CHECKED, BaggageScope.BOTH}
    return chunk_scope == requested


def _carrier_compatible(doc: SourceDocumentMetadata, requested_carrier: str | None) -> bool:
    if not requested_carrier:
        return True
    # Generic regulations (empty carriers list) apply across carriers; airline-specific must match.
    if not doc.scope.carriers:
        return True
    return requested_carrier.upper() in [c.upper() for c in doc.scope.carriers]


def _country_compatible(doc: SourceDocumentMetadata, requested_country: str | None) -> bool:
    if not requested_country:
        return True
    if not doc.scope.countries or "INTL" in doc.scope.countries:
        return True
    return requested_country.upper() in [c.upper() for c in doc.scope.countries]


_ARTICLE = re.compile(r"\b(?:điều|article)\s+(\d+[a-z]?)\b(?!\.\d)", re.IGNORECASE)


def _ranks(scores):
    return {key: i for i, key in enumerate(sorted(scores, key=lambda k: (-scores[k], k)), 1)}


def _fuse(lexical, dense, *, navigation=False):
    if not dense:
        return lexical
    if navigation:
        # Heading and summary scores have few lexical matches. Retain cosine
        # distances so common words cannot flatten a strong semantic match.
        peak = max(lexical.values(), default=1.0)
        return {
            k: max(0.0, dense.get(k, 0.0)) + 0.12 * lexical.get(k, 0.0) / peak
            for k in lexical.keys() | dense.keys()
        }
    bm, vec = _ranks(lexical), _ranks(dense)
    return {
        k: (0.4 / (60 + bm[k]) if k in bm else 0.0) + (0.6 / (60 + vec[k]) if k in vec else 0.0)
        for k in bm.keys() | vec.keys()
    }


class KnowledgeRetriever:
    """Combines hard metadata filtering with Ontology-expanded BM25 & RRF Dense Vector search."""

    def __init__(
        self,
        *,
        catalog: SourceCatalog,
        chunks: list[DocumentChunk],
        bm25_index: BM25Index | None = None,
        vector_index: VectorIndex | None = None,
        ontology_matcher: OntologyMatcher | None = None,
        query_encoder: QueryEncoder | None = None,
        navigation: Navigation | None = None,
        indexes: dict[str, BM25Index] | None = None,
    ) -> None:
        self.catalog = catalog
        self.docs_by_id = catalog.by_id()
        self.chunks = chunks
        self.chunks_by_id = {c.chunk_id: c for c in chunks}
        self.bm25 = bm25_index or BM25Index.build(chunks)
        self.navigation = navigation or Navigation(self.docs_by_id, chunks)
        self.indexes = {"chunk": self.bm25, **(indexes or {})}
        for level in ("document", "section"):
            if level not in self.indexes and self.navigation.entries[level]:
                self.indexes[level] = BM25Index.build_texts(self.navigation.texts(level))
        self.vector = vector_index or VectorIndex.empty()
        self.ontology = ontology_matcher
        self.query_encoder = query_encoder
        self.reranker: OpenRouterReranker | None = None

    @classmethod
    def from_paths(
        cls,
        *,
        catalog_path: Path,
        chunks_path: Path,
        bm25_path: Path | None = None,
        embeddings_path: Path | None = None,
        index_manifest_path: Path | None = None,
        ontology_path: Path | None = None,
        query_encoder: QueryEncoder | None = None,
        guides_path: Path | None = None,
    ) -> KnowledgeRetriever:
        catalog = SourceCatalog.model_validate_json(catalog_path.read_text(encoding="utf-8"))
        chunks = [
            DocumentChunk.model_validate(json.loads(line))
            for line in chunks_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        nav = Navigation(
            catalog.by_id(), chunks, guides_path or chunks_path.parent / "document_guides"
        )
        nav.chunk_summaries = load_previews(chunks_path.with_name(CHUNK_FILE), chunks)
        nav.section_summaries = load_sections(chunks_path.with_name(SECTION_FILENAME), nav)
        indexes = {}
        fingerprints = {}
        for level in LEVELS:
            items = nav.texts(level)
            if not items:
                continue
            path = bm25_path
            if path and level != "chunk":
                path = path.with_name(f"bm25_{level}.json")
            index = BM25Index.load(path) if path and path.is_file() else None
            fingerprints[level] = content_hash(items)
            if not index or index.chunks_sha256 != fingerprints[level]:
                index = BM25Index.build_texts(items)
            indexes[level] = index
        vector = VectorIndex.empty()
        if embeddings_path is not None:
            vector = VectorIndex.load(embeddings_path, index_manifest_path)
            if vector.is_available and "content_sha256" in vector.manifest:
                expected = [key for level in LEVELS for key in nav.entries[level]]
                if (
                    vector.manifest["content_sha256"] != fingerprints
                    or vector.chunk_ids != expected
                    or vector.dimension != vector.manifest.get("dimension")
                    or (query_encoder is not None and query_encoder.model_name != vector.model_name)
                    or vector.manifest.get("npz_sha256")
                    != hashlib.sha256(embeddings_path.read_bytes()).hexdigest()
                ):
                    raise ValueError("Chỉ mục vector đã cũ. Chạy build_search_indexes.py --embed.")
        ontology = (
            OntologyMatcher.from_json(ontology_path)
            if (ontology_path and ontology_path.is_file())
            else None
        )
        return cls(
            catalog=catalog,
            chunks=chunks,
            bm25_index=indexes.get("chunk"),
            navigation=nav,
            indexes=indexes,
            vector_index=vector,
            ontology_matcher=ontology,
            query_encoder=query_encoder,
        )

    def retrieve(
        self, query: RetrievalQuery, *, encode: bool = True, rerank: bool = True,
        thresholds: CandidateThresholds | None = None, selection: Selection | None = None,
    ) -> RetrievalResponse:
        allowed_chunk_ids: set[str] = set()
        outdated_excluded: set[str] = set()

        for chunk in self.chunks:
            if selection is not None and chunk.chunk_id not in selection.chunks:
                continue
            doc = self.docs_by_id.get(chunk.source_id)
            if (
                doc is None
                or not public_document(doc)
                or chunk.chunk_id not in self.navigation.citable
            ):
                continue

            if query.doc_categories is not None and doc.doc_category not in query.doc_categories:
                continue

            if not query.include_inactive and not doc.is_effective_on(query.flight_date):
                outdated_excluded.add(doc.source_id)
                continue

            if not _baggage_compatible(doc.scope.baggage_scope, query.baggage_type):
                continue
            if not _baggage_compatible(chunk.baggage_scope, query.baggage_type):
                continue

            if query.carrier and chunk.carriers and query.carrier.upper() not in chunk.carriers:
                continue
            if not _carrier_compatible(doc, query.carrier):
                continue

            if not _country_compatible(doc, query.country):
                continue

            allowed_chunk_ids.add(chunk.chunk_id)

        expanded_terms = []
        if thresholds is None and selection is None and self.ontology and self.indexes:
            expanded_terms = self.ontology.expand_query_terms(
                query.query_text, reliable_only=query.reliable_aliases_only
            )
        # A guide is eligible only when it leads to an in-scope passage.
        nav = self.navigation
        eligible = {"chunk": allowed_chunk_ids}
        # When legacy embeddings lack newly split passages, let the guides
        # nominate them too. Never override an explicitly requested level.
        use_guides = query.level == "auto" or (
            "level" not in query.model_fields_set
            and bool(nav.summaries)
            and (query.query_vector is not None or self.query_encoder is not None)
            and self.vector.is_available
            and not allowed_chunk_ids.issubset(self.vector.chunk_ids)
        )
        levels = LEVELS if use_guides else (query.level,)
        for level in levels:
            if level != "chunk":
                eligible[level] = {
                    key
                    for key, entry in nav.entries[level].items()
                    if (selection is None or key in selection.complete)
                    and any(c.chunk_id in allowed_chunk_ids for c in nav.group(entry))
                }
        # Also rank passages inside any document / section selected above.
        lexical = {
            level: (
                self.indexes[level].score_candidates(
                    query.query_text, allowed_chunk_ids=ids, extra_terms=expanded_terms
                )
                if level in self.indexes
                else {}
            )
            for level, ids in eligible.items()
        }
        retrieval_mode: Literal["hybrid", "bm25_only", "bm25_fallback"] = "bm25_only"
        fallback_reason: str | None = None

        active_query_vector: list[float] | None = query.query_vector
        if active_query_vector is not None:
            if not self.vector.is_available:
                retrieval_mode = "bm25_fallback"
                fallback_reason = "vector_index_unavailable"
                active_query_vector = None
            elif len(active_query_vector) != self.vector.dimension:
                retrieval_mode = "bm25_fallback"
                fallback_reason = "query_vector_dimension_mismatch"
                active_query_vector = None
        elif self.query_encoder is not None and self.vector.is_available:
            index_model = self.vector.model_name
            if (
                index_model is not None and index_model != self.query_encoder.model_name
            ) or self.vector.dimension != self.query_encoder.dimension:
                retrieval_mode = "bm25_fallback"
                fallback_reason = "vector_model_mismatch"
            else:
                encoded = self.query_encoder.encode_query(query.query_text) if encode else None
                if encoded is not None and len(encoded) == self.vector.dimension:
                    active_query_vector = encoded
                else:
                    retrieval_mode = "bm25_fallback"
                    fallback_reason = "query_encoder_unavailable"

        elif self.query_encoder is not None:
            retrieval_mode, fallback_reason = "bm25_fallback", "vector_index_unavailable"

        dense = {}
        if active_query_vector is not None and self.vector.is_available:
            dense = self.vector.score_candidates(
                active_query_vector, allowed_chunk_ids=set().union(*eligible.values())
            )
            if dense and any(key in dense for level in levels for key in eligible[level]):
                retrieval_mode = "hybrid"
                if any(key not in dense for level in levels for key in eligible[level]):
                    fallback_reason = "partial_vector_coverage"
            else:
                retrieval_mode, fallback_reason = "bm25_fallback", "vector_level_unavailable"

        guides = []
        if thresholds is not None:
            matched, guides = self._qualifying_matches(
                query, thresholds, levels, eligible, lexical, dense, expanded_terms
            )
            # Preserve source order. No fusion, tier boost, diversification or paid reranker.
            top_items = [
                (cid, 0.0, int(self.chunks_by_id[cid].authority_tier.value)) for cid in matched
            ]
            ranker = ranking = None
            rerank_scores = {}
        else:
            matched, top_items, ranker, ranking, rerank_scores = self._rank(
                query, eligible, lexical, dense, use_guides, rerank
            )

        hits: list[RetrievedHit] = []
        tiers_seen: set[int] = set()
        stale_sources_set: set[str] = set()
        unverified_sources_set: set[str] = set()
        partially_repealed_set: set[str] = set()
        ref_date = query.flight_date or date.today()
        for cid, total_score, tier in top_items:
            chunk = self.chunks_by_id[cid]
            doc = self.docs_by_id[chunk.source_id]
            tiers_seen.add(tier)
            if doc.is_stale(ref_date):
                stale_sources_set.add(doc.source_id)
            if doc.verification_status in {
                VerificationStatus.UNVERIFIED,
                VerificationStatus.PRELIMINARY,
            }:
                unverified_sources_set.add(doc.source_id)
            if doc.effective_status == EffectiveStatus.PARTIALLY_REPEALED:
                partially_repealed_set.add(doc.source_id)
            level, key, _, parts = matched[cid]
            section_id = nav.section_for.get(cid)
            section = nav.entries["section"].get(section_id)
            hits.append(
                RetrievedHit(
                    match_level=level,
                    section_id=section_id,
                    section_title=section.title if section else None,
                    level_scores=parts,
                    chunk=chunk,
                    document=doc,
                    score=round(total_score, 6),
                    rerank_score=rerank_scores.get(cid),
                    bm25_score=round(lexical[level].get(key, 0.0), 6),
                    vector_score=round(dense.get(key, 0.0), 6),
                    contract_source=chunk.to_contract_source(doc),
                )
            )

        stale_sources = sorted(stale_sources_set)
        unverified_sources = sorted(unverified_sources_set)
        partially_repealed_sources = sorted(partially_repealed_set)
        freshness_parts: list[str] = []
        if stale_sources:
            freshness_parts.append(f"quá hạn rà soát ({', '.join(stale_sources)})")
        if unverified_sources:
            freshness_parts.append(
                f"chưa kiểm định pháp lý chính thức ({', '.join(unverified_sources)})"
            )
        if partially_repealed_sources:
            freshness_parts.append(
                f"hết hiệu lực một phần ({', '.join(partially_repealed_sources)})"
            )
        freshness_warning = (
            "Cần đối chiếu văn bản gốc trước khi kết luận cứng đối với nguồn: "
            + "; ".join(freshness_parts)
            + "."
            if freshness_parts
            else None
        )

        has_multi_tier = len(tiers_seen) > 1
        conflict_warning: str | None = None
        if 1 in tiers_seen and 2 in tiers_seen:
            conflict_warning = (
                "Kết quả chứa cả quy định bắt buộc (Cấp 1) và chính sách hãng khai thác (Cấp 2); "
                "cần áp dụng ngưỡng nghiêm ngặt hơn hoặc kiểm tra xung đột."
            )

        return RetrievalResponse(
            query_text=query.query_text,
            expanded_terms=expanded_terms,
            rerank_model=ranker.model if ranking else None,
            rerank_error=ranking.error if ranking else None,
            rerank_cost_usd=ranking.cost_usd if ranking else None,
            hits=hits,
            guides=guides,
            filtered_outdated_sources=sorted(outdated_excluded),
            has_multi_tier_sources=has_multi_tier,
            conflict_warning=conflict_warning,
            retrieval_mode=retrieval_mode,
            fallback_reason=fallback_reason,
            stale_sources=stale_sources,
            unverified_sources=unverified_sources,
            partially_repealed_sources=partially_repealed_sources,
            freshness_warning=freshness_warning,
        )

    def _qualifying_matches(self, query, thresholds, levels, eligible, lexical, dense, expanded_terms):
        """Keep independent matches. Only a direct chunk match can produce a chunk summary."""
        passed = {}
        for level in levels:
            index = self.indexes.get(level)
            weight = index.query_weight(query.query_text, expanded_terms) if index else 0
            passed[level] = {
                key for key in eligible[level]
                if dense.get(key, 0) >= thresholds.min_cosine
                or (weight and lexical[level].get(key, 0) >= thresholds.min_bm25 * weight)
            }

        direct = passed.get("chunk", set())
        matched = {
            c.chunk_id: ("chunk", c.chunk_id, 0.0, {})
            for c in self.chunks if c.chunk_id in direct
        }
        guides = []
        for level in ("document", "section"):
            for key, entry in self.navigation.entries[level].items():
                if key not in passed.get(level, ()):
                    continue
                group = self.navigation.group(entry)
                anchor = next(c for c in group if c.chunk_id in eligible["chunk"])
                guides.append(RetrievedGuide(
                    anchor_id=anchor.chunk_id, source_id=entry.source_id,
                    section_id=key if level == "section" else None,
                    title=entry.title,
                    summary=(self.navigation.summaries.get(key, "") if level == "document"
                             else self.navigation.section_summary(entry)),
                    page_start=group[0].locator.page_start, page_end=group[-1].locator.page_end,
                ))
        return matched, guides

    def _rank(self, query, eligible, lexical, dense, use_guides, rerank):
        nav = self.navigation
        allowed_chunk_ids = eligible["chunk"]
        scores = {}
        for level, ids in eligible.items():
            vs = {key: dense[key] for key in ids if key in dense}
            scores[level] = _fuse(lexical[level], vs, navigation=level != "chunk")
        # Document and heading scores steer the passage ranking. An explicit
        # level returns one best eligible passage per matched navigation unit.
        matched = {}
        if use_guides:
            ranked = {level: _ranks(values) for level, values in scores.items()}
            # Let each navigation result nominate only its strongest eligible
            # passage. Otherwise all chunks of a long source get the same bonus.
            representatives = {}
            for level in ("document", "section"):
                for key in ranked[level]:
                    ids = (
                        c.chunk_id
                        for c in nav.group(nav.entries[level][key])
                        if c.chunk_id in allowed_chunk_ids
                    )
                    representatives[key] = max(ids, key=lambda cid: scores["chunk"].get(cid, 0.0))
            for cid in allowed_chunk_ids:
                chunk = self.chunks_by_id[cid]
                unit = {
                    "chunk": cid,
                    "section": nav.section_for.get(cid),
                    "document": chunk.source_id,
                }
                weights = {"chunk": 1.0, "section": 0.85, "document": 0.50}
                parts = {
                    level: weight / (5 + ranked[level][unit[level]])
                    for level, weight in weights.items()
                    if unit[level] in ranked[level]
                    and (level == "chunk" or representatives[unit[level]] == cid)
                }
                if parts:
                    winner = max(parts, key=parts.get)
                    matched[cid] = (winner, unit[winner], sum(parts.values()), parts)
        else:
            level = query.level
            for key, value in scores[level].items():
                if level == "chunk":
                    cid = key
                else:
                    group = nav.group(nav.entries[level][key])
                    ids = (c.chunk_id for c in group if c.chunk_id in allowed_chunk_ids)
                    cid = max(ids, key=lambda k: scores["chunk"].get(k, 0.0))
                matched[cid] = (level, key, value, {level: value})

        scored: list[tuple[str, float, int]] = []
        tier_weight = {1: 1.05, 2: 1.0, 3: 0.96, 4: 0.92, 5: 0.72}
        requested = set(_ARTICLE.findall(normalize("NFC", query.query_text).casefold()))
        for cid, (_, _, base_score, _) in matched.items():
            chunk = self.chunks_by_id[cid]
            tier = int(chunk.authority_tier.value)
            # Prefer the named article to another passage that merely mentions it.
            if requested:
                section = nav.entries["section"].get(nav.section_for.get(cid))
                heading = section.title if section else chunk.locator.section_title or ""
                article = _ARTICLE.match(normalize("NFC", heading).casefold())
                if article and article[1] in requested:
                    base_score *= 1.1
            scored.append((cid, base_score * tier_weight.get(tier, 0.85), tier))

        # Higher score first; lower authority_tier (1 = mandatory law) breaks ties.
        scored.sort(key=lambda item: (-item[1], item[2], item[0]))

        # Source diversification: keep at most 2 chunks per source_id on the first pass
        # so one verbose document cannot crowd out authoritative sources in top_k.
        selected: list[tuple[str, float, int]] = []
        deferred: list[tuple[str, float, int]] = []
        per_source_counts: dict[str, int] = {}
        for item in scored:
            sid = self.chunks_by_id[item[0]].source_id
            if per_source_counts.get(sid, 0) < 2:
                selected.append(item)
                per_source_counts[sid] = per_source_counts.get(sid, 0) + 1
            else:
                deferred.append(item)

        ordered = selected + deferred
        ranker = self.reranker if rerank else None
        ranking = None
        rerank_scores = {}
        if ranker and min(len(ordered), ranker.candidates) > 1:
            # Keep the original tail if top_k exceeds the paid shortlist size.
            pool = ordered[:ranker.candidates]
            ranking = ranker.rank(
                query.query_text, [self.chunks_by_id[cid].text for cid, _, _ in pool]
            )
            if not ranking.error:
                rerank_scores = {
                    cid: ranking.scores[i] for i, (cid, _, _) in enumerate(pool)
                }
                ordered[:len(pool)] = sorted(
                    pool, key=lambda row: -rerank_scores[row[0]]
                )
        top_items = ordered[:query.top_k]

        return matched, top_items, ranker, ranking, rerank_scores
