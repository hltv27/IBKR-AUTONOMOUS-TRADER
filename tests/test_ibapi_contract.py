"""Checks the adapter against the REAL official ibapi. Skipped if not installed.

Locally: install the official TWS API (see README). In CI: the `ibapi-contract`
job installs the pinned stable release.
"""

from __future__ import annotations

import inspect
import queue
import socket

import pytest

ibapi = pytest.importorskip("ibapi")

from ibapi.client import EClient  # noqa: E402
from ibapi.wrapper import EWrapper  # noqa: E402

from ibkr_trader.broker.ibkr.client import (  # noqa: E402
    MIN_IBAPI_VERSION,
    ORDER_METHOD_PATTERN,
    IbkrPaperClient,
    ibapi_contract,
    ibapi_tick_fields,
    ibapi_version,
    make_ibapi_app,
)
from ibkr_trader.broker.ibkr.translator import CallbackTranslator  # noqa: E402
from ibkr_trader.core.errors import BrokerConnectionError, SafetyViolationError  # noqa: E402
from ibkr_trader.core.models import Instrument  # noqa: E402
from tests.fakes import paper_settings  # noqa: E402

TRANSLATED = [name for name, member in vars(CallbackTranslator).items()
              if callable(member) and not name.startswith("_")]


def test_installed_version_meets_minimum() -> None:
    version = ibapi_version()
    assert version is not None and version >= MIN_IBAPI_VERSION


@pytest.mark.parametrize("name", TRANSLATED)
def test_translator_signatures_match_ewrapper(name: str) -> None:
    assert hasattr(EWrapper, name), f"EWrapper has no {name}"
    ours = list(inspect.signature(getattr(CallbackTranslator, name)).parameters)
    theirs = list(inspect.signature(getattr(EWrapper, name)).parameters)
    assert ours == theirs, f"{name}: {ours} != {theirs}"


def make_app():  # type: ignore[no-untyped-def]
    return make_ibapi_app(queue.Queue(), ibapi_tick_fields(), {})


def test_translator_overrides_ewrapper_in_mro() -> None:
    app = make_app()
    for name in TRANSLATED:
        assert getattr(type(app), name) is getattr(CallbackTranslator, name), name


ORDER_METHODS = sorted(n for n in dir(EClient)
                       if ORDER_METHOD_PATTERN.search(n) and callable(getattr(EClient, n)))


def test_order_method_list_is_not_empty() -> None:
    for expected in ("placeOrder", "cancelOrder", "reqGlobalCancel", "exerciseOptions"):
        assert expected in ORDER_METHODS


@pytest.mark.parametrize("name", ORDER_METHODS)
def test_every_order_method_is_blocked(name: str) -> None:
    with pytest.raises(SafetyViolationError):
        getattr(make_app(), name)()


def test_other_order_like_methods_are_reviewed() -> None:
    """Any new EClient method mentioning 'Order' must be consciously classified."""
    read_only = {"reqOpenOrders", "reqAllOpenOrders", "reqCompletedOrders",
                 "reqOpenOrdersProtoBuf", "reqAllOpenOrdersProtoBuf",
                 "reqCompletedOrdersProtoBuf"}
    # Local validators used only inside placeOrderProtoBuf (blocked); they send nothing.
    read_only |= {"validateOrderParameters", "validateAttachedOrdersParameters"}
    unreviewed = [n for n in dir(EClient) if "rder" in n and not n.startswith("_")
                  and not ORDER_METHOD_PATTERN.search(n) and n not in read_only]
    assert unreviewed == [], f"classify these EClient methods: {unreviewed}"


def test_tick_fields_cover_live_and_delayed() -> None:
    fields = ibapi_tick_fields()
    assert sorted(set(fields.values())) == ["ask", "bid", "close", "last"]
    assert len(fields) == 8


def test_contract_factory() -> None:
    c = ibapi_contract(Instrument("SPY"))
    assert (c.symbol, c.secType, c.exchange, c.currency) == ("SPY", "STK", "SMART", "USD")
    assert c.primaryExchange == ""
    lse = ibapi_contract(Instrument("CSPX", primary_exchange="LSEETF"))
    assert (lse.exchange, lse.primaryExchange, lse.currency) == ("SMART", "LSEETF", "USD")


def test_real_client_fails_cleanly_on_closed_port() -> None:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    client = IbkrPaperClient(paper_settings(port=port, connect_timeout_seconds=1))
    with pytest.raises(BrokerConnectionError, match="502"):
        client.connect()
