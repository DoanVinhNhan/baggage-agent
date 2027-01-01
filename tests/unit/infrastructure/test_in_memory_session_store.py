from flight_baggage_agent.infrastructure.persistence import InMemorySessionStore


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


def test_same_key_returns_the_same_session_and_keys_are_not_joined():
    store = InMemorySessionStore()
    assert store.get("a", "1") is store.get("a", "1")
    # ("a", "b1") and ("ab", "1") must not collide.
    assert store.get("a", "b1") is not store.get("ab", "1")


def test_idle_session_expires_and_use_extends_it():
    clock = Clock()
    store = InMemorySessionStore(ttl_seconds=10, clock=clock)
    first = store.get("a", "1")
    clock.now = 8
    assert store.get("a", "1") is first
    clock.now = 16
    assert store.get("a", "1") is first
    clock.now = 27
    assert store.get("a", "1") is not first


def test_least_recently_used_session_is_dropped_when_full():
    store = InMemorySessionStore(max_entries=2)
    a, b = store.get("a", "1"), store.get("b", "1")
    store.get("a", "1")
    store.get("c", "1")
    assert store.get("a", "1") is a
    assert store.get("b", "1") is not b
