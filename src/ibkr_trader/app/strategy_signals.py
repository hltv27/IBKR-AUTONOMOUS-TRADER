"""`ibkr-trader strategy-signals`: dry run of the configured strategy on paper data.

Read-only paper session: requests completed daily bars and positions, computes
the moving-average signals, shows what the strategy WOULD propose and what the
Risk Engine would say. Nothing is submitted (this build cannot submit).
"""

from __future__ import annotations

import math
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal

from ibkr_trader.app.paper_snapshot import ClientFactory
from ibkr_trader.broker.ibkr.client import IbkrPaperClient
from ibkr_trader.broker.state import BrokerState
from ibkr_trader.core.config import AppSettings
from ibkr_trader.core.errors import BrokerConnectionError, SafetyViolationError
from ibkr_trader.core.models import Bar, Instrument, utc_now
from ibkr_trader.core.modes import TradingMode
from ibkr_trader.database.audit import AuditStore, audit_path
from ibkr_trader.risk.engine import RiskContext, RiskEngine
from ibkr_trader.risk.kill_switch import KillSwitch
from ibkr_trader.strategies.ma_crossover import MaCrossoverStrategy, completed_daily_bars

EXIT_OK = 0
EXIT_BROKER_ERROR = 1
EXIT_CONFIG_ERROR = 2
EXIT_SAFETY = 3

TRADING_DAYS_PER_YEAR = 252


def history_duration(trading_bars: int) -> str:
    """IBKR duration string covering at least `trading_bars` daily bars.

    Converts trading days to calendar days with a margin for holidays; beyond
    one year the duration is expressed in years.
    """
    calendar_days = math.ceil(trading_bars * 365 / TRADING_DAYS_PER_YEAR) + 10
    if calendar_days <= 365:
        return f"{calendar_days} D"
    return f"{math.ceil(calendar_days / 365)} Y"


def run_strategy_signals(
    settings: AppSettings,
    wait_seconds: float,
    client_factory: ClientFactory = IbkrPaperClient,
    now: Callable[[], datetime] = utc_now,
) -> int:
    if settings.mode is not TradingMode.PAPER:
        print("strategy-signals requires IBKR_TRADER_MODE=paper")
        return EXIT_CONFIG_ERROR
    if settings.strategy is None:
        print("no strategy configured: set every IBKR_TRADER_STRATEGY__* value (see .env.example)")
        return EXIT_CONFIG_ERROR
    strategy = MaCrossoverStrategy(settings.strategy)

    audit = AuditStore(audit_path(settings.data_dir))
    audit.initialize()
    client = client_factory(settings)
    try:
        client.connect()
    except SafetyViolationError as exc:
        KillSwitch(settings.data_dir).trip(
            f"strategy-signals safety violation: {type(exc).__name__}")
        audit.record("safety", "paper session refused", {"error": type(exc).__name__})
        print(f"SAFETY STOP: {exc}. Kill switch tripped.")
        return EXIT_SAFETY
    except BrokerConnectionError as exc:
        print(f"BROKER ERROR: {exc}")
        return EXIT_BROKER_ERROR

    try:
        client.request_positions()
        duration = history_duration(strategy.history_bars_needed)
        requests: dict[str, int] = {}
        for symbol in strategy.symbols:  # one at a time: IBKR paces historical requests
            req = client.request_historical_bars(Instrument(symbol), duration=duration,
                                                 bar_size="1 day", what_to_show="TRADES",
                                                 use_rth=True)
            requests[symbol] = req
            client.wait_until(_request_done(req), wait_seconds)
        client.wait_until(lambda s: s.positions_complete, wait_seconds)
        client.cancel_positions()
        state = client.state
        if not state.positions_complete:
            print("BROKER ERROR: positions not received; no signals computed")
            return EXIT_BROKER_ERROR

        stamp = now()
        bars: dict[str, list[Bar]] = {
            symbol: completed_daily_bars(state.bars.get(req, []), stamp)
            for symbol, req in requests.items()
        }
        portfolio, _ = state.portfolio_snapshot()
        evaluations = strategy.evaluate(bars)
        intents = strategy.propose(portfolio, bars)

        p = settings.strategy
        print(f"Strategy {strategy.strategy_id}: {p.average.upper()} {p.fast_period}/"
              f"{p.slow_period}, stop-loss {p.stop_loss_pct}% below average cost, on completed "
              f"daily bars (history requested: {duration})")
        for ev in evaluations:
            held = portfolio.position(ev.symbol)
            qty = held.quantity if held is not None else Decimal(0)
            stop = strategy.stop_price(held)
            stop_text = "-" if qty <= 0 else (
                "UNKNOWN (no average cost from broker)" if stop is None else _fmt(stop))
            print(f"  {ev.symbol:<8} {ev.signal.value:<17} bars {ev.bars_used:>4}  "
                  f"close {ev.last_close}  fast {_fmt(ev.fast)}  slow {_fmt(ev.slow)}  "
                  f"held {qty}  stop {stop_text}")
            for err in state.errors_for(requests[ev.symbol]):
                print(f"           broker message {err.code}: {err.message}")

        engine = RiskEngine(settings.risk, KillSwitch(settings.data_dir))
        context = RiskContext(portfolio=portfolio, pnl_today=Decimal(0), orders_today=0)
        print("\nProposals (NOT submitted; risk pre-check assumes pnl_today=0, orders_today=0)")
        if not intents:
            print("  (none)")
        for intent in intents:
            decision = engine.evaluate(intent, context)
            verdict = "would pass" if decision.approved else "REJECTED: " + "; ".join(
                decision.reasons)
            print(f"  {intent.side.value} {intent.quantity} {intent.instrument.symbol} "
                  f"MKT (ref {intent.reference_price})  risk: {verdict}")
        audit.record("strategy", "signals evaluated", {
            "strategy": strategy.strategy_id,
            "signals": {ev.symbol: ev.signal.value for ev in evaluations},
            "proposals": len(intents),
        })
    finally:
        client.disconnect()
    return EXIT_OK


def _request_done(req_id: int) -> Callable[[BrokerState], bool]:
    def done(state: BrokerState) -> bool:
        return req_id in state.finished_requests or bool(state.errors_for(req_id))
    return done


def _fmt(value: Decimal | None) -> str:
    return "-" if value is None else f"{value:.4f}"
