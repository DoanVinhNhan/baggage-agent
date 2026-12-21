"""Versioned instructions shipped with the baggage agent."""

from importlib.resources import files

INPUT_SKILLS = (
    "classify-baggage-items",
    "normalize-baggage-units",
    "verify-baggage-input",
)


def input_instructions(*, with_queries: bool = False) -> str:
    root = files(__package__)
    skills = INPUT_SKILLS + ("plan-baggage-queries",) if with_queries else INPUT_SKILLS
    return "\n\n".join(
        root.joinpath(name, "SKILL.md").read_text(encoding="utf-8") for name in skills
    )
