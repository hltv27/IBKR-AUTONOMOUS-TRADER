from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import pytest

from ibkr_trader.core.models import (
    Horizon,
    Instrument,
    OrderIntent,
    OrderType,
    PortfolioSnapshot,
    Position,
    Side,
)


def intent(**overrides: object) -> OrderIntent:
    base: dict[str, object] = {
        "instrument": Instrument("SPY"), "side": Side.BUY, "quantity": Decimal("1"),
        "order_type": OrderType.MARKET, "reference_price": Decimal("10"),
        "strategy_id": "test", "horizon": Horizon.SWING,
    }
    base.update(overrides)
    return OrderIntent(**base)  # type: ignore[arg-type]


@pytest.mark.parametrize("symbol", ["SPY", "BRK.B", "QQQ"])
def test_valid_symbols(symbol: str) -> None:
    assert Instrument(symbol).sec_type == "STK"


@pytest.mark.parametrize("symbol", ["", "spy", "SP Y", "1ABC", "A" * 13])
def test_invalid_symbols(symbol: str) -> None:
    with pytest.raises(ValueError):
        Instrument(symbol)


def test_intent_rejects_non_positive_quantity() -> None:
    with pytest.raises(ValueError):
        intent(quantity=Decimal(0))


def test_limit_order_requires_limit_price() -> None:
    with pytest.raises(ValueError):
        intent(order_type=OrderType.LIMIT)


def test_market_order_rejects_limit_price() -> None:
    with pytest.raises(ValueError):
        intent(limit_price=Decimal("10"))


def test_naive_timestamp_rejected() -> None:
    with pytest.raises(ValueError):
        intent(created_at=datetime(2026, 1, 1))  # noqa: DTZ001


def test_risk_price_is_conservative() -> None:
    i = intent(order_type=OrderType.LIMIT, limit_price=Decimal("12"))
    assert i.risk_price == Decimal("12")
    assert intent(side=Side.SELL).signed_quantity == Decimal("-1")


def test_gross_exposure_sums_absolute_notional() -> None:
    snap = PortfolioSnapshot(positions={
        "A": Position("A", Decimal("10"), Decimal("5")),
        "B": Position("B", Decimal("-4"), Decimal("10")),
    })
    assert snap.gross_exposure == Decimal("90")
