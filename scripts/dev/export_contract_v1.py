"""Export the supported baggage capabilities as JSON Schema (2020-12)."""

import json
from pathlib import Path

from flight_baggage_agent.interfaces.contracts.v1 import CONTRACT_VERSION, RESPONSE, RequestPayload


def schemas():
    for name, schema in (
        ("request", RequestPayload.model_json_schema()),
        ("response", RESPONSE.json_schema(mode="serialization")),
    ):
        schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
        schema["$id"] = f"urn:team_2_baggage:contract:{CONTRACT_VERSION}:{name}"
        yield f"{name}.schema.json", schema


if __name__ == "__main__":
    out = Path(__file__).resolve().parents[2] / "contracts/v1"
    out.mkdir(parents=True, exist_ok=True)
    for filename, schema in schemas():
        (out / filename).write_text(json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True)
                                    + "\n", encoding="utf-8")
