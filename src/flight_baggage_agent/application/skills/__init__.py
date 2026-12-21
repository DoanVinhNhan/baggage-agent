"""Versioned instructions shipped with the baggage agent."""

from importlib.resources import files

INPUT_SKILLS = (
    "classify-baggage-items",
    "normalize-baggage-units",
    "verify-baggage-input",
)


def input_instructions() -> str:
    root = files(__package__)
    return "\n\n".join(
        root.joinpath(name, "SKILL.md").read_text(encoding="utf-8") for name in INPUT_SKILLS
    )
