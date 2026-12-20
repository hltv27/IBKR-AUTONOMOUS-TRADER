from __future__ import annotations

from ibkr_trader.core.events import EventBus, SystemEvent


def test_publish_delivers_and_isolates_failures() -> None:
    bus = EventBus()
    received: list[SystemEvent] = []

    def failing(_: SystemEvent) -> None:
        raise RuntimeError("handler bug")

    bus.subscribe(SystemEvent, failing)
    bus.subscribe(SystemEvent, received.append)
    failures = bus.publish(SystemEvent(name="x"))
    assert failures == 1
    assert [e.name for e in received] == ["x"]
