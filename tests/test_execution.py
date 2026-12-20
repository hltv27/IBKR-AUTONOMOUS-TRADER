from __future__ import annotations

from pathlib import Path

import pytest

from ibkr_trader.core.config import RiskLimitsSettings
from ibkr_trader.core.errors import OrderSubmissionDisabledError
from ibkr_trader.core.safety import (
    LIVE_TRADING_AVAILABLE_IN_THIS_BUILD,
    ORDER_SUBMISSION_AVAILABLE_IN_THIS_BUILD,
)
from ibkr_trader.execution.gateway import DisabledExecutionGateway
from ibkr_trader.risk.engine import RiskEngine
from ibkr_trader.risk.kill_switch import KillSwitch
from tests.test_risk_engine import buy, ctx


def test_build_flags_are_off() -> None:
    assert LIVE_TRADING_AVAILABLE_IN_THIS_BUILD is False
    assert ORDER_SUBMISSION_AVAILABLE_IN_THIS_BUILD is False


def test_disabled_gateway_refuses_approved_orders(
    tmp_path: Path, test_limits: RiskLimitsSettings
) -> None:
    engine = RiskEngine(test_limits, KillSwitch(tmp_path))
    order = engine.issue(engine.evaluate(buy("1"), ctx()))
    with pytest.raises(OrderSubmissionDisabledError):
        DisabledExecutionGateway().submit(order)


def test_disabled_gateway_refuses_raw_intents() -> None:
    with pytest.raises(TypeError):
        DisabledExecutionGateway().submit(buy("1"))  # type: ignore[arg-type]
