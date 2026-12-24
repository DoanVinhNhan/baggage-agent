"""Provider contract and opt-in behavior without paid calls."""

from unittest.mock import Mock

import httpx
import pytest

from flight_baggage_agent.knowledge.retrieval.openrouter_reranker import (
    OpenRouterReranker,
    URL,
)


def test_opt_in(monkeypatch):
    monkeypatch.delenv("RERANK_ENABLED", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    assert OpenRouterReranker.from_env() is None
    monkeypatch.setenv("RERANK_ENABLED", "true")
    monkeypatch.setenv("RERANK_MODEL", "example/rank")
    monkeypatch.setenv("RERANK_CANDIDATES", "12")
    ranker = OpenRouterReranker.from_env()
    assert ranker.model == "example/rank" and ranker.candidates == 12
    for value in ("0", "51", "abc"):
        monkeypatch.setenv("RERANK_CANDIDATES", value)
        with pytest.raises(ValueError):
            OpenRouterReranker.from_env()
    monkeypatch.setenv("RERANK_CANDIDATES", "20")
    monkeypatch.delenv("OPENROUTER_API_KEY")
    with pytest.raises(ValueError):
        OpenRouterReranker.from_env()


def test_correct_ids_and_cost():
    http = Mock(return_value=httpx.Response(200, json={
        "results": [
            {"index": 1, "relevance_score": 0.9}, {"index": 0, "relevance_score": 0.1}
        ],
        "usage": {"cost": 0.00012},
    }))
    result = OpenRouterReranker(api_key="key", http_post=http).rank("Q?", ["A", "B"])
    http.assert_called_once_with(
        URL, {"Authorization": "Bearer key"},
        {"model": "cohere/rerank-5-fast", "query": "Q?", "documents": ["A", "B"], "top_n": 2},
        12.0,
    )
    assert result.scores == {0: 0.1, 1: 0.9}
    assert result.cost_usd == 0.00012 and result.error is None


@pytest.mark.parametrize("rows", [
    [], None, [{"index": 0, "relevance_score": 1}],
    [{"index": i, "relevance_score": 0.1} for i in [0, 0]],
    [{"index": i, "relevance_score": 0.1} for i in [0, -1]],
    [{"index": i, "relevance_score": 0.1} for i in [0, 2]],
    [{"index": i, "relevance_score": 0.1} for i in [0, True]],
    [{"index": i, "relevance_score": "bad"} for i in [0, 1]],
])
def test_malformed_results_do_not_reorder(rows):
    http = Mock(return_value=httpx.Response(200, json={"results": rows, "usage": {"cost": 1}}))
    result = OpenRouterReranker(api_key="key", http_post=http).rank("Q", ["A", "B"])
    assert result.error == "invalid_response" and not result.scores and result.cost_usd == 1


def test_timeout_and_http_errors_do_not_expose_private_payload():
    http = Mock(side_effect=[httpx.ConnectTimeout("private"), httpx.Response(503, text="private")])
    ranker = OpenRouterReranker(api_key="key", http_post=http)
    assert ranker.rank("Q", ["A", "B"]).error == "network"
    assert ranker.rank("Q", ["A", "B"]).error == "http_503"
