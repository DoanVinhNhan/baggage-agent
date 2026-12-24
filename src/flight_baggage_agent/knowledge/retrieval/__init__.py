"""Hybrid (BM25 + Dense Vector + Hard Metadata Filter) knowledge retrieval."""

from flight_baggage_agent.knowledge.retrieval.bm25_index import BM25Index
from flight_baggage_agent.knowledge.retrieval.openrouter_encoder import OpenRouterEncoder
from flight_baggage_agent.knowledge.retrieval.query_encoder import (
    DEFAULT_GEMINI_DIM,
    GEMINI_EMBEDDING_MODEL,
    GeminiBatchEmbedder,
    GeminiQueryEncoder,
    QueryEncoder,
)
from flight_baggage_agent.knowledge.retrieval.retriever import (
    KnowledgeRetriever,
    RetrievalQuery,
    RetrievalResponse,
    RetrievedHit,
)
from flight_baggage_agent.knowledge.retrieval.vector_index import VectorIndex

__all__ = [
    "BM25Index",
    "DEFAULT_GEMINI_DIM",
    "GEMINI_EMBEDDING_MODEL",
    "GeminiBatchEmbedder",
    "GeminiQueryEncoder",
    "KnowledgeRetriever",
    "OpenRouterEncoder",
    "QueryEncoder",
    "RetrievalQuery",
    "RetrievalResponse",
    "RetrievedHit",
    "VectorIndex",
]
