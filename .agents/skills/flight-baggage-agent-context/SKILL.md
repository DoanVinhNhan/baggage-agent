---
name: flight-baggage-agent-context
description: Work on the flight baggage agent repository using its domain, data, integration, testing, and documentation conventions. Use when implementing or reviewing code, data, contracts, tests, or project documents in this repo.
---

# Flight Baggage Agent Context

Read `AGENTS.md` first, then load only the project documents relevant to the current task.

- For product scope and behavior, read `human-doc/agent-specification.md`.
- For components and boundaries, read `human-doc/system-architecture.md`.
- For Registry, Identity, Broker, secrets, heartbeat, JWT, send, receive and ACK, read `human-doc/integration-guide.md`.
- For capability names and message conventions, read `human-doc/technical-conventions.md`.
- For ownership and deliverables, read the corresponding folder under `human-doc/`.

Preserve these invariants:

- Do not invent aviation rules or thresholds without a source.
- Keep carry-on and checked-baggage decisions separate.
- Keep secrets and tokens out of Git, logs, examples and screenshots.
- Use one Agent ID across Registry, Identity and Broker.
- Treat Broker messages as retryable and potentially duplicated; ACK only after successful processing.
- Keep file and folder names in English while writing project documentation in Vietnamese.
