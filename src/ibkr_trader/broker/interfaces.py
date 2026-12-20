"""Broker-facing interfaces."""

from __future__ import annotations

import importlib.util
from typing import Protocol

from ibkr_trader.core.models import PortfolioSnapshot


class BrokerClient(Protocol):
    """Read-only broker session. Order placement is NOT part of this interface:
    it lives behind `execution`, which only accepts risk-approved orders."""

    def connect(self) -> None: ...

    def disconnect(self) -> None: ...

    def is_connected(self) -> bool: ...

    def portfolio_snapshot(self) -> PortfolioSnapshot: ...


def official_ibapi_installed() -> bool:
    """True if the `ibapi` package (official TWS API) is importable. Does not import it."""
    return importlib.util.find_spec("ibapi") is not None
