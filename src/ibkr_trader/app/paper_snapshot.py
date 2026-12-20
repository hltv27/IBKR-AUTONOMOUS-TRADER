"""`ibkr-trader paper-snapshot`: the Phase 2 manual validation command.

Connects read-only to an IBKR paper account, prints the account summary,
positions and optional quotes, then disconnects. Never prints account ids.
If the session exposes a non-paper account, the kill switch is tripped.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence

from ibkr_trader.app.evidence import EVIDENCE_CATEGORY, PAPER_CONNECTION_OK
from ibkr_trader.broker.ibkr.client import IbkrPaperClient
from ibkr_trader.core.config import AppSettings
from ibkr_trader.core.errors import BrokerConnectionError, SafetyViolationError
from ibkr_trader.core.models import Instrument
from ibkr_trader.core.modes import TradingMode
from ibkr_trader.database.audit import AuditStore, audit_path
from ibkr_trader.risk.kill_switch import KillSwitch

logger = logging.getLogger(__name__)

EXIT_OK = 0
EXIT_BROKER_ERROR = 1
EXIT_CONFIG_ERROR = 2
EXIT_SAFETY = 3

SUMMARY_TAGS: tuple[str, ...] = (
    "NetLiquidation", "TotalCashValue", "BuyingPower", "AvailableFunds", "GrossPositionValue",
)

ClientFactory = Callable[[AppSettings], IbkrPaperClient]


def run_paper_snapshot(
    settings: AppSettings,
    symbols: Sequence[str],
    wait_seconds: float,
    client_factory: ClientFactory = IbkrPaperClient,
) -> int:
    if settings.mode is not TradingMode.PAPER:
        print("paper-snapshot requires IBKR_TRADER_MODE=paper")
        return EXIT_CONFIG_ERROR
    try:
        instruments = [Instrument(s.upper()) for s in symbols]
    except ValueError as exc:
        print(f"invalid symbol: {exc}")
        return EXIT_CONFIG_ERROR

    audit = AuditStore(audit_path(settings.data_dir))
    audit.initialize()
    client = client_factory(settings)
    try:
        client.connect()
    except SafetyViolationError as exc:
        KillSwitch(settings.data_dir).trip(f"paper-snapshot safety violation: {type(exc).__name__}")
        audit.record("safety", "paper session refused", {"error": type(exc).__name__})
        print(f"SAFETY STOP: {exc}. Kill switch tripped.")
        return EXIT_SAFETY
    except BrokerConnectionError as exc:
        print(f"BROKER ERROR: {exc}")
        return EXIT_BROKER_ERROR

    audit.record("broker", "paper session opened", {"symbols": [i.symbol for i in instruments]})
    try:
        summary_id = client.request_account_summary(SUMMARY_TAGS)
        client.request_positions()
        quote_ids = [client.subscribe_quote(i) for i in instruments]
        client.wait_until(lambda s: summary_id in s.finished_requests and s.positions_complete,
                          wait_seconds)
        if quote_ids:
            client.wait_until(
                lambda s: all(i.symbol in s.quotes for i in instruments), wait_seconds
            )
        client.cancel_account_summary(summary_id)
        client.cancel_positions()
        _print_report(client, instruments)
        if summary_id in client.state.finished_requests and client.state.positions_complete:
            audit.record(EVIDENCE_CATEGORY, PAPER_CONNECTION_OK,
                         {"quotes": sorted(client.state.quotes)})
    finally:
        client.disconnect()
        audit.record("broker", "paper session closed", {})
    return EXIT_OK


def _print_report(client: IbkrPaperClient, instruments: Sequence[Instrument]) -> None:
    state = client.state
    print(f"Paper session: {len(state.accounts or ())} account(s), ids masked")
    print("\nAccount summary")
    if not state.account_values:
        print("  (no data received)")
    for tag in SUMMARY_TAGS:
        if tag in state.account_values:
            value, currency = state.account_values[tag]
            print(f"  {tag:<20} {value:>18} {currency}")

    snapshot, at_cost = state.portfolio_snapshot()
    print(f"\nPositions ({'complete' if state.positions_complete else 'INCOMPLETE'})")
    if not snapshot.positions:
        print("  (none)")
    for symbol, pos in sorted(snapshot.positions.items()):
        note = " (valued at avg cost)" if symbol in at_cost else ""
        print(f"  {symbol:<8} qty {pos.quantity:>12} price {pos.market_price:>12}{note}")
    print(f"  gross exposure {snapshot.gross_exposure}")

    if instruments:
        print("\nQuotes")
        for inst in instruments:
            q = state.quotes.get(inst.symbol)
            if q is None:
                print(f"  {inst.symbol:<8} (no data: check market-data subscriptions "
                      "or IBKR_TRADER_BROKER__MARKET_DATA_TYPE)")
            else:
                print(f"  {inst.symbol:<8} bid {q.bid} ask {q.ask} last {q.last} close {q.close}")

    for err in state.errors:
        print(f"  broker message {err.code} (req {err.req_id}): {err.message}")
