from __future__ import annotations

import threading
from decimal import Decimal

import pytest

from ibkr_trader.broker.ibkr.client import IbkrPaperClient
from ibkr_trader.core.config import AppSettings
from ibkr_trader.core.errors import (
    AccountMismatchError,
    BrokerConnectionError,
    LiveAccountDetectedError,
    SafetyViolationError,
)
from ibkr_trader.core.models import Instrument
from tests.fakes import Script, make_client, paper_settings


@pytest.mark.parametrize("mode", ["safe"])
def test_refuses_non_paper_mode(mode: str) -> None:
    with pytest.raises(SafetyViolationError):
        IbkrPaperClient(AppSettings(_env_file=None, mode=mode))  # type: ignore[arg-type]


def test_connect_handshake_and_disconnect() -> None:
    script = Script()
    client = make_client(script)
    client.connect()
    assert client.is_connected()
    assert any(t.name == "ibkr-api" for t in threading.enumerate())
    client.disconnect()
    assert not client.is_connected()
    assert not any(t.name == "ibkr-api" for t in threading.enumerate())
    assert script.calls[0] == "connect 127.0.0.1:4002/11"


def test_connection_failure_raises() -> None:
    with pytest.raises(BrokerConnectionError, match="502"):
        make_client(Script(connect_ok=False)).connect()


def test_handshake_timeout_disconnects() -> None:
    script = Script(send_handshake=False)
    client = make_client(script, paper_settings(connect_timeout_seconds=0.3))
    with pytest.raises(BrokerConnectionError, match="timed out"):
        client.connect()
    assert "disconnect" in script.calls


def test_live_account_is_refused_and_session_closed() -> None:
    script = Script(accounts="U0000001")
    client = make_client(script)
    with pytest.raises(LiveAccountDetectedError):
        client.connect()
    assert "disconnect" in script.calls
    assert not client.is_connected()


def test_mixed_accounts_are_refused() -> None:
    with pytest.raises(LiveAccountDetectedError):
        make_client(Script(accounts="DU0000001,U0000002")).connect()


def test_configured_account_must_be_managed() -> None:
    client = make_client(Script(), paper_settings(account_id="DU9999999"))
    with pytest.raises(AccountMismatchError):
        client.connect()


def test_multiple_paper_accounts_require_explicit_choice() -> None:
    with pytest.raises(AccountMismatchError, match="several"):
        make_client(Script(accounts="DU0000001,DU0000002")).connect()


def test_market_data_type_is_requested_when_configured() -> None:
    script = Script()
    client = make_client(script, paper_settings(market_data_type=3))
    client.connect()
    client.disconnect()
    assert "reqMarketDataType 3" in script.calls


def test_account_positions_quotes_and_bars() -> None:
    script = Script(positions=[("SPY", Decimal("10"), 400.0)],
                    prices={"SPY": {1: 499.0, 2: 501.0, 4: 500.0}})
    client = make_client(script)
    client.connect()
    try:
        summary = client.request_account_summary(["NetLiquidation"])
        client.request_positions()
        client.subscribe_quote(Instrument("SPY"))
        bars = client.request_historical_bars(Instrument("SPY"), duration="1 D",
                                              bar_size="5 mins")
        assert client.wait_until(
            lambda s: summary in s.finished_requests and s.positions_complete
            and bars in s.finished_requests and s.quotes.get("SPY") is not None
            and s.quotes["SPY"].last is not None, 2.0)
        assert client.state.account_values["NetLiquidation"] == ("100000.00", "USD")
        snap = client.portfolio_snapshot()
        assert snap.positions["SPY"].market_price == Decimal("500.0")
        assert client.state.bars[bars][0].symbol == "SPY"
    finally:
        client.disconnect()
    assert "cancelMktData" in script.calls


def test_requests_require_connection() -> None:
    with pytest.raises(BrokerConnectionError):
        make_client(Script()).request_positions()


def test_double_connect_rejected() -> None:
    client = make_client(Script())
    client.connect()
    try:
        with pytest.raises(BrokerConnectionError):
            client.connect()
    finally:
        client.disconnect()
