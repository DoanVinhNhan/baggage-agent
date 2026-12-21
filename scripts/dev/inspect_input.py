"""Inspect one free-text turn as a NormalizedInput or the exact model JSON."""

import argparse
from pathlib import Path

from flight_baggage_agent.application.ports.language_model import ModelError
from flight_baggage_agent.domain.models.input import AgentInput
from flight_baggage_agent.interfaces.cli.input_normalizer import build_normalizer

ONTOLOGY = Path(__file__).resolve().parents[2] / "data/processed/ontology/ontology_v0.json"


def main() -> None:
    parser = argparse.ArgumentParser(description="Đọc một câu hành lý bằng Gemini.")
    parser.add_argument("text", help="Câu hỏi gửi tới Gemini.")
    parser.add_argument("--raw", action="store_true", help="In nguyên văn JSON từ model.")
    args = parser.parse_args()
    if not args.text.strip():
        parser.error("Cần nhập một câu hỏi.")
    turn = AgentInput(conversation_id="cli", raw_text=args.text)
    try:
        service = build_normalizer(ONTOLOGY)
        if args.raw:
            print(service.generate(turn))
        else:
            print(service.normalize(turn).model_dump_json(indent=2))
    except (ModelError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
