"""Runtime skill catalogue. Only server-selected local resources can be read."""

from dataclasses import dataclass
from functools import cache
from importlib.resources import files

PASSENGER = "advise-passenger"
PREPARATION = "advise-baggage-preparation"
PURCHASES = "assess-travel-purchases"
LOAD_SKILL = "load_skill"


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    content: str


@cache
def _read(name: str) -> Skill:
    # Packaged skills use two single-line front matter fields.
    resource = files("flight_baggage_agent.application.skills").joinpath(name, "SKILL.md")
    header, body = resource.read_text(encoding="utf-8").removeprefix("---\n").split("\n---\n", 1)
    meta = dict(line.split(": ", 1) for line in header.splitlines())
    if set(meta) != {"name", "description"} or meta["name"] != name or not body.strip():
        raise ValueError(f"Skill không hợp lệ: {name}")
    return Skill(name, meta["description"], body.strip())


def catalogue(services) -> dict[str, Skill]:
    names = [PASSENGER]
    if {"weather", "travel"}.intersection(services):
        names.append(PREPARATION)
    if "food" in services:
        names.append(PURCHASES)
    return {name: _read(name) for name in names}
