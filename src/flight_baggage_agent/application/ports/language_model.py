"""Structured generation port for one turn of language understanding."""

from typing import Protocol


class ModelError(RuntimeError):
    """The model is unavailable or returned no usable answer."""


class InvalidExtraction(ModelError):
    """The model output does not satisfy the input contract."""


class LanguageModel(Protocol):
    def generate(self, *, instructions: str, message: str, schema: dict) -> str: ...
