"""Inspect model-written searches for text or the offline baseline for saved inputs."""

import argparse
import json
import os
import sys
from collections.abc import Iterator
from pathlib import Path

from flight_baggage_agent.application.orchestrators.answer_generator import (
    AnswerGenerator,
)
from flight_baggage_agent.application.orchestrators.retrieval_executor import (
    execute_plan,
)
from flight_baggage_agent.application.orchestrators.retrieval_planner import (
    PlanningError,
    RetrievalPlanner,
)
from flight_baggage_agent.application.ports.language_model import ModelError
from flight_baggage_agent.domain.models.input import AgentInput, NormalizedInput
from flight_baggage_agent.domain.models.retrieval import RetrievalPlan
from flight_baggage_agent.interfaces.cli.agent import (
    add_research_options,
    agent_provider,
    run_agent,
    search_options,
)
from flight_baggage_agent.interfaces.cli.answer import (
    build_answer_generator,
    render_answer,
)
from flight_baggage_agent.interfaces.cli.input_normalizer import (
    build_normalizer,
    build_query_generator,
)
from flight_baggage_agent.knowledge.retrieval import (
    GeminiQueryEncoder,
    KnowledgeRetriever,
    OpenRouterEncoder,
)
from flight_baggage_agent.application.ports.retriever import SearchOptions
from flight_baggage_agent.knowledge.retrieval.semantic_index import SemanticIndex
from flight_baggage_agent.knowledge.retrieval.adapter import KnowledgeRetrievalAdapter
from flight_baggage_agent.knowledge.retrieval.openrouter_reranker import OpenRouterReranker

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
ONTOLOGY = DATA / "processed/ontology/ontology_v0.json"
EXAMPLE = ROOT / "tests/fixtures/retrieval/fish_sauce.json"


class SavedReply:
    """Replay model text through the same validator, without credentials or model access."""

    def __init__(self, output: dict):
        self.output = output

    def generate(self, *, instructions: str, message: str, schema: dict) -> str:
        return json.dumps(self.output, ensure_ascii=False)


def split_replay(output: dict) -> tuple[dict, dict]:
    """Accept both independent replies and legacy combined offline fixtures."""
    if "normalization" in output or "queries" in output:
        first, second = output.get("normalization"), output.get("queries")
        if not isinstance(first, dict) or not isinstance(second, dict):
            raise ValueError("Cần đủ hai phản hồi chuẩn hóa và tạo truy vấn.")
        return first, second
    first = {key: value for key, value in output.items() if key != "search_needs"}
    return first, {"search_needs": output.get("search_needs")}


def turns(path: Path | None, text: str | None) -> Iterator[AgentInput]:
    if text is not None:
        yield AgentInput(conversation_id="cli", raw_text=text)
        return
    if path is None:
        raise ValueError("Thiếu tệp chứa các câu thử.")
    # Only send the input text, never regression labels or expected answers.
    for case in json.loads(path.read_text(encoding="utf-8"))["cases"]:
        yield AgentInput(conversation_id=case["id"], raw_text=case["text"])


def agent_search(args):
    return search_options(args, default="v4" if args.backend == "openrouter" else "baseline")


def backend(mode: str, options: SearchOptions = SearchOptions()) -> KnowledgeRetrievalAdapter | None:
    if mode == "plan":
        return None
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
    if options.doc2query and mode != "openrouter":
        raise ValueError("Doc2Query cần --backend openrouter để dùng BGE-M3.")
    if options.semantic:
        adapter.semantic_index = SemanticIndex.load(
            DATA, dense=mode == "openrouter", questions=options.doc2query,
        )
    return adapter


def report(
    plan: RetrievalPlan,
    adapter: KnowledgeRetrievalAdapter | None,
    *,
    broaden_empty: bool = False,
    answerer: AnswerGenerator | None = None,
) -> None:
    if answerer is not None:
        if adapter is None:
            raise ValueError("Cần tra cứu tài liệu trước khi trả lời.")
        result = execute_plan(plan, adapter, broaden_empty=broaden_empty)
        if any(t.retrieval_mode == "bm25_fallback" for t in result.traces):
            print("Một số truy vấn chỉ dùng BM25 vì không lấy được embedding.", file=sys.stderr)
        print(render_answer(answerer.answer(result)))
        return
    planned = {n.item_id for n in plan.needs}
    for item in plan.normalized_input.items:
        if item.item_id not in planned:
            print(f"Chưa lập truy vấn cho {item.item_id}. Cần xác nhận tên vật.")
    result = execute_plan(plan, adapter, broaden_empty=broaden_empty) if adapter else None
    traces = {t.query_id: t for t in result.traces} if result else {}
    for need in plan.needs:
        target = need.item_id or need.baggage_id or "Hành trình"
        print(f"  {target} · {need.segment_id or 'Chưa rõ chặng'} · {need.purpose}")
        for index, query in enumerate(need.all_queries):
            if query == need.broader_query:
                print(f"    Mở rộng · {query.query_text}")
                if query.query_id not in traces:
                    print("    Chưa thực hiện truy vấn mở rộng.")
                    continue
            else:
                prefix = ("VI · ", "EN · ")[index] if len(need.queries) == 2 else ""
                print(f"    {prefix}{query.query_text}")
            if index == 0:
                if query.country or query.carrier or query.flight_date:
                    print(
                        f"    {query.country or '?'} · {query.carrier or '?'} · {query.flight_date or '?'}"
                    )
                if not query.carrier and "airline_policy" in query.doc_categories:
                    print("    Chưa xác định hãng khai thác. Cần xác nhận phạm vi chính sách.")
            if result:
                trace = traces[query.query_id]
                print(f"    {trace.retrieval_mode}")
                for warning in (
                    trace.fallback_reason,
                    trace.freshness_warning,
                    trace.conflict_warning,
                ):
                    if warning:
                        print(f"    {warning}")
        if result:
            hits = result.evidence_for(need.need_id)
            if not hits:
                print("    Không tìm thấy đoạn phù hợp với bộ lọc.")
            for rank, hit in enumerate(hits, start=1):
                print(f"    {rank}. {hit.title} · {hit.locator} · {hit.chunk_id}")
                print(f"       {' '.join(hit.excerpt.split())[:160]}")
    if result:
        print(f"Tìm được {len(result.evidence)} đoạn riêng biệt qua {len(result.traces)} truy vấn.")


def clarify(error: PlanningError) -> str:
    if "xách tay hay ký gửi" in str(error):
        return "Bạn muốn mang vật này trong hành lý xách tay hay ký gửi?"
    return f"{error} Bạn có thể mô tả rõ hơn vật và cách mang dự kiến không?"


def main() -> None:
    parser = argparse.ArgumentParser(description="Xem truy vấn và tài liệu tìm được theo từng vật.")
    parser.add_argument("path", nargs="?", type=Path, help="Dữ liệu đã chuẩn hóa hoặc tệp --cases.")
    parser.add_argument("--text", help="Nhập nguyên câu hỏi. Dùng với --answer để hỏi Agent.")
    parser.add_argument(
        "--input-reply",
        type=Path,
        help="Dùng kết quả inspect_input.py --raw với --text để bỏ qua bước chuẩn hóa bằng model.",
    )
    parser.add_argument(
        "--replay",
        type=Path,
        help="Dùng lại kết quả hai model đầu. Thêm --answer để phân tích các đoạn tìm được.",
    )
    parser.add_argument(
        "--broaden-empty",
        action="store_true",
        help="Tìm thêm khi cả hai truy vấn của một vấn đề đều rỗng.",
    )
    parser.add_argument(
        "--cases",
        action="store_true",
        help="Mỗi câu hỏi bắt đầu một phiên riêng.",
    )
    parser.add_argument(
        "--answer",
        action="store_true",
        help="Trả lời bằng tiếng Việt với nguồn. Chọn model qua LLM_PROVIDER.",
    )
    parser.add_argument(
        "--strict", action="store_true", help="Bắt buộc finish và kiểm tra đầu ra của Agent."
    )
    parser.add_argument("--backend", choices=("plan", "bm25", "gemini", "openrouter"))
    add_research_options(parser)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--legacy", action="store_true", help="Đối chiếu với luồng ba model cũ.")
    parser.add_argument(
        "--chat", action="store_true", help="Giữ cuộc trò chuyện và hành lý trong bộ nhớ."
    )
    parser.add_argument(
        "--trace",
        action="store_true",
        help="In ngữ cảnh công cụ ra stderr. Chỉ dùng với dữ liệu thử.",
    )
    parser.add_argument(
        "--diagnostic", action="store_true",
        help="In các bước, nguồn, kết quả từng nhánh và số liệu ra stderr.",
    )
    parser.add_argument("--flight", type=Path, help="Tệp Trip của hành trình đã biết.")
    parser.add_argument(
        "--max-requests", type=int,
        help="Giới hạn lượt sinh của một câu hỏi (single 8, parallel 12)."
    )
    parser.add_argument(
        "--web", action="store_true", help="Bật tìm web trên trang chính thức qua Brave Search."
    )
    args = parser.parse_args()
    if args.chat:
        args.answer = True
    single = args.answer and not (
        args.legacy or args.replay or args.input_reply or (args.path and not args.cases)
    )
    if (
        args.chat or args.web or args.trace or args.diagnostic or args.flight or args.strict
        or args.max_requests is not None
        or args.compact_results is not None or args.document_context is not None
        or args.search_tool is not None or args.retrieval is not None or args.pipeline is not None
        or any(getattr(args, key) is not None for key in SearchOptions.model_fields)
    ) and not single:
        parser.error("Các tùy chọn Agent cần --answer --text, --answer --cases hoặc --chat.")
    if single and args.broaden_empty:
        parser.error("Agent tự chọn truy vấn bổ sung. --broaden-empty chỉ áp dụng cho luồng cũ.")
    if args.chat and (args.path or args.cases):
        parser.error("--chat không dùng chung với tệp câu hỏi.")
    if args.answer and (
        args.backend == "plan" or not (args.text or args.replay or args.path or args.chat)
    ):
        parser.error("--answer cần câu hỏi hoặc tệp dữ liệu và backend bm25, openrouter hoặc gemini.")
    if not 1 <= args.top_k <= 50:
        parser.error("--top-k phải nằm trong khoảng 1 đến 50.")
    if args.text is not None and (args.path or args.cases or not args.text.strip()):
        parser.error("Dùng --text với một câu riêng, không kèm tệp hoặc --cases.")
    if args.input_reply and (not args.text or args.replay):
        parser.error("Dùng --input-reply với --text và không kèm --replay.")
    if args.replay and (args.cases or args.path):
        parser.error("Dùng --replay riêng hoặc kèm --text với câu gốc.")
    if args.cases and args.path is None:
        parser.error("Hãy chỉ định tệp các tình huống kiểm thử cho --cases.")
    planner = RetrievalPlanner(top_k=args.top_k)
    try:
        needs_model = args.answer or (not args.replay and (args.cases or args.text is not None))
        if needs_model and agent_provider() == "openrouter":
            if not single:
                parser.error(
                    "OpenRouter cần --answer với --text, --cases hoặc --chat. Luồng cũ dùng Gemini."
                )
            args.backend = args.backend or "bm25"
        if args.backend is None:
            args.backend = "gemini" if args.answer else "plan"
        adapter = backend(args.backend, agent_search(args) if single else SearchOptions())
        if single:
            if args.backend == "openrouter":
                adapter.retriever.reranker = OpenRouterReranker.from_env()
            questions = (
                (t.raw_text for t in turns(args.path, args.text)) if args.path or args.text else ()
            )
            run_agent(args, adapter, questions)
            return
        answerer = build_answer_generator() if args.answer else None
        if args.replay:
            saved = json.loads(args.replay.read_bytes())
            if not isinstance(saved, dict):
                raise ValueError("Cần phản hồi JSON đã lưu.")
            question = args.text if args.text else saved.get("text")
            output = saved if args.text else saved.get("output")
            if not isinstance(question, str) or not isinstance(output, dict):
                raise ValueError(
                    "Thiếu câu gốc hoặc phản hồi. Dùng --text cùng --replay để đọc JSON gốc."
                )
            first, second = split_replay(output)
            reader = build_normalizer(ONTOLOGY, model=SavedReply(first))
            plan = planner.plan_turn(
                AgentInput(conversation_id="replay", raw_text=question),
                reader,
                build_query_generator(model=SavedReply(second)),
            )
            if not args.answer:
                print("Truy vấn từ phản hồi đã lưu")
            report(plan, adapter, broaden_empty=args.broaden_empty, answerer=answerer)
        elif args.cases or args.text is not None:
            saved_input = None
            if args.input_reply:
                first = json.loads(args.input_reply.read_bytes())
                if not isinstance(first, dict):
                    raise ValueError("Cần phản hồi gốc của model chuẩn hóa.")
                saved_input = SavedReply(first)
            normalizer = build_normalizer(ONTOLOGY, model=saved_input)
            writer = build_query_generator()
            for request in turns(args.path, args.text):
                if not args.answer:
                    print(f"\n{request.conversation_id} · Truy vấn do LLM soạn")
                elif args.cases:
                    print(f"\n{request.conversation_id}")
                try:
                    plan = planner.plan_turn(request, normalizer, writer)
                except PlanningError as exc:
                    print(clarify(exc) if args.answer else f"Cần làm rõ trước khi tra cứu. {exc}")
                    continue
                report(plan, adapter, broaden_empty=args.broaden_empty, answerer=answerer)
        else:
            context = NormalizedInput.model_validate_json((args.path or EXAMPLE).read_bytes())
            if not args.answer:
                print("Đối chiếu · Truy vấn theo mẫu từ dữ liệu đã chuẩn hóa")
            report(planner.plan(context), adapter, answerer=answerer)
    except PlanningError as exc:
        print(clarify(exc) if args.answer else f"Cần làm rõ trước khi tra cứu. {exc}")
    except ModelError as exc:
        parser.exit(1, f"{exc}\n")
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
