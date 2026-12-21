"""References the versioned ontology without loading its data into the domain."""

from pydantic import StrictBool

from .base import Confidence, DomainModel, Text


class ItemClassification(DomainModel):
    category_id: Text
    subtype_id: Text | None = None
    confidence: Confidence
    method: Text
    source: Text
    needs_confirmation: StrictBool = False
