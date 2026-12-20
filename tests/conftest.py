from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal

import pytest

from ibkr_trader.core.config import RiskLimitsSettings
from ibkr_trader.monitoring.logging_setup import RedactionFilter


@pytest.fixture(autouse=True)
def _isolate_environment(monkeypatch: pytest.MonkeyPatch, tmp_path_factory) -> Iterator[None]:
    """Tests never read the developer's real environment or .env file."""
    import os

    for key in list(os.environ):
        if key.startswith("IBKR_TRADER_"):
            monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path_factory.mktemp("cwd"))
    RedactionFilter.clear_secrets()
    yield
    RedactionFilter.clear_secrets()


@pytest.fixture
def test_limits() -> RiskLimitsSettings:
    """Arbitrary TEST-ONLY numbers. They are not recommendations."""
    return RiskLimitsSettings(
        max_order_notional=Decimal("1000"),
        max_position_notional=Decimal("2000"),
        max_gross_exposure=Decimal("5000"),
        max_daily_loss=Decimal("100"),
        max_orders_per_day=3,
        allow_short_selling=False,
    )
