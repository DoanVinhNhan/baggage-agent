"""Build the same local knowledge store for the assistant and development tools."""

import os
from pathlib import Path

from flight_baggage_agent.application.ports.retriever import SearchOptions
from flight_baggage_agent.interfaces.cli.agent import search_options
from flight_baggage_agent.knowledge.retrieval import (
    GeminiQueryEncoder,
    KnowledgeRetriever,
    OpenRouterEncoder,
)
from flight_baggage_agent.knowledge.retrieval.adapter import KnowledgeRetrievalAdapter
from flight_baggage_agent.knowledge.retrieval.openrouter_reranker import OpenRouterReranker
from flight_baggage_agent.knowledge.retrieval.semantic_index import SemanticIndex

ROOT = Path(__file__).resolve().parents[4]
if not (ROOT / "data/raw/catalog.json").is_file():
    ROOT = Path.cwd()
DATA = ROOT / "data"
ONTOLOGY = DATA / "processed/ontology/ontology_v0.json"


def agent_search(args) -> SearchOptions:
    return search_options(args, default="v4" if args.backend == "openrouter" else "baseline")


def backend(mode: str, options: SearchOptions = SearchOptions()) -> KnowledgeRetrievalAdapter:
    if mode not in ("openrouter", "gemini", "bm25"):
        raise ValueError("Backend tra cứu không hợp lệ.")
    embeddings = manifest = encoder = None
    if mode == "openrouter":
        embeddings = DATA / "indexes/embeddings_openrouter.npz"
        manifest = DATA / "indexes/index_manifest_openrouter.json"
        if not embeddings.is_file() or not manifest.is_file():
            raise FileNotFoundError("Thiếu chỉ mục OpenRouter. Chạy build_search_indexes.py --embed.")
        if not os.environ.get("OPENROUTER_API_KEY"):
            raise ValueError("Chưa đặt OPENROUTER_API_KEY.")
        encoder = OpenRouterEncoder()
    elif mode == "gemini":
        embeddings = DATA / "indexes/embeddings_gemini_v0.npz"
        manifest = DATA / "indexes/index_manifest_gemini.json"
        if not embeddings.is_file() or not manifest.is_file():
            raise FileNotFoundError("Thiếu chỉ mục Gemini hoặc tệp mô tả chỉ mục.")
        if not os.environ.get("GEMINI_API_KEY"):
            raise ValueError("Chưa đặt GEMINI_API_KEY.")
        encoder = GeminiQueryEncoder()
    adapter = KnowledgeRetrievalAdapter(
        KnowledgeRetriever.from_paths(
            catalog_path=DATA / "raw/catalog.json",
            chunks_path=DATA / "processed/chunks.jsonl",
            bm25_path=DATA / "indexes/bm25_v0.json",
            ontology_path=ONTOLOGY,
            embeddings_path=embeddings,
            index_manifest_path=manifest,
            query_encoder=encoder,
        )
    )
    adapter.search_options = options
    if options.doc2query and mode != "openrouter" and options.thresholds is None:
        raise ValueError("Doc2Query cần --backend openrouter để dùng BGE-M3.")
    if options.semantic:
        adapter.semantic_index = SemanticIndex.load(
            DATA, dense=mode == "openrouter" and options.thresholds is None, questions=options.doc2query,
        )
    return adapter


def agent_backend(args) -> KnowledgeRetrievalAdapter:
    adapter = backend(args.backend, agent_search(args))
    if args.backend == "openrouter" and args.pipeline != "parallel":
        adapter.retriever.reranker = OpenRouterReranker.from_env()
    return adapter
