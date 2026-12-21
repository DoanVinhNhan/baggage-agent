"""Inspect one free-text turn as a NormalizedInput or the exact model JSON."""

import argparse
import json
from pathlib import Path

from flight_baggage_agent.application.orchestrators.query_generator import query_schema
from flight_baggage_agent.application.orchestrators.retrieval_planner import (
    PlanningError,
    RetrievalPlanner,
)
from flight_baggage_agent.application.ports.language_model import ModelError
from flight_baggage_agent.application.skills import query_instructions
from flight_baggage_agent.domain.models.input import AgentInput
from flight_baggage_agent.infrastructure.llm.gemini import (
    GeminiLanguageModel,
    generation_payload,
    input_model_name,
    query_model_name,
)
from flight_baggage_agent.interfaces.cli.input_normalizer import (
    build_normalizer,
    build_query_generator,
)

ONTOLOGY = Path(__file__).resolve().parents[2] / "data/processed/ontology/ontology_v0.json"


class OfflinePreview:
    """Render the same input as the provider without credentials or transport."""

    def __init__(self, *, raw: bool):
        self.raw = raw

    def generate(self, *, instructions: str, message: str, schema: dict) -> str:
        body = generation_payload(instructions=instructions, message=message, schema=schema)
        if self.raw:
            return json.dumps(body, ensure_ascii=False, indent=2)
        messages = [body["systemInstruction"], *body["contents"]]
        attachments = sum("text" not in part for msg in messages for part in msg["parts"])
        return (
            "Xem trước ngoại tuyến. Chưa gửi yêu cầu tới Gemini.\n"
            f"Model dự kiến: {input_model_name()}.\n"
            f"Chỉ dẫn hệ thống và danh mục gồm {len(instructions)} ký tự.\n"
            f"Số tệp đính kèm: {attachments}. Đầu ra yêu cầu theo mẫu JSON.\n"
            f"Nội dung người dùng: {message}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Đọc một câu hành lý bằng Gemini.")
    parser.add_argument("text", nargs="?", help="Câu hỏi gửi tới Gemini.")
    parser.add_argument(
        "--check", action="store_true", help="Kiểm tra quyền đọc model, không gửi câu hỏi."
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Xem trước ngoại tuyến, không cần khóa API."
    )
    parser.add_argument(
        "--raw",
        action="store_true",
        help="In phản hồi gốc. Nếu bước tạo truy vấn lỗi, giữ lại phản hồi chuẩn hóa đã kiểm tra.",
    )
    parser.add_argument(
        "--with-queries",
        action="store_true",
        help="Gọi riêng model viết truy vấn sau khi kiểm tra đầu vào. Tối đa hai lượt.",
    )
    args = parser.parse_args()
    if args.check and (args.text is not None or args.raw or args.dry_run or args.with_queries):
        parser.error("Dùng --check riêng.")
    if not args.check and not (args.text or "").strip():
        parser.error("Cần nhập một câu hỏi.")
    try:
        if args.check:
            model = GeminiLanguageModel.from_env()
            model.check_access()
            print(f"Đọc được thông tin {model.model}. Model hỗ trợ generateContent.")
            return
        turn = AgentInput(conversation_id="cli", raw_text=args.text)
        if args.dry_run:
            preview = build_normalizer(ONTOLOGY, model=OfflinePreview(raw=args.raw))
            first = preview.generate(turn)
            if args.with_queries and args.raw:
                print(
                    json.dumps(
                        {
                            "normalization": {
                                "model": input_model_name(),
                                "body": json.loads(first),
                            },
                            "queries": {
                                "model": query_model_name(),
                                "instructions": query_instructions(),
                                "schema": query_schema(),
                                "message": None,
                            },
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
            else:
                print(first)
                if args.with_queries:
                    print(f"Model viết truy vấn: {query_model_name()}. Chờ đầu vào đã kiểm tra.")
            return
        service = build_normalizer(ONTOLOGY)
        if args.with_queries:
            writer = build_query_generator()
            if args.raw:
                first = service.generate(turn)
                context = service.parse(turn, first)
                try:
                    second = json.loads(writer.generate(context))
                except (ModelError, PlanningError, json.JSONDecodeError) as exc:
                    # Preserve the validated first reply for inspect_retrieval.py --input-reply.
                    print(first, flush=True)
                    reason = (
                        "Model viết truy vấn trả về JSON không hợp lệ."
                        if isinstance(exc, json.JSONDecodeError)
                        else str(exc)
                    )
                    parser.exit(
                        1,
                        f"{reason}\nĐã in riêng dữ liệu chuẩn hóa. Có thể lưu lại để dùng với --input-reply.\n",
                    )
                print(
                    json.dumps(
                        {"normalization": json.loads(first), "queries": second}, ensure_ascii=False
                    )
                )
            else:
                print(RetrievalPlanner().plan_turn(turn, service, writer).model_dump_json(indent=2))
        elif args.raw:
            print(service.generate(turn))
        else:
            print(service.normalize(turn).model_dump_json(indent=2))
    except (ModelError, OSError, PlanningError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
