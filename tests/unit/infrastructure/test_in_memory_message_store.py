from flight_baggage_agent.application.ports.broker import Envelope
from flight_baggage_agent.application.ports.message_store import MessageState
from flight_baggage_agent.infrastructure.persistence import InMemoryMessageStore


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def reply() -> Envelope:
    return Envelope.new(sender="team_2_baggage", recipient="agent_A", type="response", payload={})


def test_new_message_can_start_once():
    store = InMemoryMessageStore()

    assert store.try_start("m1") is True
    assert store.try_start("m1") is False
    assert store.get("m1").state is MessageState.IN_PROGRESS


def test_failure_returns_to_pending_and_counts():
    store = InMemoryMessageStore()
    store.try_start("m1")

    assert store.record_failure("m1") == 1
    assert store.get("m1").state is MessageState.PENDING
    assert store.try_start("m1") is True
    assert store.record_failure("m1") == 2


def test_outputs_kept_until_done():
    store = InMemoryMessageStore()
    store.try_start("m1")
    out = reply()

    store.save_outputs("m1", [out])
    record = store.get("m1")
    assert record.state is MessageState.HANDLED
    assert record.outputs == (out,)
    assert store.try_start("m1") is False

    store.mark_done("m1")
    assert store.get("m1").state is MessageState.DONE
    assert store.get("m1").outputs == ()


def test_records_expire_after_ttl():
    clock = FakeClock()
    store = InMemoryMessageStore(ttl_seconds=60, clock=clock)
    store.try_start("m1")
    store.mark_done("m1")

    clock.now += 59
    assert store.get("m1") is not None
    clock.now += 2
    assert store.get("m1") is None


def test_size_bound_evicts_oldest():
    store = InMemoryMessageStore(max_entries=2)
    for mid in ("m1", "m2", "m3"):
        store.try_start(mid)

    assert store.get("m1") is None
    assert len(store) == 2
