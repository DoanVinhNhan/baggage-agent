"""Metadata schema and quality validation for source documents and chunks."""

from flight_baggage_agent.knowledge.metadata.schema import (
    ApplicabilityScope,
    AuthorityTier,
    BaggageScope,
    ChunkLocator,
    ComputeBackend,
    DocCategory,
    DocumentChunk,
    EffectiveStatus,
    ExtractionMethod,
    RouteType,
    SourceCatalog,
    SourceDocumentMetadata,
    UsageRights,
    VerificationStatus,
)
from flight_baggage_agent.knowledge.metadata.validator import (
    MetadataValidator,
    ValidationIssue,
    ValidationReport,
    ValidationSeverity,
)

__all__ = [
    "ApplicabilityScope",
    "AuthorityTier",
    "BaggageScope",
    "ChunkLocator",
    "ComputeBackend",
    "DocCategory",
    "DocumentChunk",
    "EffectiveStatus",
    "ExtractionMethod",
    "MetadataValidator",
    "RouteType",
    "SourceCatalog",
    "SourceDocumentMetadata",
    "UsageRights",
    "ValidationIssue",
    "ValidationReport",
    "ValidationSeverity",
    "VerificationStatus",
]
