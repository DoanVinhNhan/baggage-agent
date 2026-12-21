"""Wire the same prompt, catalog and provider for evaluation and retrieval."""

from pathlib import Path

from flight_baggage_agent.application.orchestrators.input_normalizer import (
    Catalog,
    InputNormalizer,
)
from flight_baggage_agent.application.ports.language_model import LanguageModel
from flight_baggage_agent.infrastructure.llm.gemini import GeminiLanguageModel


def build_normalizer(ontology_path: Path, *, model: LanguageModel | None = None) -> InputNormalizer:
    catalog = Catalog.model_validate_json(ontology_path.read_bytes())
    if model is None:
        model = GeminiLanguageModel.from_env()
    return InputNormalizer(model, catalog)
