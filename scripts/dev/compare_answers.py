"""Compare four approaches on identical questions. Offline preview by default."""

import argparse
import json
from time import monotonic

from inspect_retrieval import (
    AgentInput,
    PlanningError,
    RetrievalPlanner,
    build_answer_generator,
    build_normalizer,
    build_query_generator,
    clarify,
    execute_plan,
    render_answer,
)

from flight_baggage_agent.application.orchestrators.baggage_agent import BaggageAgent
from flight_baggage_agent.application.ports.language_model import ModelError
from flight_baggage_agent.infrastructure.llm.agent import GeminiAgentModel
from flight_baggage_agent.infrastructure.llm.gemini import GeminiLanguageModel
from flight_baggage_agent.infrastructure.llm.openrouter import OpenRouterModel
from flight_baggage_agent.interfaces.cli.agent import (
    add_research_options,
    agent_provider,
    build_agent_model,
    research_options,
)
from flight_baggage_agent.interfaces.cli.retrieval import DATA, ONTOLOGY, agent_backend, backend

CASES = DATA / "eval/domain/answer-comparison-v1.json"
MODES = ("plain", "google", "legacy", "agent")


def direct(model, text, google):
    payload = {"contents": [{"role": "user", "parts": [{"text": text}]}]}
    if google:
        payload["tools"] = [{"googleSearch": {}}]
    candidate = model.request(payload)
    answer = "".join(
        p.get("text", "") for p in candidate["content"]["parts"] if not p.get("thought")
    )
    if not answer.strip():
        raise ModelError("Gemini trả về văn bản trống.")
    if google:
        metadata = candidate.get("groundingMetadata") or {}
        urls = [
            c["web"]["uri"]
            for c in metadata.get("groundingChunks", [])
            if c.get("web", {}).get("uri")
        ]
        answer += "\n\n" + (
            "\n".join(dict.fromkeys(urls))
            if urls
            else "Không có liên kết đối chiếu từ Google Search."
        )
    return answer


def measure(mode, text, args):
    if mode == "agent":
        models = [build_agent_model()]
    elif mode == "legacy":
        models = [
            GeminiLanguageModel.from_env(),
            GeminiLanguageModel.for_queries(),
            GeminiLanguageModel.for_answers(),
        ]
    else:
        models = [GeminiAgentModel.from_env()]
    store = agent_backend(args) if mode == "agent" else None
    if mode == "legacy":
        store = backend(args.backend)
    started = monotonic()
    try:
        if mode in ("plain", "google"):
            reply = direct(models[0], text, mode == "google")
        elif mode == "agent":
            agent = BaggageAgent(
                models[0], store, top_k=args.top_k, strict=args.strict,
                no_request_limit=bool(args.no_request_limit),
                search_options=store.search_options, **research_options(args)
            )
            answer = agent.ask(text)
            reply = answer.render()
            if store.retriever.reranker:
                ranked = [s for s in answer.searches if s.get("rerank_model")]
                missing = sum(s["rerank_cost_usd"] is None for s in ranked)
                cost = sum(s["rerank_cost_usd"] or 0 for s in ranked)
                print(f"Xếp hạng lại {len(ranked)} lượt · {cost:.8f} USD · {missing} lượt thiếu phí")
        else:
            plan = RetrievalPlanner(top_k=args.top_k).plan_turn(
                AgentInput(conversation_id="eval", raw_text=text),
                build_normalizer(ONTOLOGY, model=models[0]),
                build_query_generator(model=models[1]),
            )
            answer = build_answer_generator(model=models[2]).answer(execute_plan(plan, store))
            reply = render_answer(answer)
    except PlanningError as exc:
        reply = clarify(exc)
    seconds = monotonic() - started
    n = sum(m.requests_sent for m in models)
    enc = getattr(store.retriever.query_encoder, "requests_sent", 0) if store else 0
    tokens = sum(m.total_tokens for m in models)
    print(f"### {mode} · {', '.join(m.model for m in models)}\n")
    print(reply)
    if isinstance(models[0], OpenRouterModel):
        cost = models[0].turn_cost_usd
        print(
            f"Chi phí OpenRouter {cost:.8f} USD"
            if cost is not None
            else "Chưa rõ chi phí OpenRouter."
        )
    print(
        f"\n*{seconds:.2f} giây · {n} lượt sinh · {enc} lượt embedding · {tokens or 'Chưa rõ'} token*\n",
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser(
        description="So sánh câu trả lời. Mặc định chỉ xem trước, không gửi yêu cầu."
    )
    parser.add_argument("--live", action="store_true", help="Thực sự gọi API và dùng quota.")
    parser.add_argument("--case", action="append", help="Mã tình huống, có thể chọn nhiều lần.")
    parser.add_argument("--mode", choices=MODES, action="append")
    parser.add_argument(
        "--strict", action="store_true", help="Kiểm tra chặt đầu ra của chế độ agent."
    )
    parser.add_argument("--backend", choices=("gemini", "bm25", "openrouter"), default="bm25")
    add_research_options(parser)
    parser.add_argument("--top-k", type=int, choices=range(1, 51))
    args = parser.parse_args()
    if args.pipeline == "parallel" and args.top_k is not None:
        parser.error("Parallel dùng ngưỡng. Hãy bỏ --top-k.")
    if args.no_request_limit and args.pipeline != "parallel":
        parser.error("--no-request-limit cần --pipeline parallel.")
    args.top_k = args.top_k or 3
    cases = json.loads(CASES.read_text(encoding="utf-8"))["cases"]
    if args.case and set(args.case) - {c["id"] for c in cases}:
        parser.error("Mã tình huống không tồn tại.")
    if args.live and not args.case:
        parser.error("Chọn rõ --case để giới hạn số lượt gọi API.")
    modes = args.mode or MODES
    if args.live:
        try:
            if agent_provider() == "openrouter":
                modes = args.mode or ("agent",)
                if set(modes) != {"agent"}:
                    parser.error("OpenRouter hỗ trợ --mode agent. Các chế độ khác dùng Gemini.")
        except ValueError as exc:
            parser.error(str(exc))
    print("# Đối chiếu chất lượng trả lời\n")
    print(
        "Chấm từng tiêu chí từ 0 đến 2 điểm. Xét đúng trọng tâm, chính xác, căn cứ, phạm vi, đầy đủ, hành động và mức cần thiết của câu hỏi thêm.\n"
    )
    if not args.live:
        print("Xem trước ngoại tuyến. Chưa gọi dịch vụ.\n")
    for case in cases:
        if args.case and case["id"] not in args.case:
            continue
        print(f"## {case['id']}\n\n{case['text']}\n")
        if args.live:
            for mode in dict.fromkeys(modes):
                try:
                    measure(mode, case["text"], args)
                except (ModelError, OSError, ValueError) as exc:
                    parser.exit(1, f"Dừng ở {mode}. {exc}\n")
        print("**Điểm cần kiểm tra**  \n" + case["review"] + "\n")


if __name__ == "__main__":
    main()
