"""Minimal in-process, synchronous event bus.

Deliberately simple: one process, one thread of control for business logic.
The broker adapter (Phase 2) will translate IBKR callbacks, which arrive on the
API reader thread, into events delivered on the main thread. See docs/decisions.md.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from ibkr_trader.core.models import utc_now

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True, kw_only=True)
class Event:
    """Base class for all events. Subclass with frozen dataclasses."""

    occurred_at: datetime = field(default_factory=utc_now)


@dataclass(frozen=True, slots=True, kw_only=True)
class SystemEvent(Event):
    name: str
    detail: str = ""


Handler = Callable[[Any], None]


class EventBus:
    """Publish/subscribe by exact event type.

    A failing handler is logged and isolated; it never prevents other handlers
    from running and never propagates into the publisher.
    """

    def __init__(self) -> None:
        self._handlers: defaultdict[type[Event], list[Handler]] = defaultdict(list)

    def subscribe(self, event_type: type[Event], handler: Handler) -> None:
        self._handlers[event_type].append(handler)

    def publish(self, event: Event) -> int:
        """Deliver `event`; return the number of handlers that failed."""
        failures = 0
        for handler in list(self._handlers.get(type(event), ())):
            try:
                handler(event)
            except Exception:
                failures += 1
                logger.exception(
                    "event handler failed",
                    extra={"event_type": type(event).__name__},
                )
        return failures
