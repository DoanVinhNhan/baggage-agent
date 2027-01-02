"""Payload formats confirmed by other teams, by agent_id.

Add an entry only after the team has confirmed its request and response payload,
together with a test that uses their own example. An agent without an entry is
never asked. While this table is empty the assistant answers without partners.
"""

from flight_baggage_agent.infrastructure.broker.partners import PartnerFormat

PARTNER_FORMATS: dict[str, PartnerFormat] = {}
