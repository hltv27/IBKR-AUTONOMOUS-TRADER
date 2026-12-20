"""Command-line entry point.

Phase 1 commands (none opens a broker connection or submits orders):

    ibkr-trader check                      validate configuration and run the self-check
    ibkr-trader kill-switch status
    ibkr-trader kill-switch trip --reason "..."
    ibkr-trader kill-switch reset          prompts for the reset phrase
    ibkr-trader paper-snapshot [--symbols SPY QQQ]
                                           read-only paper session: account, positions, quotes
    ibkr-trader strategy-signals           dry run: configured strategy on paper data, no orders
    ibkr-trader live-readiness             what is still missing before LIVE (changes nothing)
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from ibkr_trader import __version__
from ibkr_trader.app.evidence import (
    KILL_SWITCH_CATEGORY,
    KILL_SWITCH_RESET,
    KILL_SWITCH_TRIPPED,
)
from ibkr_trader.app.live_readiness import run_live_readiness
from ibkr_trader.app.paper_snapshot import run_paper_snapshot
from ibkr_trader.app.strategy_signals import run_strategy_signals
from ibkr_trader.broker.ibkr.client import MIN_IBAPI_VERSION, ibapi_version
from ibkr_trader.core.config import AppSettings, load_settings
from ibkr_trader.core.errors import ConfigurationError
from ibkr_trader.core.safety import (
    LIVE_TRADING_AVAILABLE_IN_THIS_BUILD,
    ORDER_SUBMISSION_AVAILABLE_IN_THIS_BUILD,
)
from ibkr_trader.database.audit import AuditStore, audit_path
from ibkr_trader.execution.gateway import DisabledExecutionGateway
from ibkr_trader.monitoring.health import HealthReport, Status
from ibkr_trader.monitoring.logging_setup import RedactionFilter, configure_logging
from ibkr_trader.risk.engine import RiskEngine
from ibkr_trader.risk.kill_switch import KillSwitch

logger = logging.getLogger("ibkr_trader")

EXIT_OK = 0
EXIT_UNHEALTHY = 1
EXIT_CONFIG_ERROR = 2


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ibkr-trader", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env-file", type=Path, default=Path(".env"),
                        help="path to the .env file (default: ./.env)")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("check", help="validate configuration and run the self-check (default)")
    ks = sub.add_parser("kill-switch", help="inspect or operate the kill switch")
    ks_sub = ks.add_subparsers(dest="action", required=True)
    ks_sub.add_parser("status")
    trip = ks_sub.add_parser("trip")
    trip.add_argument("--reason", required=True)
    ks_sub.add_parser("reset")
    snap = sub.add_parser("paper-snapshot",
                          help="read-only paper session: account summary, positions, quotes")
    snap.add_argument("--symbols", nargs="*", default=[], help="US stock/ETF symbols to quote")
    snap.add_argument("--wait", type=float, default=10.0,
                      help="seconds to wait for each data request (default: 10)")
    sig = sub.add_parser("strategy-signals",
                         help="dry run of the configured strategy on paper data (no orders)")
    sig.add_argument("--wait", type=float, default=15.0,
                     help="seconds to wait for each data request (default: 15)")
    sub.add_parser("live-readiness",
                   help="report every precondition for LIVE trading (changes nothing)")
    return parser


def _self_check(settings: AppSettings) -> HealthReport:
    report = HealthReport()
    report.add("mode", Status.OK, f"{settings.mode.value} (live available in build: "
               f"{LIVE_TRADING_AVAILABLE_IN_THIS_BUILD})")

    data_dir = settings.data_dir
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        audit = AuditStore(audit_path(data_dir))
        audit.initialize()
        audit.record("startup", "self-check", {"version": __version__,
                                              "mode": settings.mode.value})
        report.add("database", Status.OK, "audit log writable")
    except OSError as exc:
        report.add("database", Status.FAIL, f"cannot initialise audit log: {exc.strerror}")

    kill_switch = KillSwitch(data_dir)
    report.add("kill_switch",
               Status.WARN if kill_switch.is_tripped() else Status.OK,
               "TRIPPED" if kill_switch.is_tripped() else "armed (not tripped)")

    engine = RiskEngine(settings.risk, kill_switch)
    report.add("risk_engine",
               Status.OK if engine.limits_configured else Status.WARN,
               "limits configured" if engine.limits_configured
               else "limits NOT configured: every order will be rejected (fail-closed)")

    DisabledExecutionGateway()  # the only gateway this build can construct
    report.add("execution", Status.OK, "order submission disabled "
               f"(available in build: {ORDER_SUBMISSION_AVAILABLE_IN_THIS_BUILD})")

    minimum = ".".join(map(str, MIN_IBAPI_VERSION))
    version = ibapi_version()
    if version is None:
        report.add("broker_api", Status.WARN,
                   f"official ibapi not installed (needed for paper mode, >= {minimum})")
    elif version < MIN_IBAPI_VERSION:
        report.add("broker_api", Status.FAIL,
                   f"ibapi {'.'.join(map(str, version))} is older than {minimum}")
    else:
        report.add("broker_api", Status.OK, f"ibapi {'.'.join(map(str, version))} importable")
    report.add("broker_connection", Status.OK,
               "not attempted by `check`; use `paper-snapshot` (mode=paper)")
    return report


def _run_check(settings: AppSettings) -> int:
    report = _self_check(settings)
    for check in report.checks:
        logger.info("self-check", extra={"check": check.name, "status": check.status.value,
                                         "detail": check.detail})
    print(f"ibkr-trader {__version__} self-check")
    for check in report.checks:
        print(f"  [{check.status.value:<4}] {check.name:<18} {check.detail}")
    print("RESULT:", "HEALTHY" if report.healthy else "UNHEALTHY")
    return EXIT_OK if report.healthy else EXIT_UNHEALTHY


def _run_kill_switch(settings: AppSettings, args: argparse.Namespace) -> int:
    ks = KillSwitch(settings.data_dir)
    if args.action == "status":
        print("TRIPPED" if ks.is_tripped() else "armed (not tripped)")
    elif args.action == "trip":
        ks.trip(args.reason)
        _audit(settings).record(KILL_SWITCH_CATEGORY, KILL_SWITCH_TRIPPED, {})
        print("kill switch TRIPPED")
    elif args.action == "reset":
        phrase = input("Type the reset phrase to confirm: ")
        try:
            ks.reset(phrase)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return EXIT_UNHEALTHY
        _audit(settings).record(KILL_SWITCH_CATEGORY, KILL_SWITCH_RESET, {})
        print("kill switch reset")
    return EXIT_OK


def _audit(settings: AppSettings) -> AuditStore:
    store = AuditStore(audit_path(settings.data_dir))
    store.initialize()
    return store


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        settings = load_settings(args.env_file if args.env_file.exists() else None)
    except ConfigurationError as exc:
        print(f"CONFIGURATION ERROR: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR

    configure_logging(settings.log_level, settings.log_format)
    for secret in settings.sensitive_values():
        RedactionFilter.register_secret(secret)

    if args.command == "kill-switch":
        return _run_kill_switch(settings, args)
    if args.command == "live-readiness":
        return run_live_readiness(settings)
    if args.command == "paper-snapshot":
        return run_paper_snapshot(settings, args.symbols, args.wait)
    if args.command == "strategy-signals":
        return run_strategy_signals(settings, args.wait)
    return _run_check(settings)


if __name__ == "__main__":
    raise SystemExit(main())
