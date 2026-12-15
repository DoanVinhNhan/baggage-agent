"""Adaptive PDF/HTML ingestion, OpenCode Free Vision OCR, and deterministic chunking."""

from flight_baggage_agent.knowledge.ingestion.chunker import (
    PIPELINE_VERSION,
    HeadingTableChunker,
)
from flight_baggage_agent.knowledge.ingestion.opencode_ocr import (
    DEFAULT_FREE_VISION_MODELS,
    OpenCodeVisionOCR,
    PrivacyGuard,
    resolve_live_free_vision_models,
)
from flight_baggage_agent.knowledge.ingestion.pdf_extractor import (
    AdaptivePageRouter,
    DocumentExtractor,
    ExtractedPage,
    PageRoutingDecision,
)
from flight_baggage_agent.knowledge.ingestion.pipeline import (
    IngestionPipeline,
    IngestionSummary,
)

__all__ = [
    "AdaptivePageRouter",
    "DEFAULT_FREE_VISION_MODELS",
    "DocumentExtractor",
    "ExtractedPage",
    "HeadingTableChunker",
    "IngestionPipeline",
    "IngestionSummary",
    "OpenCodeVisionOCR",
    "PIPELINE_VERSION",
    "PageRoutingDecision",
    "PrivacyGuard",
    "resolve_live_free_vision_models",
]
