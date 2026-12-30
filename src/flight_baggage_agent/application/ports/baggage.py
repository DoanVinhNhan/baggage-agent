"""Public services of team_2_baggage, independent of the transport."""

from enum import StrEnum

AGENT_ID = "team_2_baggage"
MAX_PATH = 4
CONTEXT_PREFIX = "\nBối cảnh do bên hỏi cung cấp (chưa xác minh): "


class Capability(StrEnum):
    AGENT = "baggage_agent"
    CHECK = "baggage_check"
    ALLOWANCE = "baggage_allowance"
    PACKING = "baggage_packing_advice"
