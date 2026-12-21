"""Inspect one free-text turn as a NormalizedInput or the exact model JSON."""

import argparse
from pathlib import Path

from flight_baggage_agent.application.ports.language_model import ModelError
from flight_baggage_agent.domain.models.input import AgentInput
from flight_baggage_agent.infrastructure.llm.gemini import GeminiLanguageModel
from flight_baggage_agent.interfaces.cli.input_normalizer import build_normalizer

ONTOLOGY = Path(__file__).resolve().parents[2] / "data/processed/ontology/ontology_v0.json"


def main() -> None:
    parser = argparse.ArgumentParser(description="Đọc một câu hành lý bằng Gemini.")
    parser.add_argument("text", nargs="?", help="Câu hỏi gửi tới Gemini.")
    parser.add_argument(
        "--check", action="store_true", help="Kiểm tra quyền đọc model, không gửi câu hỏi."
    )
    parser.add_argument("--raw", action="store_true", help="In nguyên văn JSON từ model.")
    args = parser.parse_args()
    if args.check and (args.text is not None or args.raw):
        parser.error("Dùng --check riêng, không kèm câu hỏi hoặc --raw.")
    if not args.check and not (args.text or "").strip():
        parser.error("Cần nhập một câu hỏi.")
    try:
        if args.check:
            model = GeminiLanguageModel.from_env()
            model.check_access()
            print(f"Đọc được thông tin {model.model}. Model hỗ trợ generateContent.")
            return
        turn = AgentInput(conversation_id="cli", raw_text=args.text)
        service = build_normalizer(ONTOLOGY)
        if args.raw:
            print(service.generate(turn))
        else:
            print(service.normalize(turn).model_dump_json(indent=2))
    except (ModelError, OSError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
