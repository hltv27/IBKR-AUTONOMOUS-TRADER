"""Broker state, mutated ONLY on the main thread by applying broker events."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from decimal import Decimal

from ibkr_trader.broker.events import (
    AccountSummaryEnd,
    AccountValue,
    BrokerMessage,
    ConnectionClosed,
    HistoricalBar,
    HistoricalDataEnd,
    ManagedAccounts,
    NextValidId,
    PositionsEnd,
    PositionUpdate,
    QuoteTick,
)
from ibkr_trader.core.events import Event
from ibkr_trader.core.models import Bar, PortfolioSnapshot, Position, Quote, utc_now


@dataclass
class BrokerState:
    ready_order_id: int | None = None
    accounts: tuple[str, ...] | None = None
    connection_closed: bool = False
    connectivity_lost: bool = False
    account_values: dict[str, tuple[str, str]] = field(default_factory=dict)
    """tag -> (value, currency). Single-account sessions only in this phase."""
    finished_requests: set[int] = field(default_factory=set)
    positions: dict[str, PositionUpdate] = field(default_factory=dict)
    positions_complete: bool = False
    quotes: dict[str, Quote] = field(default_factory=dict)
    quote_symbols: dict[int, str] = field(default_factory=dict)
    bars: dict[int, list[Bar]] = field(default_factory=dict)
    errors: list[BrokerMessage] = field(default_factory=list)

    def apply(self, event: Event) -> None:
        match event:
            case NextValidId():
                self.ready_order_id = event.order_id
            case ManagedAccounts():
                self.accounts = event.accounts
            case ConnectionClosed():
                self.connection_closed = True
            case BrokerMessage():
                if event.severity == "connectivity_lost":
                    self.connectivity_lost = True
                elif event.severity == "connectivity_restored":
                    self.connectivity_lost = False
                elif event.severity == "error":
                    self.errors.append(event)
            case AccountValue():
                self.account_values[event.tag] = (event.value, event.currency)
            case AccountSummaryEnd() | HistoricalDataEnd():
                self.finished_requests.add(event.req_id)
            case PositionUpdate():
                if event.quantity == 0:
                    self.positions.pop(event.symbol, None)
                else:
                    self.positions[event.symbol] = event
            case PositionsEnd():
                self.positions_complete = True
            case QuoteTick():
                symbol = self.quote_symbols.get(event.req_id)
                if symbol is not None:
                    current = self.quotes.get(symbol, Quote(symbol=symbol))
                    self.quotes[symbol] = _with_price(current, event.field_name, event.price)
            case HistoricalBar():
                self.bars.setdefault(event.req_id, []).append(event.bar)
            case _:
                pass

    def errors_for(self, req_id: int) -> list[BrokerMessage]:
        return [e for e in self.errors if e.req_id == req_id]

    def mark_price(self, symbol: str) -> Decimal | None:
        quote = self.quotes.get(symbol)
        if quote is None:
            return None
        return quote.last or quote.close

    def portfolio_snapshot(self) -> tuple[PortfolioSnapshot, tuple[str, ...]]:
        """Return the snapshot and the symbols valued at average cost (no quote yet)."""
        positions: dict[str, Position] = {}
        at_cost: list[str] = []
        for symbol, update in self.positions.items():
            price = self.mark_price(symbol)
            if price is None:
                price = update.avg_cost
                at_cost.append(symbol)
            cost = update.avg_cost if update.avg_cost > 0 else None
            positions[symbol] = Position(symbol, update.quantity, price, avg_cost=cost)
        return PortfolioSnapshot(positions=positions), tuple(sorted(at_cost))


def _with_price(quote: Quote, field_name: str, price: Decimal) -> Quote:
    now = utc_now()
    if field_name == "bid":
        return replace(quote, bid=price, updated_at=now)
    if field_name == "ask":
        return replace(quote, ask=price, updated_at=now)
    if field_name == "last":
        return replace(quote, last=price, updated_at=now)
    return replace(quote, close=price, updated_at=now)
