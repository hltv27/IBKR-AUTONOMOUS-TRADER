"""Advisory context interface."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from ibkr_trader.core.models import utc_now


@dataclass(frozen=True, slots=True)
class MarketContext:
    source: str
    summary: str
    confidence: float
    """0.0 - 1.0, as reported by the source. Never used by the Risk Engine."""
    produced_at: datetime = field(default_factory=utc_now)

    def __post_init__(self) -> None:
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be within [0, 1]")


class ContextProvider(Protocol):
    def current_context(self) -> MarketContext: ...
