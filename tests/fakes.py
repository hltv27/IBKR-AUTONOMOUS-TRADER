"""Scripted stand-in for the IBKR app (EClient + EWrapper).

Requests made on the main thread are queued and answered by callbacks fired on
the fake's own `run()` thread, mirroring the real threading model (ADR-004).
No network, no ibapi.
"""

from __future__ import annotations

import queue
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from ibkr_trader.broker.events import QuoteField
from ibkr_trader.broker.ibkr.translator import CallbackTranslator
from ibkr_trader.core.config import AppSettings
from ibkr_trader.core.events import Event
from ibkr_trader.core.models import Instrument

FAKE_TICKS: dict[int, QuoteField] = {1: "bid", 2: "ask", 4: "last", 9: "close"}
PAPER_ACCOUNT = "DU0000001"  # fabricated


@dataclass
class Script:
    accounts: str = PAPER_ACCOUNT
    connect_ok: bool = True
    send_handshake: bool = True
    positions: list[tuple[str, Decimal, float]] = field(default_factory=list)
    summary: dict[str, str] = field(default_factory=lambda: {"NetLiquidation": "100000.00"})
    prices: dict[str, dict[int, float]] = field(default_factory=dict)
    daily_closes: dict[str, list[tuple[str, float]]] = field(default_factory=dict)
    """symbol -> [(YYYYMMDD, close)]; symbols absent here get one intraday bar."""
    calls: list[str] = field(default_factory=list)


class FakeIbkrApp(CallbackTranslator):
    def __init__(self, script: Script, events: queue.Queue[Event],
                 ticks: Mapping[int, QuoteField], symbols: Mapping[int, str]) -> None:
        super().__init__(events, ticks, symbols)
        self.script = script
        self._todo: queue.Queue[Callable[[], None] | None] = queue.Queue()
        self._connected = False

    # lifecycle
    def connect(self, host: str, port: int, clientId: int) -> None:  # noqa: N803
        self.script.calls.append(f"connect {host}:{port}/{clientId}")
        if not self.script.connect_ok:
            self.error(-1, 0, 502, "Couldn't connect to TWS.")
            return
        self._connected = True
        self.connectAck()
        if self.script.send_handshake:
            self._todo.put(lambda: self.managedAccounts(self.script.accounts))
            self._todo.put(lambda: self.nextValidId(1))

    def isConnected(self) -> bool:  # noqa: N802
        return self._connected

    def run(self) -> None:
        while True:
            job = self._todo.get()
            if job is None:
                return
            job()

    def disconnect(self) -> None:
        self.script.calls.append("disconnect")
        if self._connected:
            self._connected = False
            self._todo.put(self.connectionClosed)
            self._todo.put(None)

    # requests
    def reqAccountSummary(self, reqId: int, groupName: str, tags: str) -> None:  # noqa: N802, N803
        self.script.calls.append(f"reqAccountSummary {tags}")

        def answer() -> None:
            for tag, value in self.script.summary.items():
                self.accountSummary(reqId, self.script.accounts.split(",")[0], tag, value, "USD")
            self.accountSummaryEnd(reqId)
        self._todo.put(answer)

    def cancelAccountSummary(self, reqId: int) -> None:  # noqa: N802, N803
        self.script.calls.append("cancelAccountSummary")

    def reqPositions(self) -> None:  # noqa: N802
        self.script.calls.append("reqPositions")

        def answer() -> None:
            for symbol, qty, cost in self.script.positions:
                contract = SimpleNamespace(symbol=symbol, secType="STK", currency="USD")
                self.position(self.script.accounts.split(",")[0], contract, qty, cost)
            self.positionEnd()
        self._todo.put(answer)

    def cancelPositions(self) -> None:  # noqa: N802
        self.script.calls.append("cancelPositions")

    def reqMarketDataType(self, marketDataType: int) -> None:  # noqa: N802, N803
        self.script.calls.append(f"reqMarketDataType {marketDataType}")

    def reqMktData(self, reqId: int, contract: Any, genericTickList: str, snapshot: bool,  # noqa: N802, N803
                   regulatorySnapshot: bool, mktDataOptions: list[Any]) -> None:  # noqa: N803
        self.script.calls.append(f"reqMktData {contract.symbol}")

        def answer() -> None:
            for tick, price in self.script.prices.get(contract.symbol, {}).items():
                self.tickPrice(reqId, tick, price, None)
        self._todo.put(answer)

    def cancelMktData(self, reqId: int) -> None:  # noqa: N802, N803
        self.script.calls.append("cancelMktData")

    def reqHistoricalData(self, reqId: int, contract: Any, endDateTime: str, durationStr: str,  # noqa: N802, N803
                          barSizeSetting: str, whatToShow: str, useRTH: int, formatDate: int,  # noqa: N803
                          keepUpToDate: bool, chartOptions: list[Any]) -> None:  # noqa: N803
        self.script.calls.append(
            f"reqHistoricalData {contract.symbol} {durationStr} {barSizeSetting}")

        def answer() -> None:
            series = self.script.daily_closes.get(contract.symbol)
            if series is None:
                series = [("1767225600", 1.5)]
            for label, close in series:
                bar = SimpleNamespace(date=label, open=close, high=close, low=close,
                                      close=close, volume=Decimal(100))
                self.historicalData(reqId, bar)
            self.historicalDataEnd(reqId, "", "")
        self._todo.put(answer)


def fake_contract(instrument: Instrument) -> SimpleNamespace:
    return SimpleNamespace(symbol=instrument.symbol, secType="STK", exchange="SMART",
                           currency="USD", primaryExchange=instrument.primary_exchange or "")


def paper_settings(**broker: object) -> AppSettings:
    values: dict[str, object] = {"port": 4002, "client_id": 11, "connect_timeout_seconds": 2}
    values.update(broker)
    return AppSettings(_env_file=None, mode="paper", broker=values)  # type: ignore[arg-type]


def make_client(script: Script, settings: AppSettings | None = None):  # type: ignore[no-untyped-def]
    from ibkr_trader.broker.ibkr.client import IbkrPaperClient

    def factory(events, ticks, symbols):  # type: ignore[no-untyped-def]
        return FakeIbkrApp(script, events, ticks, symbols)

    return IbkrPaperClient(settings or paper_settings(), app_factory=factory,
                           tick_fields=FAKE_TICKS, contract_factory=fake_contract)
