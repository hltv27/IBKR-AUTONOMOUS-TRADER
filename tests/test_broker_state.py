from __future__ import annotations

from decimal import Decimal

from ibkr_trader.broker.events import (
    BrokerMessage,
    PositionsEnd,
    PositionUpdate,
    QuoteTick,
)
from ibkr_trader.broker.state import BrokerState


def pos(symbol: str, qty: str, cost: str = "10") -> PositionUpdate:
    return PositionUpdate(account="DU0000001", symbol=symbol, sec_type="STK", currency="USD",
                          quantity=Decimal(qty), avg_cost=Decimal(cost))


def test_positions_and_snapshot_prefer_quotes() -> None:
    s = BrokerState()
    s.quote_symbols[5] = "SPY"
    for ev in (pos("SPY", "10"), pos("QQQ", "-2", "20"), PositionsEnd(),
               QuoteTick(req_id=5, field_name="last", price=Decimal("12"))):
        s.apply(ev)
    snap, at_cost = s.portfolio_snapshot()
    assert s.positions_complete
    assert snap.positions["SPY"].market_price == Decimal("12")
    assert at_cost == ("QQQ",)
    assert snap.gross_exposure == Decimal("160")


def test_zero_quantity_removes_position() -> None:
    s = BrokerState()
    s.apply(pos("SPY", "10"))
    s.apply(pos("SPY", "0"))
    assert "SPY" not in s.positions


def test_connectivity_flags() -> None:
    s = BrokerState()
    s.apply(BrokerMessage(req_id=-1, code=1100, message="", severity="connectivity_lost"))
    assert s.connectivity_lost
    s.apply(BrokerMessage(req_id=-1, code=1102, message="", severity="connectivity_restored"))
    assert not s.connectivity_lost
    s.apply(BrokerMessage(req_id=-1, code=2104, message="", severity="info"))
    assert s.errors == []


def test_quote_for_unknown_request_is_ignored() -> None:
    s = BrokerState()
    s.apply(QuoteTick(req_id=99, field_name="bid", price=Decimal(1)))
    assert s.quotes == {}
