"""Command-line entry point.

Phase 1 commands (none opens a broker connection or submits orders):

    ibkr-trader check                      validate configuration and run the self-check
    ibkr-trader kill-switch status
    ibkr-trader kill-switch trip --reason "..."
    ibkr-trader kill-switch reset          prompts for the reset phrase
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from ibkr_trader import __version__
from ibkr_trader.broker.interfaces import official_ibapi_installed
from ibkr_trader.core.config import AppSettings, load_settings
from ibkr_trader.core.errors import ConfigurationError
from ibkr_trader.core.safety import (
    LIVE_TRADING_AVAILABLE_IN_THIS_BUILD,
    ORDER_SUBMISSION_AVAILABLE_IN_THIS_BUILD,
)
from ibkr_trader.database.audit import AuditStore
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
    return parser


def _self_check(settings: AppSettings) -> HealthReport:
    report = HealthReport()
    report.add("mode", Status.OK, f"{settings.mode.value} (live available in build: "
               f"{LIVE_TRADING_AVAILABLE_IN_THIS_BUILD})")

    data_dir = settings.data_dir
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        audit = AuditStore(data_dir / "trader.sqlite3")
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

    report.add("broker_api",
               Status.OK if official_ibapi_installed() else Status.WARN,
               "ibapi importable" if official_ibapi_installed()
               else "official ibapi not installed (required from Phase 2)")
    report.add("broker_connection", Status.OK, "not attempted in Phase 1")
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
        print("kill switch TRIPPED")
    elif args.action == "reset":
        phrase = input("Type the reset phrase to confirm: ")
        try:
            ks.reset(phrase)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return EXIT_UNHEALTHY
        print("kill switch reset")
    return EXIT_OK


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
    return _run_check(settings)


if __name__ == "__main__":
    raise SystemExit(main())
