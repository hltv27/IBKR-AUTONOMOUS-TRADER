from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from ibkr_trader.core.config import RiskLimitsSettings
from ibkr_trader.core.models import (
    Horizon,
    Instrument,
    OrderIntent,
    OrderType,
    PortfolioSnapshot,
    Position,
    Side,
)
from ibkr_trader.risk.engine import ApprovedOrder, RiskContext, RiskEngine
from ibkr_trader.risk.kill_switch import KillSwitch


def buy(qty: str, price: str = "10", side: Side = Side.BUY) -> OrderIntent:
    return OrderIntent(
        instrument=Instrument("SPY"), side=side, quantity=Decimal(qty),
        order_type=OrderType.MARKET, reference_price=Decimal(price),
        strategy_id="test", horizon=Horizon.SWING,
    )


def ctx(positions: dict[str, Position] | None = None, pnl: str = "0",
        orders: int = 0) -> RiskContext:
    return RiskContext(PortfolioSnapshot(positions or {}), Decimal(pnl), orders)


@pytest.fixture
def engine(tmp_path: Path, test_limits: RiskLimitsSettings) -> RiskEngine:
    return RiskEngine(test_limits, KillSwitch(tmp_path))


def test_rejects_everything_without_limits(tmp_path: Path) -> None:
    decision = RiskEngine(None, KillSwitch(tmp_path)).evaluate(buy("1"), ctx())
    assert not decision.approved
    assert decision.reasons == ("risk limits are not configured",)


def test_kill_switch_blocks_even_risk_reducing_orders(
    tmp_path: Path, test_limits: RiskLimitsSettings
) -> None:
    ks = KillSwitch(tmp_path)
    ks.trip("test")
    engine = RiskEngine(test_limits, ks)
    held = {"SPY": Position("SPY", Decimal("10"), Decimal("10"))}
    assert not engine.evaluate(buy("5", side=Side.SELL), ctx(held)).approved


def test_approves_within_limits(engine: RiskEngine) -> None:
    decision = engine.evaluate(buy("10"), ctx())
    assert decision.approved, decision.reasons
    order = engine.issue(decision)
    assert isinstance(order, ApprovedOrder)
    assert order.decision_id == decision.decision_id


def test_rejects_order_notional(engine: RiskEngine) -> None:
    d = engine.evaluate(buy("101"), ctx())
    assert "order notional exceeds max_order_notional" in d.reasons


def test_rejects_position_notional(engine: RiskEngine) -> None:
    held = {"SPY": Position("SPY", Decimal("150"), Decimal("10"))}
    d = engine.evaluate(buy("60"), ctx(held))
    assert "resulting position exceeds max_position_notional" in d.reasons


def test_rejects_gross_exposure(engine: RiskEngine) -> None:
    held = {"QQQ": Position("QQQ", Decimal("490"), Decimal("10"))}
    d = engine.evaluate(buy("20"), ctx(held))
    assert "resulting gross exposure exceeds max_gross_exposure" in d.reasons


def test_rejects_after_daily_loss(engine: RiskEngine) -> None:
    assert "daily loss limit reached" in engine.evaluate(buy("1"), ctx(pnl="-100")).reasons


def test_rejects_after_order_count(engine: RiskEngine) -> None:
    assert "max_orders_per_day reached" in engine.evaluate(buy("1"), ctx(orders=3)).reasons


def test_rejects_short_selling_when_disallowed(engine: RiskEngine) -> None:
    assert "short selling is not allowed" in engine.evaluate(buy("1", side=Side.SELL),
                                                             ctx()).reasons


def test_risk_reducing_order_allowed_after_daily_loss(engine: RiskEngine) -> None:
    held = {"SPY": Position("SPY", Decimal("10"), Decimal("10"))}
    d = engine.evaluate(buy("10", side=Side.SELL), ctx(held, pnl="-500", orders=99))
    assert d.approved, d.reasons


def test_flipping_position_is_not_risk_reducing(engine: RiskEngine) -> None:
    held = {"SPY": Position("SPY", Decimal("10"), Decimal("10"))}
    d = engine.evaluate(buy("20", side=Side.SELL), ctx(held, pnl="-500"))
    assert not d.approved


def test_rejected_decision_cannot_be_issued(engine: RiskEngine) -> None:
    with pytest.raises(PermissionError):
        engine.issue(engine.evaluate(buy("1000"), ctx()))


def test_approved_order_cannot_be_forged(engine: RiskEngine) -> None:
    with pytest.raises(PermissionError):
        ApprovedOrder(intent=buy("1"), decision_id="forged", _issuer=object())


def test_evaluation_error_fails_closed(engine: RiskEngine) -> None:
    bad_ctx = RiskContext(portfolio=None, pnl_today=Decimal(0), orders_today=0)  # type: ignore[arg-type]
    d = engine.evaluate(buy("1"), bad_ctx)
    assert not d.approved
    assert d.reasons == ("risk evaluation error",)
