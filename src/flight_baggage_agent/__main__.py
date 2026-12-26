"""Command-line entry point for the baggage assistant."""

import argparse

from flight_baggage_agent.application.ports.language_model import ModelError
from flight_baggage_agent.interfaces.cli.agent import (
    add_agent_arguments,
    agent_provider,
    run_agent,
    validate_agent_arguments,
)
from flight_baggage_agent.interfaces.cli.retrieval import agent_backend


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="flight-baggage-agent",
        description="Hỏi về hành lý. Mặc định tra cứu một lần và đối chiếu song song theo từng vấn đề.",
    )
    parser.add_argument("--text", help="Hỏi một câu, thêm --chat để tiếp tục hội thoại.")
    parser.add_argument(
        "--backend", choices=("bm25", "gemini", "openrouter"),
        help="Mặc định dùng BM25 và embedding của dịch vụ đã chọn.",
    )
    add_agent_arguments(parser)
    parser.set_defaults(pipeline="parallel")
    args = parser.parse_args()
    validate_agent_arguments(parser, args)
    if args.text is not None and not args.text.strip():
        parser.error("--text cần một câu hỏi.")
    if args.text is None:
        args.chat = True
    try:
        args.backend = args.backend or agent_provider()
        run_agent(args, agent_backend(args), [args.text] if args.text else [])
    except ModelError as exc:
        parser.exit(1, f"{exc}\n")
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
