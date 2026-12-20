"""Read-only IBKR paper-account client (ADR-004: API thread + queue).

Threading:
* `ibapi`'s EReader thread reads the socket; a dedicated "ibkr-api" thread runs
  `EClient.run()`, which invokes the callbacks in `CallbackTranslator`.
* Callbacks only enqueue immutable events. All state lives in `BrokerState`
  and is mutated by the main thread inside `poll()` / `wait_until()`.
* Requests are sent from the main thread.

Safety (in addition to the configuration rules in `core.config`):
* Refuses to exist unless the mode is PAPER.
* Every order-capable `EClient` method is replaced by one that raises.
* After the handshake, every managed account must be a paper account (`DU`
  prefix); otherwise the session is closed and `LiveAccountDetectedError`
  is raised. A configured account id must be among the managed accounts.
* `ibapi` loggers are capped at WARNING: at DEBUG they dump raw wire messages,
  which contain account ids.
"""

from __future__ import annotations

import itertools
import logging
import queue
import re
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol

from ibkr_trader.broker.events import QuoteField
from ibkr_trader.broker.ibkr.translator import CallbackTranslator
from ibkr_trader.broker.state import BrokerState
from ibkr_trader.core.config import AppSettings
from ibkr_trader.core.errors import (
    AccountMismatchError,
    BrokerConnectionError,
    LiveAccountDetectedError,
    SafetyViolationError,
)
from ibkr_trader.core.events import Event
from ibkr_trader.core.models import Instrument, PortfolioSnapshot
from ibkr_trader.core.modes import TradingMode

logger = logging.getLogger(__name__)

#: Matches every EClient method that can create, change or cancel orders,
#: including the protobuf variants added in 10.4x.
ORDER_METHOD_PATTERN = re.compile(
    r"placeOrder|cancelOrder|GlobalCancel|exerciseOptions|AutoOpenOrders"
)
PAPER_ACCOUNT_PREFIX = "DU"
MIN_IBAPI_VERSION = (10, 50, 2)  # TWS API stable 1050.02 (verified 2026-12-20)
_JOIN_TIMEOUT_SECONDS = 5.0


class IbkrApp(Protocol):
    """The subset of `EClient` used by this client."""

    def connect(self, host: str, port: int, clientId: int) -> None: ...  # noqa: N803
    def disconnect(self) -> None: ...
    def isConnected(self) -> bool: ...  # noqa: N802
    def run(self) -> None: ...
    def reqAccountSummary(self, reqId: int, groupName: str, tags: str) -> None: ...  # noqa: N802, N803
    def cancelAccountSummary(self, reqId: int) -> None: ...  # noqa: N802, N803
    def reqPositions(self) -> None: ...  # noqa: N802
    def cancelPositions(self) -> None: ...  # noqa: N802
    def reqMarketDataType(self, marketDataType: int) -> None: ...  # noqa: N802, N803
    def reqMktData(  # noqa: N802
        self, reqId: int, contract: Any, genericTickList: str,  # noqa: N803
        snapshot: bool, regulatorySnapshot: bool, mktDataOptions: list[Any],  # noqa: N803
    ) -> None: ...
    def cancelMktData(self, reqId: int) -> None: ...  # noqa: N802, N803
    def reqHistoricalData(  # noqa: N802
        self, reqId: int, contract: Any, endDateTime: str, durationStr: str,  # noqa: N803
        barSizeSetting: str, whatToShow: str, useRTH: int, formatDate: int,  # noqa: N803
        keepUpToDate: bool, chartOptions: list[Any],  # noqa: N803
    ) -> None: ...


AppFactory = Callable[
    [queue.Queue[Event], Mapping[int, QuoteField], Mapping[int, str]], IbkrApp
]
ContractFactory = Callable[[Instrument], Any]


def _blocked(name: str) -> Callable[..., None]:
    def method(self: object, *args: object, **kwargs: object) -> None:
        logger.critical("blocked order-capable API call", extra={"method": name})
        raise SafetyViolationError(f"{name} is blocked: this client is read-only")

    method.__name__ = name
    return method


def ibapi_version() -> tuple[int, ...] | None:
    try:
        import ibapi
    except ImportError:
        return None
    return tuple(int(part) for part in str(ibapi.__version__).split(".")[:3])


def make_ibapi_app(
    events: queue.Queue[Event],
    tick_fields: Mapping[int, QuoteField],
    request_symbols: Mapping[int, str],
) -> IbkrApp:
    """Build the real adapter: translator callbacks + EWrapper + EClient."""
    from ibapi.client import EClient
    from ibapi.wrapper import EWrapper

    class ReadOnlyIbkrApp(CallbackTranslator, EWrapper, EClient):  # type: ignore[misc]
        def __init__(self) -> None:
            CallbackTranslator.__init__(self, events, tick_fields, request_symbols)
            EWrapper.__init__(self)
            EClient.__init__(self, wrapper=self)

    for name in dir(EClient):
        if ORDER_METHOD_PATTERN.search(name) and callable(getattr(EClient, name)):
            setattr(ReadOnlyIbkrApp, name, _blocked(name))
    app: IbkrApp = ReadOnlyIbkrApp()
    return app


def ibapi_tick_fields() -> dict[int, QuoteField]:
    from ibapi.ticktype import TickTypeEnum

    names: dict[str, QuoteField] = {
        "BID": "bid", "ASK": "ask", "LAST": "last", "CLOSE": "close",
        "DELAYED_BID": "bid", "DELAYED_ASK": "ask", "DELAYED_LAST": "last",
        "DELAYED_CLOSE": "close",
    }
    return {int(getattr(TickTypeEnum, n)): f for n, f in names.items()}


def ibapi_contract(instrument: Instrument) -> Any:
    from ibapi.contract import Contract

    contract = Contract()
    contract.symbol = instrument.symbol
    contract.secType = instrument.sec_type
    contract.exchange = instrument.exchange
    contract.currency = instrument.currency
    if instrument.primary_exchange is not None:
        contract.primaryExchange = instrument.primary_exchange
    return contract


class IbkrPaperClient:
    """Read-only session against an IBKR paper account through IB Gateway."""

    def __init__(
        self,
        settings: AppSettings,
        *,
        app_factory: AppFactory | None = None,
        tick_fields: Mapping[int, QuoteField] | None = None,
        contract_factory: ContractFactory | None = None,
    ) -> None:
        if settings.mode is not TradingMode.PAPER:
            raise SafetyViolationError("IbkrPaperClient requires mode=paper")
        if not settings.broker.read_only:
            raise SafetyViolationError("IbkrPaperClient requires broker.read_only=true")
        if settings.broker.port is None or settings.broker.client_id is None:
            raise SafetyViolationError("broker.port and broker.client_id are required")
        self._settings = settings
        self._port: int = settings.broker.port
        self._client_id: int = settings.broker.client_id
        self._app_factory = app_factory or make_ibapi_app
        self._tick_fields = tick_fields
        self._contract_factory = contract_factory or ibapi_contract
        self._events: queue.Queue[Event] = queue.Queue()
        self._request_symbols: dict[int, str] = {}
        self._ids = itertools.count(1)
        self._app: IbkrApp | None = None
        self._thread: threading.Thread | None = None
        self.state = BrokerState()

    # --- lifecycle ----------------------------------------------------------
    def connect(self) -> None:
        if self._app is not None:
            raise BrokerConnectionError("already connected")
        logging.getLogger("ibapi").setLevel(logging.WARNING)
        broker = self._settings.broker
        tick_fields = self._tick_fields if self._tick_fields is not None else ibapi_tick_fields()
        app = self._app_factory(self._events, tick_fields, self._request_symbols)
        self._app = app
        app.connect(broker.host, self._port, self._client_id)
        if not app.isConnected():
            self.poll()
            codes = sorted({e.code for e in self.state.errors})
            self._app = None
            raise BrokerConnectionError(
                f"could not connect to {broker.host}:{self._port} (codes: {codes or 'none'})"
            )
        self._thread = threading.Thread(target=app.run, name="ibkr-api", daemon=True)
        self._thread.start()
        try:
            ready = self.wait_until(
                lambda s: s.ready_order_id is not None and s.accounts is not None,
                broker.connect_timeout_seconds,
            )
            if not ready:
                raise BrokerConnectionError("API handshake timed out")
            self._verify_accounts()
            if broker.market_data_type is not None:
                app.reqMarketDataType(broker.market_data_type)
        except BaseException:
            self.disconnect()
            raise
        logger.info("connected to IB Gateway (paper, read-only)",
                    extra={"accounts": len(self.state.accounts or ())})

    def _verify_accounts(self) -> None:
        accounts = self.state.accounts or ()
        if not accounts:
            raise BrokerConnectionError("session reported no managed accounts")
        non_paper = [a for a in accounts if not a.startswith(PAPER_ACCOUNT_PREFIX)]
        if non_paper:
            raise LiveAccountDetectedError(
                f"session exposes {len(non_paper)} non-paper account(s); disconnected"
            )
        configured = self._settings.broker.account_id
        if configured is not None and configured.get_secret_value() not in accounts:
            raise AccountMismatchError("configured account id is not managed by this session")
        if configured is None and len(accounts) > 1:
            raise AccountMismatchError(
                "session manages several accounts; set broker.account_id to choose one"
            )

    def disconnect(self) -> None:
        app = self._app
        if app is None:
            return
        try:
            if app.isConnected():
                for req_id in list(self.state.quote_symbols):
                    app.cancelMktData(req_id)
            app.disconnect()
        except Exception:
            logger.exception("error while disconnecting")
        if self._thread is not None:
            self._thread.join(timeout=_JOIN_TIMEOUT_SECONDS)
            if self._thread.is_alive():
                logger.warning("ibkr-api thread did not stop in time")
        self._app = None
        self._thread = None
        self.poll()

    def is_connected(self) -> bool:
        return (
            self._app is not None
            and self._app.isConnected()
            and not self.state.connectivity_lost
            and not self.state.connection_closed
        )

    # --- event pump (main thread) ------------------------------------------
    def poll(self, timeout: float = 0.0) -> list[Event]:
        """Apply queued events to `state` and return them."""
        events: list[Event] = []
        try:
            first = (self._events.get(timeout=timeout) if timeout > 0
                     else self._events.get_nowait())
        except queue.Empty:
            return events
        events.append(first)
        while True:
            try:
                events.append(self._events.get_nowait())
            except queue.Empty:
                break
        for event in events:
            self.state.apply(event)
        return events

    def wait_until(self, predicate: Callable[[BrokerState], bool], timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while True:
            if predicate(self.state):
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0 or self.state.connection_closed:
                self.poll()
                return predicate(self.state)
            self.poll(min(remaining, 0.25))

    # --- read-only requests (main thread) ------------------------------------
    def _require_app(self) -> IbkrApp:
        if self._app is None:
            raise BrokerConnectionError("not connected")
        return self._app

    def request_account_summary(self, tags: Sequence[str]) -> int:
        app = self._require_app()
        req_id = next(self._ids)
        app.reqAccountSummary(req_id, "All", ",".join(tags))
        return req_id

    def cancel_account_summary(self, req_id: int) -> None:
        self._require_app().cancelAccountSummary(req_id)

    def request_positions(self) -> None:
        app = self._require_app()
        self.state.positions.clear()
        self.state.positions_complete = False
        app.reqPositions()

    def cancel_positions(self) -> None:
        self._require_app().cancelPositions()

    def subscribe_quote(self, instrument: Instrument) -> int:
        app = self._require_app()
        req_id = next(self._ids)
        self.state.quote_symbols[req_id] = instrument.symbol
        app.reqMktData(req_id, self._contract_factory(instrument), "", False, False, [])
        return req_id

    def cancel_quote(self, req_id: int) -> None:
        self._require_app().cancelMktData(req_id)
        self.state.quote_symbols.pop(req_id, None)

    def request_historical_bars(
        self,
        instrument: Instrument,
        *,
        duration: str,
        bar_size: str,
        what_to_show: str = "TRADES",
        use_rth: bool = True,
    ) -> int:
        """Request bars ending now. `duration`/`bar_size` use IBKR syntax,
        e.g. "30 D" and "1 day". Respect IBKR historical-data pacing limits."""
        app = self._require_app()
        req_id = next(self._ids)
        self._request_symbols[req_id] = instrument.symbol
        app.reqHistoricalData(req_id, self._contract_factory(instrument), "", duration,
                              bar_size, what_to_show, 1 if use_rth else 0, 2, False, [])
        return req_id

    def portfolio_snapshot(self) -> PortfolioSnapshot:
        return self.state.portfolio_snapshot()[0]
