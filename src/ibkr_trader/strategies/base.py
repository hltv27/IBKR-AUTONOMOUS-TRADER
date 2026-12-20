"""Strategy interface."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Protocol

from ibkr_trader.core.models import Bar, Horizon, OrderIntent, PortfolioSnapshot


class Strategy(Protocol):
    strategy_id: str
    horizon: Horizon

    def propose(
        self, portfolio: PortfolioSnapshot, bars: Mapping[str, Sequence[Bar]]
    ) -> Sequence[OrderIntent]:
        """Return zero or more trade proposals from the portfolio and completed
        bars per symbol (oldest first). Proposals carry no authority."""
        ...
