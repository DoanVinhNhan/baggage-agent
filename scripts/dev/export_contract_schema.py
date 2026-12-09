"""Regenerate JSON Schemas in contracts/v0/ from the pydantic models.

Run from the repo root after changing src/flight_baggage_agent/interfaces/contracts/v0.py:
    python scripts/dev/export_contract_schema.py
"""

from __future__ import annotations

import json
from pathlib import Path

from flight_baggage_agent.interfaces.contracts.v0 import (
    CONTRACT_VERSION,
    RequestPayload,
    ResponsePayload,
)

OUT_DIR = Path("contracts/v0")


def build_schemas() -> dict[str, dict]:
    schemas = {}
    for name, model in (("request", RequestPayload), ("response", ResponsePayload)):
        schema = model.model_json_schema(mode="validation")
        schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
        schema["$id"] = f"urn:team_2_baggage:contract:{CONTRACT_VERSION}:{name}"
        schemas[f"{name}.schema.json"] = schema
    return schemas


def render(schema: dict) -> str:
    return json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for filename, schema in build_schemas().items():
        (OUT_DIR / filename).write_text(render(schema), encoding="utf-8")
        print(f"wrote {OUT_DIR / filename}")


if __name__ == "__main__":
    main()
