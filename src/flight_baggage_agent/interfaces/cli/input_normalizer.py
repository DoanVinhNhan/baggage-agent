"""Wire independent readers and query writers for evaluation and retrieval."""

from pathlib import Path

from flight_baggage_agent.application.orchestrators.input_normalizer import (
    Catalog,
    InputNormalizer,
)
from flight_baggage_agent.application.orchestrators.query_generator import QueryGenerator
from flight_baggage_agent.application.ports.language_model import LanguageModel
from flight_baggage_agent.infrastructure.llm.gemini import GeminiLanguageModel


def build_normalizer(ontology_path: Path, *, model: LanguageModel | None = None) -> InputNormalizer:
    catalog = Catalog.model_validate_json(ontology_path.read_bytes())
    if model is None:
        model = GeminiLanguageModel.from_env()
    return InputNormalizer(model, catalog)


def build_query_generator(*, model: LanguageModel | None = None) -> QueryGenerator:
    return QueryGenerator(model if model is not None else GeminiLanguageModel.for_queries())
