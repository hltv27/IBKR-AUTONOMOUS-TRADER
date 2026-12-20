from __future__ import annotations

import queue
import sys
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from ibkr_trader.broker.events import (
    BrokerMessage,
    HistoricalBar,
    ManagedAccounts,
    PositionUpdate,
    QuoteTick,
)
from ibkr_trader.broker.ibkr.translator import (
    UNSET_DECIMAL,
    CallbackTranslator,
    classify,
    parse_bar_time,
    to_decimal,
)
from ibkr_trader.core.events import Event
from ibkr_trader.monitoring.logging_setup import REDACTED, RedactionFilter
from tests.fakes import FAKE_TICKS


@pytest.fixture
def tx() -> tuple[CallbackTranslator, queue.Queue[Event]]:
    q: queue.Queue[Event] = queue.Queue()
    return CallbackTranslator(q, FAKE_TICKS, {7: "SPY"}), q


def test_managed_accounts_are_registered_as_secrets(tx) -> None:  # type: ignore[no-untyped-def]
    t, q = tx
    t.managedAccounts("DU0000001,DU0000002,")
    event = q.get_nowait()
    assert isinstance(event, ManagedAccounts)
    assert event.accounts == ("DU0000001", "DU0000002")
    assert "DU0000001" not in repr(event)
    assert RedactionFilter.redact("acct DU0000002") == f"acct {REDACTED}"


def test_error_message_is_redacted_and_classified(tx) -> None:  # type: ignore[no-untyped-def]
    t, q = tx
    t.managedAccounts("DU0000001")
    q.get_nowait()
    t.error(-1, 0, 1100, "Connectivity lost for DU0000001")
    msg = q.get_nowait()
    assert isinstance(msg, BrokerMessage)
    assert msg.severity == "connectivity_lost"
    assert "DU0000001" not in msg.message


@pytest.mark.parametrize(("code", "severity"), [
    (1100, "connectivity_lost"), (1101, "connectivity_restored"), (1102, "connectivity_restored"),
    (2104, "info"), (2158, "info"), (502, "error"), (200, "error"),
])
def test_classify(code: int, severity: str) -> None:
    assert classify(code) == severity


def test_position_converts_to_decimal_and_hides_account(tx) -> None:  # type: ignore[no-untyped-def]
    t, q = tx
    t.position("DU0000001", SimpleNamespace(symbol="SPY", secType="STK", currency="USD"),
               Decimal("10"), 400.25)
    ev = q.get_nowait()
    assert isinstance(ev, PositionUpdate)
    assert ev.quantity == Decimal("10") and ev.avg_cost == Decimal("400.25")
    assert "DU0000001" not in repr(ev)


def test_position_with_unset_quantity_is_dropped(tx) -> None:  # type: ignore[no-untyped-def]
    t, q = tx
    t.position("DU0000001", SimpleNamespace(symbol="SPY"), UNSET_DECIMAL, 0.0)
    assert q.empty()


@pytest.mark.parametrize("price", [-1.0, 0.0, sys.float_info.max, float("nan")])
def test_unavailable_prices_are_dropped(tx, price: float) -> None:  # type: ignore[no-untyped-def]
    t, q = tx
    t.tickPrice(1, 1, price, None)
    assert q.empty()


def test_unknown_tick_type_is_dropped(tx) -> None:  # type: ignore[no-untyped-def]
    t, q = tx
    t.tickPrice(1, 999, 10.0, None)
    assert q.empty()


def test_tick_price_maps_field(tx) -> None:  # type: ignore[no-untyped-def]
    t, q = tx
    t.tickPrice(3, 4, 101.5, None)
    ev = q.get_nowait()
    assert isinstance(ev, QuoteTick)
    assert (ev.field_name, ev.price) == ("last", Decimal("101.5"))


def test_historical_bar_uses_request_symbol_and_parses_epoch(tx) -> None:  # type: ignore[no-untyped-def]
    t, q = tx
    t.historicalData(7, SimpleNamespace(date="1767225600", open=1.0, high=2.0, low=0.5,
                                        close=1.5, volume=UNSET_DECIMAL))
    ev = q.get_nowait()
    assert isinstance(ev, HistoricalBar)
    assert ev.bar.symbol == "SPY"
    assert ev.bar.volume is None
    assert ev.bar.timestamp == datetime(2026, 1, 1, tzinfo=UTC)


def test_daily_bar_label_is_not_parsed() -> None:
    assert parse_bar_time("20261218") is None


def test_to_decimal_rejects_garbage() -> None:
    assert to_decimal("abc") is None
    assert to_decimal(None) is None
    assert to_decimal(0.1) == Decimal("0.1")
