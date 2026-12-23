"""One Gemini model, one bounded history per turn, native parallel function calls."""

import os

from flight_baggage_agent.application.ports.agent import Call, ToolChoice
from flight_baggage_agent.application.ports.language_model import ModelError

from .gemini import GeminiLanguageModel, answer_model_name


class GeminiAgentModel(GeminiLanguageModel):
    @classmethod
    def from_env(cls):
        return cls(
            api_key=os.getenv("GEMINI_API_KEY", ""),
            model=os.getenv("GEMINI_AGENT_MODEL") or answer_model_name(),
            model_env="GEMINI_AGENT_MODEL",
        )

    def start(self, instructions: str, functions: list[dict]):
        return GeminiChat(self, instructions, functions)


class GeminiChat:
    def __init__(self, model, instructions, functions):
        self.model = model
        self.history = []
        self.settings = {
            "systemInstruction": {"parts": [{"text": instructions}]},
            "tools": [{"functionDeclarations": functions}],
        }
        self.calls: list[Call] = []

    def step(
        self, question: str | None, results: list[dict], *, tool_choice: ToolChoice = "required"
    ) -> list[Call] | str:
        if question is not None:
            parts = [{"text": question}]
        else:
            parts = [
                {
                    "functionResponse": {
                        "name": c.name,
                        "response": result,
                        **({"id": c.id} if c.id else {}),
                    }
                }
                for c, result in zip(self.calls, results, strict=True)
            ]
        self.history.append({"role": "user", "parts": parts})
        mode = {"required": "ANY", "auto": "AUTO", "none": "NONE"}[tool_choice]
        candidate = self.model.request(
            {
                **self.settings,
                "contents": list(self.history),
                "toolConfig": {"functionCallingConfig": {"mode": mode}},
            }
        )
        # Echo complete model parts including the original thought signatures and IDs.
        try:
            reply = candidate["content"]
            self.history.append(reply)
            self.calls = []
            if tool_choice != "required":
                text = "".join(p.get("text", "") for p in reply["parts"] if not p.get("thought"))
                if text.strip() and (
                    tool_choice == "none" or not any("functionCall" in p for p in reply["parts"])
                ):
                    return text
            for part in reply["parts"]:
                if "functionCall" not in part:
                    continue
                raw = part["functionCall"]
                if not isinstance(raw["name"], str) or not isinstance(raw.get("args", {}), dict):
                    raise TypeError
                self.calls.append(Call(raw["name"], raw.get("args", {}), raw.get("id")))
            if not self.calls:
                raise ValueError
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ModelError("Gemini trả sai định dạng gọi công cụ.") from None
        return self.calls
