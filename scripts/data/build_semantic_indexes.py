"""Validate the local vocabulary and optionally embed only labels and generated questions."""

import argparse
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts/data"))
from build_search_indexes import embed  # noqa: E402

from flight_baggage_agent.knowledge.retrieval.openrouter_encoder import OpenRouterEncoder  # noqa: E402
from flight_baggage_agent.knowledge.retrieval.semantic_index import SemanticIndex, Vocabulary  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Kiểm tra chỉ mục Ontology và Doc2Query.")
    parser.add_argument("--embed", action="store_true", help="Tạo vector BGE-M3 qua OpenRouter, có tính phí.")
    parser.add_argument("--batch-size", type=int, choices=range(1, 65), default=64)
    args = parser.parse_args()
    data = ROOT / "data"
    vocab = Vocabulary.read(data / "processed/ontology")
    print(f"{len(vocab.nodes)} nút, {len(vocab.questions)} câu hỏi.", flush=True)
    if args.embed:
        folder = data / "indexes/semantic_v1"
        folder.mkdir(exist_ok=True)
        with httpx.Client() as client:
            def post(url, headers, payload, timeout):
                return client.post(url, headers=headers, json=payload, timeout=timeout)

            encoder = OpenRouterEncoder(http_post=post)
            try:
                embed(list(vocab.items()), encoder, folder, batch_size=args.batch_size)
            finally:
                print(f"{encoder.requests_sent} yêu cầu, {encoder.tokens} token, {encoder.cost:.8f} USD.")
    index = SemanticIndex.load(data, dense=args.embed, questions=True)
    print(f"BM25 có {index.bm25.num_docs} nút. BGE-M3 có {len(index.vectors.chunk_ids)} vector được kiểm tra.")


if __name__ == "__main__":
    main()
