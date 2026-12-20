"""Broker-neutral events.

The IBKR adapter produces these on the API thread and puts them on a queue; the
main thread consumes them. Fields that carry an account id are excluded from
`repr` so that printing an event cannot leak it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal

from ibkr_trader.core.events import Event
from ibkr_trader.core.models import Bar

Severity = Literal["info", "warning", "error", "connectivity_lost", "connectivity_restored"]
QuoteField = Literal["bid", "ask", "last", "close"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ConnectionAcknowledged(Event):
    pass


@dataclass(frozen=True, slots=True, kw_only=True)
class NextValidId(Event):
    order_id: int


@dataclass(frozen=True, slots=True, kw_only=True)
class ManagedAccounts(Event):
    accounts: tuple[str, ...] = field(repr=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class ConnectionClosed(Event):
    pass


@dataclass(frozen=True, slots=True, kw_only=True)
class BrokerMessage(Event):
    req_id: int
    code: int
    message: str
    severity: Severity


@dataclass(frozen=True, slots=True, kw_only=True)
class AccountValue(Event):
    req_id: int
    account: str = field(repr=False)
    tag: str
    value: str
    currency: str


@dataclass(frozen=True, slots=True, kw_only=True)
class AccountSummaryEnd(Event):
    req_id: int


@dataclass(frozen=True, slots=True, kw_only=True)
class PositionUpdate(Event):
    account: str = field(repr=False)
    symbol: str
    sec_type: str
    currency: str
    quantity: Decimal
    avg_cost: Decimal


@dataclass(frozen=True, slots=True, kw_only=True)
class PositionsEnd(Event):
    pass


@dataclass(frozen=True, slots=True, kw_only=True)
class QuoteTick(Event):
    req_id: int
    field_name: QuoteField
    price: Decimal


@dataclass(frozen=True, slots=True, kw_only=True)
class HistoricalBar(Event):
    req_id: int
    bar: Bar


@dataclass(frozen=True, slots=True, kw_only=True)
class HistoricalDataEnd(Event):
    req_id: int
