"""Passenger CLI and composition root. Partner discovery is supplied by the runtime."""

import argparse
from pathlib import Path

from flight_baggage_agent.application.orchestrators.baggage_agent import BaggageAgent, Session
from flight_baggage_agent.application.orchestrators.baggage_assistant import (
    AssistantSession, BaggageAssistant, utcnow,
)
from flight_baggage_agent.application.ports.language_model import ModelError
from flight_baggage_agent.application.ports.partners import Partners
from flight_baggage_agent.interfaces.cli.agent import (
    build_agent_model, chat_loop, read_image, read_trip,
)
from flight_baggage_agent.interfaces.cli.retrieval import agent_backend


def build_assistant(library, *, partners: Partners | None = None, pipeline="parallel",
                    model_factory=build_agent_model, clock=utcnow, trace=None, observe=None):
    core = BaggageAgent(model_factory(), library, strict=True, pipeline=pipeline,
                        max_requests=6 if pipeline == "single" else None, trace=trace)
    return BaggageAssistant(core, model_factory(), partners, clock=clock, observe=observe)


def main(*, partners: Partners | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="flight-baggage-assistant",
        description="Tư vấn soạn đồ theo chuyến đi, kiểm tra cách mang và hạn mức hành lý.",
    )
    parser.add_argument("--text", help="Câu hỏi đầu tiên. Bỏ qua để mở hội thoại.")
    parser.add_argument("--chat", action="store_true", help="Tiếp tục sau câu đầu.")
    parser.add_argument("--flight", type=Path, help="Tệp Trip của hành trình đã biết.")
    parser.add_argument("--image", type=Path, action="append", default=[],
                        help="Ảnh để Baggage Agent kiểm tra. Có thể đính kèm nhiều ảnh.")
    parser.add_argument("--backend", choices=("bm25", "gemini", "openrouter"), default="bm25",
                        help="Cách tra cứu tài liệu. Mặc định dùng BM25 tại máy.")
    parser.add_argument("--pipeline", choices=("parallel", "single"), default="parallel",
                        help="Luồng kiểm tra của Baggage Agent.")
    args = parser.parse_args()
    if args.text is not None and not args.text.strip():
        parser.error("--text cần một câu hỏi.")
    try:
        trip = read_trip(args.flight)
        pending = [read_image(path) for path in args.image]
        agent = build_assistant(agent_backend(args), partners=partners, pipeline=args.pipeline)
        state = AssistantSession(core=Session(trip=trip))

        def reset():
            nonlocal state
            state = AssistantSession(core=Session(trip=trip))

        def ask(question):
            reply = agent.ask(question, state, images=tuple(pending))
            pending.clear()
            print(reply.render(), flush=True)
            for check in reply.checks:
                if check.citations:
                    print(check.render().removeprefix(check.text).strip(), flush=True)

        if args.text:
            ask(args.text)
        if args.chat or not args.text:
            chat_loop(ask, reset, pending)
    except ModelError as exc:
        parser.exit(1, f"{exc}\n")
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
