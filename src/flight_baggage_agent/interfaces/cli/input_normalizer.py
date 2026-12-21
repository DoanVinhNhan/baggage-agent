"""Wire the same prompt, catalog and provider for evaluation and retrieval."""

from pathlib import Path

from flight_baggage_agent.application.orchestrators.input_normalizer import (
    Catalog,
    InputNormalizer,
)
from flight_baggage_agent.infrastructure.llm.gemini import GeminiLanguageModel


def build_normalizer(ontology_path: Path) -> InputNormalizer:
    catalog = Catalog.model_validate_json(ontology_path.read_bytes())
    return InputNormalizer(GeminiLanguageModel.from_env(), catalog)
