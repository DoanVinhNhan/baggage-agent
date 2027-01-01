"""Execute focused searches once and preserve every link to the evidence."""

from flight_baggage_agent.application.ports.retriever import Retriever, SearchResponse
from flight_baggage_agent.domain.models.base import DomainModel
from flight_baggage_agent.domain.models.evidence import Evidence
from flight_baggage_agent.domain.models.retrieval import RetrievalPlan


class QueryTrace(DomainModel):
    need_id: str
    query_id: str
    evidence_ids: tuple[str, ...]
    retrieval_mode: str
    fallback_reason: str | None
    freshness_warning: str | None
    conflict_warning: str | None
    filtered_outdated_sources: tuple[str, ...]


class RetrievalResult(DomainModel):
    plan: RetrievalPlan
    evidence: tuple[Evidence, ...]
    traces: tuple[QueryTrace, ...]

    @property
    def unplanned_item_ids(self) -> tuple[str, ...]:
        """Keep unresolved items distinct from attempted searches with zero hits."""
        covered = {n.item_id for n in self.plan.needs}
        return tuple(
            item.item_id for item in self.plan.normalized_input.items if item.item_id not in covered
        )

    @property
    def unscoped_policy_need_ids(self) -> tuple[str, ...]:
        """An airline match without an operator is a candidate for clarification."""
        return tuple(
            n.need_id
            for n in self.plan.needs
            if any(q.carrier is None and "airline_policy" in q.doc_categories for q in n.queries)
        )

    @property
    def empty_need_ids(self) -> tuple[str, ...]:
        found = {t.need_id for t in self.traces if t.evidence_ids}
        return tuple(n.need_id for n in self.plan.needs if n.need_id not in found)

    def evidence_for(self, need_id: str) -> tuple[Evidence, ...]:
        """Restore the target and local rank when reading a shared chunk."""
        need = next((n for n in self.plan.needs if n.need_id == need_id), None)
        if need is None:
            raise KeyError(need_id)
        by_id = {e.evidence_id: e for e in self.evidence}
        ids = dict.fromkeys(
            eid for t in self.traces if t.need_id == need_id for eid in t.evidence_ids
        )
        target = {"need_id": need_id, "segment_id": need.segment_id}
        return tuple(by_id[eid].model_copy(update=target) for eid in ids)


def execute_plan(
    plan: RetrievalPlan, retriever: Retriever, *, broaden_empty: bool = False
) -> RetrievalResult:
    # Never share responses across different filters, limits or conversations.
    cache: dict[tuple[str, str], SearchResponse] = {}
    pool: dict[str, Evidence] = {}
    by_chunk: dict[str, Evidence] = {}
    traces = []
    for need in plan.needs:
        found = False
        for query in need.all_queries:
            if query == need.broader_query and (found or not broaden_empty):
                continue
            text_key = " ".join(query.query_text.casefold().split())
            key = query.model_dump_json(exclude={"query_id", "query_text"}), text_key
            if key not in cache:
                cache[key] = retriever.search(query)
            response = cache[key]
            found = found or bool(response.hits)
            ids = []
            for hit in response.hits:
                if hit.baggage_scope not in ("both", query.baggage_type):
                    raise ValueError("evidence scope conflicts with search")
                # The trace owns the many-to-many mapping. The pool is need-neutral.
                if hit.segment_id and hit.segment_id != need.segment_id:
                    raise ValueError("evidence segment conflicts with search")
                candidate = hit.model_copy(update={"need_id": None, "segment_id": None})
                stored = by_chunk.setdefault(hit.chunk_id, candidate)
                if stored != candidate.model_copy(update={"evidence_id": stored.evidence_id}):
                    raise ValueError(f"inconsistent chunk: {hit.chunk_id}")
                if pool.setdefault(stored.evidence_id, stored) != stored:
                    raise ValueError(f"inconsistent evidence: {hit.evidence_id}")
                ids.append(stored.evidence_id)
            traces.append(
                QueryTrace(
                    need_id=need.need_id,
                    query_id=query.query_id,
                    evidence_ids=tuple(dict.fromkeys(ids)),
                    retrieval_mode=response.retrieval_mode,
                    fallback_reason=response.fallback_reason,
                    freshness_warning=response.freshness_warning,
                    conflict_warning=response.conflict_warning,
                    filtered_outdated_sources=response.filtered_outdated_sources,
                )
            )
    return RetrievalResult(plan=plan, evidence=tuple(pool.values()), traces=tuple(traces))
