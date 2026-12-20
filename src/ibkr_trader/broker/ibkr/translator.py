"""EWrapper callback translator.

Runs on the IBKR API thread. Its only job is to turn callbacks into immutable
broker events and put them on a thread-safe queue (ADR-004). It holds no
business logic and never calls back into the client.

This module deliberately does NOT import `ibapi`, so it can be unit-tested
without the official API installed. Method names and parameter names mirror
`ibapi.wrapper.EWrapper` as of TWS API 10.50.2 (stable 1050.02); a contract
test (tests/test_ibapi_contract.py) checks them against the installed `ibapi`.
"""

from __future__ import annotations

import logging
import queue
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from ibkr_trader.broker.events import (
    AccountSummaryEnd,
    AccountValue,
    BrokerMessage,
    ConnectionAcknowledged,
    ConnectionClosed,
    HistoricalBar,
    HistoricalDataEnd,
    ManagedAccounts,
    NextValidId,
    PositionsEnd,
    PositionUpdate,
    QuoteField,
    QuoteTick,
    Severity,
)
from ibkr_trader.core.events import Event
from ibkr_trader.core.models import Bar, utc_now
from ibkr_trader.monitoring.logging_setup import RedactionFilter

logger = logging.getLogger(__name__)

# Sentinels used by ibapi (ibapi/const.py, 10.50.2) for "no value".
UNSET_DOUBLE = sys.float_info.max
UNSET_DECIMAL = Decimal(2**127 - 1)

# Server message codes. These are documented by IBKR (TWS API message codes);
# they are not defined in the client source, so they are kept to a minimum.
CONNECTIVITY_LOST_CODES = frozenset({1100})
CONNECTIVITY_RESTORED_CODES = frozenset({1101, 1102})
INFO_CODE_RANGE = range(2100, 2200)  # "warning"-class notices, e.g. data-farm status


def classify(code: int) -> Severity:
    if code in CONNECTIVITY_LOST_CODES:
        return "connectivity_lost"
    if code in CONNECTIVITY_RESTORED_CODES:
        return "connectivity_restored"
    if code in INFO_CODE_RANGE:
        return "info"
    return "error"


def to_decimal(value: Any) -> Decimal | None:
    """Convert an ibapi number to Decimal; None for unset, NaN or invalid values."""
    if value is None:
        return None
    if isinstance(value, float):
        if value != value or value >= UNSET_DOUBLE:  # NaN or unset
            return None
        return Decimal(repr(value))
    try:
        result = Decimal(value)
    except (InvalidOperation, TypeError, ValueError):
        return None
    if result.is_nan() or result == UNSET_DECIMAL:
        return None
    return result


def parse_bar_time(label: str) -> datetime | None:
    """Epoch-seconds labels (formatDate=2, intraday) become UTC datetimes."""
    if label.isdigit() and len(label) > 8:
        return datetime.fromtimestamp(int(label), tz=UTC)
    return None


class CallbackTranslator:
    """Mixin placed before `EWrapper` in the adapter's MRO."""

    def __init__(
        self,
        events: queue.Queue[Event],
        tick_fields: Mapping[int, QuoteField],
        request_symbols: Mapping[int, str],
    ) -> None:
        self._events = events
        self._tick_fields = tick_fields
        self._request_symbols = request_symbols

    def _emit(self, event: Event) -> None:
        self._events.put(event)

    # --- connection -------------------------------------------------------
    def connectAck(self) -> None:  # noqa: N802 (ibapi naming)
        self._emit(ConnectionAcknowledged())

    def nextValidId(self, orderId: int) -> None:  # noqa: N802, N803
        self._emit(NextValidId(order_id=orderId))

    def managedAccounts(self, accountsList: str) -> None:  # noqa: N802, N803
        accounts = tuple(a.strip() for a in accountsList.split(",") if a.strip())
        # Register before anything else can log them.
        for account in accounts:
            if len(account) >= 4:
                RedactionFilter.register_secret(account)
        self._emit(ManagedAccounts(accounts=accounts))

    def connectionClosed(self) -> None:  # noqa: N802
        self._emit(ConnectionClosed())

    def error(
        self,
        reqId: int,  # noqa: N803
        errorTime: int,  # noqa: N803
        errorCode: int,  # noqa: N803
        errorString: str,  # noqa: N803
        advancedOrderRejectJson: str = "",  # noqa: N803
    ) -> None:
        self._emit(BrokerMessage(req_id=reqId, code=errorCode,
                                 message=RedactionFilter.redact(errorString),
                                 severity=classify(errorCode)))

    # --- account ----------------------------------------------------------
    def accountSummary(  # noqa: N802
        self, reqId: int, account: str, tag: str, value: str, currency: str  # noqa: N803
    ) -> None:
        self._emit(AccountValue(req_id=reqId, account=account, tag=tag, value=value,
                                currency=currency))

    def accountSummaryEnd(self, reqId: int) -> None:  # noqa: N802, N803
        self._emit(AccountSummaryEnd(req_id=reqId))

    def position(self, account: str, contract: Any, position: Any, avgCost: float) -> None:  # noqa: N803
        quantity = to_decimal(position)
        if quantity is None:
            logger.warning("position update without quantity ignored",
                           extra={"symbol": getattr(contract, "symbol", "")})
            return
        self._emit(PositionUpdate(
            account=account,
            symbol=str(getattr(contract, "symbol", "")),
            sec_type=str(getattr(contract, "secType", "")),
            currency=str(getattr(contract, "currency", "")),
            quantity=quantity,
            avg_cost=to_decimal(avgCost) or Decimal(0),
        ))

    def positionEnd(self) -> None:  # noqa: N802
        self._emit(PositionsEnd())

    # --- market data ------------------------------------------------------
    def tickPrice(self, reqId: int, tickType: int, price: float, attrib: Any) -> None:  # noqa: N802, N803
        field_name = self._tick_fields.get(int(tickType))
        value = to_decimal(price)
        # IBKR sends -1 / 0 when a price is not available.
        if field_name is None or value is None or value <= 0:
            return
        self._emit(QuoteTick(req_id=reqId, field_name=field_name, price=value))

    def tickSize(self, reqId: int, tickType: int, size: Any) -> None:  # noqa: N802, N803
        """Sizes are not used yet; overridden so ibapi's default debug logging is skipped."""

    def marketDataType(self, reqId: int, marketDataType: int) -> None:  # noqa: N802, N803
        logger.info("market data type", extra={"req_id": reqId, "type": marketDataType})

    def historicalData(self, reqId: int, bar: Any) -> None:  # noqa: N802, N803
        label = str(getattr(bar, "date", ""))
        o = to_decimal(getattr(bar, "open", None))
        h = to_decimal(getattr(bar, "high", None))
        low = to_decimal(getattr(bar, "low", None))
        c = to_decimal(getattr(bar, "close", None))
        if o is None or h is None or low is None or c is None:
            logger.warning("incomplete historical bar ignored", extra={"req_id": reqId})
            return
        self._emit(HistoricalBar(req_id=reqId, bar=Bar(
            symbol=self._request_symbols.get(reqId, ""),
            label=label, open=o, high=h, low=low, close=c,
            volume=to_decimal(getattr(bar, "volume", None)),
            timestamp=parse_bar_time(label),
        )))

    def historicalDataEnd(self, reqId: int, start: str, end: str) -> None:  # noqa: N802, N803
        self._emit(HistoricalDataEnd(req_id=reqId))

    def currentTime(self, time: int) -> None:  # noqa: N802
        logger.debug("server time", extra={"server_time": time, "local": utc_now().isoformat()})
