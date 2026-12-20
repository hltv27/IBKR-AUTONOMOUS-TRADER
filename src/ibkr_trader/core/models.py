"""Shared domain models.

These types are the contract between modules. Strategies and the intelligence
layer may only *propose* trades by producing `OrderIntent` objects; nothing in
this module can reach a broker.

Money and quantities use `Decimal` to avoid binary floating-point errors.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Literal

_SYMBOL_RE = re.compile(r"^[A-Z][A-Z0-9.\-]{0,11}$")
_EXCHANGE_RE = re.compile(r"^[A-Z][A-Z0-9.]{0,19}$")


def utc_now() -> datetime:
    """Timezone-aware current UTC time. All timestamps in the system are UTC."""
    return datetime.now(UTC)


class Side(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class OrderType(StrEnum):
    MARKET = "MKT"
    LIMIT = "LMT"


class Horizon(StrEnum):
    INTRADAY = "intraday"
    SWING = "swing"
    LONG_TERM = "long_term"


@dataclass(frozen=True, slots=True)
class Instrument:
    """A USD-traded stock or ETF. IBKR models both as security type ``STK``.

    `primary_exchange` (an IBKR exchange code) disambiguates a symbol that is
    listed on several exchanges, e.g. a UCITS ETF on the London Stock Exchange.
    None means the US listing that SMART routing resolves by default.
    """

    symbol: str
    sec_type: Literal["STK"] = "STK"
    exchange: str = "SMART"
    currency: Literal["USD"] = "USD"
    primary_exchange: str | None = None

    def __post_init__(self) -> None:
        if not _SYMBOL_RE.match(self.symbol):
            raise ValueError(f"invalid symbol: {self.symbol!r}")
        if self.primary_exchange is not None and not _EXCHANGE_RE.match(self.primary_exchange):
            raise ValueError(f"invalid exchange code: {self.primary_exchange!r}")


@dataclass(frozen=True, slots=True)
class OrderIntent:
    """A *proposal* to trade. It has no authority on its own.

    Only the Risk Engine can turn an intent into an `ApprovedOrder`, and only
    the execution layer can act on an approved order.
    """

    instrument: Instrument
    side: Side
    quantity: Decimal
    order_type: OrderType
    reference_price: Decimal
    """Price used by the Risk Engine to compute notional exposure (e.g. last trade)."""
    strategy_id: str
    horizon: Horizon
    limit_price: Decimal | None = None
    intent_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    created_at: datetime = field(default_factory=utc_now)

    def __post_init__(self) -> None:
        if self.quantity <= 0:
            raise ValueError("quantity must be positive")
        if self.reference_price <= 0:
            raise ValueError("reference_price must be positive")
        if not self.strategy_id:
            raise ValueError("strategy_id is required")
        if self.order_type is OrderType.LIMIT:
            if self.limit_price is None or self.limit_price <= 0:
                raise ValueError("limit orders require a positive limit_price")
        elif self.limit_price is not None:
            raise ValueError("market orders must not carry a limit_price")
        if self.created_at.tzinfo is None:
            raise ValueError("created_at must be timezone-aware")

    @property
    def signed_quantity(self) -> Decimal:
        return self.quantity if self.side is Side.BUY else -self.quantity

    @property
    def risk_price(self) -> Decimal:
        """Conservative price for exposure checks: the higher of reference and limit."""
        if self.limit_price is None:
            return self.reference_price
        return max(self.reference_price, self.limit_price)


@dataclass(frozen=True, slots=True)
class Quote:
    """Latest top-of-book values for one instrument. Missing values are None."""

    symbol: str
    bid: Decimal | None = None
    ask: Decimal | None = None
    last: Decimal | None = None
    close: Decimal | None = None
    updated_at: datetime = field(default_factory=utc_now)


@dataclass(frozen=True, slots=True)
class Bar:
    """One OHLCV bar.

    `label` is the broker's raw bar time. `timestamp` is set when the broker
    sent epoch seconds (intraday bars); daily bars carry a date label only.
    """

    symbol: str
    label: str
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal | None
    timestamp: datetime | None = None


@dataclass(frozen=True, slots=True)
class Position:
    symbol: str
    quantity: Decimal
    """Signed: positive is long, negative is short."""
    market_price: Decimal
    avg_cost: Decimal | None = None
    """Average cost per share as reported by the broker; None when unknown."""

    @property
    def notional(self) -> Decimal:
        return abs(self.quantity * self.market_price)


@dataclass(frozen=True, slots=True)
class PortfolioSnapshot:
    positions: Mapping[str, Position]
    as_of: datetime = field(default_factory=utc_now)

    @property
    def gross_exposure(self) -> Decimal:
        return sum((p.notional for p in self.positions.values()), Decimal(0))

    def position(self, symbol: str) -> Position | None:
        return self.positions.get(symbol)

    @classmethod
    def empty(cls) -> PortfolioSnapshot:
        return cls(positions={})
