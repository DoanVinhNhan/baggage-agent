"""Evaluation suite measuring metadata, locators, recall@k, MRR, ontology & safety guards."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from flight_baggage_agent.knowledge.metadata.schema import (
    BaggageScope,
    DocCategory,
    DocumentChunk,
    EffectiveStatus,
    SourceCatalog,
)
from flight_baggage_agent.knowledge.metadata.validator import MetadataValidator
from flight_baggage_agent.knowledge.ontology.matcher import OntologyMatcher
from flight_baggage_agent.knowledge.retrieval.retriever import (
    KnowledgeRetriever,
    RetrievalQuery,
)


class RetrievalEvalCase(BaseModel):
    model_config = ConfigDict(frozen=True)

    query_id: str
    query_text: str
    expected_source_ids: list[str] = Field(min_length=1)
    baggage_type: BaggageScope | None = None
    carrier: str | None = None
    flight_date: date | None = None
    doc_categories: list[DocCategory] | None = None
    forbidden_source_ids: list[str] = Field(default_factory=list)
    item_group: str = "general"


class OntologyEvalCase(BaseModel):
    model_config = ConfigDict(frozen=True)

    case_id: str
    raw_text: str
    expected_categories: list[str]


class EvaluationMetrics(BaseModel):
    model_config = ConfigDict(frozen=True)

    metadata_completeness_rate: float
    valid_locator_rate: float
    source_recall_at_k: float
    mrr: float
    ontology_mapping_accuracy: float
    cross_baggage_leak_rate: float
    outdated_doc_filter_rate: float
    top_k: int
    total_retrieval_queries: int
    total_ontology_cases: int
    per_baggage_scope: dict[str, dict[str, float]] = Field(default_factory=dict)
    per_item_group: dict[str, dict[str, float]] = Field(default_factory=dict)
    failed_queries: list[dict[str, Any]] = Field(default_factory=list)


def _load_query_vectors(path: Path | None) -> dict[str, list[float]]:
    if path is None or not path.is_file():
        return {}
    data = np.load(path, allow_pickle=False)
    q_ids = [str(x) for x in data["query_ids"].tolist()]
    vecs = data["vectors"]
    return {qid: vecs[i].astype(float).tolist() for i, qid in enumerate(q_ids)}


def evaluate_knowledge_stack(
    *,
    repo_root: Path,
    catalog: SourceCatalog,
    chunks: list[DocumentChunk],
    retriever: KnowledgeRetriever,
    retrieval_cases: list[RetrievalEvalCase],
    ontology_matcher: OntologyMatcher,
    ontology_cases: list[OntologyEvalCase],
    top_k: int = 5,
    query_vectors_path: Path | None = None,
    verify_files_on_disk: bool = True,
) -> EvaluationMetrics:
    validator = MetadataValidator(repo_root)
    report = validator.validate_all(catalog, chunks, verify_files_on_disk=verify_files_on_disk)

    metadata_ok_rate = 1.0 if report.is_valid else max(
        0.0, 1.0 - len(report.errors) / max(len(catalog.documents), 1)
    )
    valid_locator_rate = report.valid_locator_rate
    q_vecs = _load_query_vectors(query_vectors_path)

    hits_count = 0
    rr_sum = 0.0
    leak_count = 0
    scope_checks = 0
    outdated_checks = 0
    outdated_filtered_ok = 0

    scope_buckets: dict[str, list[float]] = {}
    group_buckets: dict[str, list[float]] = {}
    failed_queries: list[dict[str, Any]] = []

    docs_by_id = catalog.by_id()
    inactive_source_ids = {
        d.source_id
        for d in catalog.documents
        if d.effective_status in {EffectiveStatus.EXPIRED, EffectiveStatus.SUPERSEDED}
    }

    for case in retrieval_cases:
        resp = retriever.retrieve(
            RetrievalQuery(
                query_text=case.query_text,
                baggage_type=case.baggage_type,
                carrier=case.carrier,
                flight_date=case.flight_date,
                doc_categories=case.doc_categories,
                top_k=top_k,
                query_vector=q_vecs.get(case.query_id),
            )
        )
        returned_source_ids = [h.document.source_id for h in resp.hits]

        # Recall@k and MRR
        first_rank: int | None = None
        for idx, sid in enumerate(returned_source_ids, start=1):
            if sid in case.expected_source_ids:
                first_rank = idx
                break

        hit_flag = 1.0 if first_rank is not None else 0.0
        hits_count += int(hit_flag)
        if first_rank is not None:
            rr_sum += 1.0 / first_rank
        else:
            failed_queries.append(
                {
                    "query_id": case.query_id,
                    "query_text": case.query_text,
                    "expected": case.expected_source_ids,
                    "got": returned_source_ids,
                }
            )

        scope_key = case.baggage_type.value if case.baggage_type else "any"
        scope_buckets.setdefault(scope_key, []).append(hit_flag)
        group_buckets.setdefault(case.item_group, []).append(hit_flag)

        # Cross-baggage leak check (must never return checked-only for cabin or vice versa)
        if case.baggage_type in {BaggageScope.CABIN, BaggageScope.CHECKED}:
            scope_checks += 1
            forbidden_scope = (
                BaggageScope.CHECKED
                if case.baggage_type == BaggageScope.CABIN
                else BaggageScope.CABIN
            )
            if any(h.chunk.baggage_scope == forbidden_scope for h in resp.hits):
                leak_count += 1

        # Outdated/superseded document filtering check
        for fsid in case.forbidden_source_ids:
            if fsid not in docs_by_id:
                continue  # An absent source cannot exercise the time filter.
            if fsid in inactive_source_ids or not docs_by_id[fsid].is_effective_on(case.flight_date):
                outdated_checks += 1
                if fsid not in returned_source_ids:
                    outdated_filtered_ok += 1

    # Ontology evaluation
    ont_correct = 0
    for ocase in ontology_cases:
        matched = ontology_matcher.match_text(ocase.raw_text)
        got_cats = [m.category_id for m in matched]
        if all(cat in got_cats for cat in ocase.expected_categories) and (
            len(got_cats) == len(ocase.expected_categories) if not ocase.expected_categories else True
        ):
            ont_correct += 1

    n_ret = max(len(retrieval_cases), 1)
    n_ont = max(len(ontology_cases), 1)

    return EvaluationMetrics(
        metadata_completeness_rate=round(metadata_ok_rate, 4),
        valid_locator_rate=round(valid_locator_rate, 4),
        source_recall_at_k=round(hits_count / n_ret, 4),
        mrr=round(rr_sum / n_ret, 4),
        ontology_mapping_accuracy=round(ont_correct / n_ont, 4),
        cross_baggage_leak_rate=round(leak_count / max(scope_checks, 1), 4),
        outdated_doc_filter_rate=round(
            outdated_filtered_ok / outdated_checks if outdated_checks else 1.0, 4
        ),
        top_k=top_k,
        total_retrieval_queries=len(retrieval_cases),
        total_ontology_cases=len(ontology_cases),
        per_baggage_scope={
            k: {"recall_at_k": round(sum(v) / len(v), 4), "count": float(len(v))}
            for k, v in scope_buckets.items()
        },
        per_item_group={
            k: {"recall_at_k": round(sum(v) / len(v), 4), "count": float(len(v))}
            for k, v in group_buckets.items()
        },
        failed_queries=failed_queries,
    )
