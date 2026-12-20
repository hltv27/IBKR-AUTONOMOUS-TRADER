"""Strategy interface (provisional; the market-data input type is defined in Phase 2)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from ibkr_trader.core.models import Horizon, OrderIntent, PortfolioSnapshot


class Strategy(Protocol):
    strategy_id: str
    horizon: Horizon

    def propose(self, portfolio: PortfolioSnapshot) -> Sequence[OrderIntent]:
        """Return zero or more trade proposals. Proposals carry no authority."""
        ...
