"""LIVE readiness gate (ADR-010).

`ibkr-trader live-readiness` lists every precondition for real-money trading
and whether it is met. It changes nothing. Passing it does NOT enable LIVE:
the final switch remains the build constant
`core.safety.LIVE_TRADING_AVAILABLE_IN_THIS_BUILD`, changed only on the
owner's explicit request, in a reviewed commit, after this gate passes.
"""

from __future__ import annotations

from ibkr_trader.app.evidence import (
    EVIDENCE_CATEGORY,
    KILL_SWITCH_CATEGORY,
    KILL_SWITCH_RESET,
    KILL_SWITCH_TRIPPED,
    PAPER_CONNECTION_OK,
    PAPER_ORDER_ROUNDTRIP_OK,
)
from ibkr_trader.broker.ibkr.client import MIN_IBAPI_VERSION, ibapi_version
from ibkr_trader.core.config import AppSettings
from ibkr_trader.core.safety import (
    LIVE_TRADING_AVAILABLE_IN_THIS_BUILD,
    ORDER_SUBMISSION_AVAILABLE_IN_THIS_BUILD,
)
from ibkr_trader.database.audit import AuditStore, audit_path
from ibkr_trader.monitoring.health import HealthReport, Status
from ibkr_trader.risk.kill_switch import KillSwitch
from ibkr_trader.strategies.factory import configured_strategies

EXIT_READY = 0
EXIT_NOT_READY = 1


def _ok(condition: bool) -> Status:
    return Status.OK if condition else Status.FAIL


def evaluate_readiness(settings: AppSettings) -> HealthReport:
    report = HealthReport()
    audit = AuditStore(audit_path(settings.data_dir))

    version = ibapi_version()
    report.add("1 official ibapi", _ok(version is not None and version >= MIN_IBAPI_VERSION),
               f"installed {version}, minimum {MIN_IBAPI_VERSION}")

    report.add("2 risk limits", _ok(settings.risk is not None),
               "configured by owner" if settings.risk is not None
               else "not configured: owner must set all six IBKR_TRADER_RISK__* values")

    strategies = configured_strategies(settings)
    report.add("3 strategy", _ok(bool(strategies)),
               "configured: " + ", ".join(s.strategy_id for s in strategies) if strategies
               else "none configured: set every IBKR_TRADER_STRATEGY__* value")

    report.add("4 order execution", _ok(ORDER_SUBMISSION_AVAILABLE_IN_THIS_BUILD),
               "implemented" if ORDER_SUBMISSION_AVAILABLE_IN_THIS_BUILD
               else "not implemented (Phase 3)")

    connections = audit.count(EVIDENCE_CATEGORY, PAPER_CONNECTION_OK)
    report.add("5 paper connection", _ok(connections >= 1),
               f"{connections} successful paper-snapshot run(s) recorded")

    roundtrips = audit.count(EVIDENCE_CATEGORY, PAPER_ORDER_ROUNDTRIP_OK)
    report.add("6 paper order round-trip", _ok(roundtrips >= 1),
               f"{roundtrips} recorded (submit, acknowledge, fill/cancel verified in paper)")

    trips = audit.count(KILL_SWITCH_CATEGORY, KILL_SWITCH_TRIPPED)
    resets = audit.count(KILL_SWITCH_CATEGORY, KILL_SWITCH_RESET)
    armed = not KillSwitch(settings.data_dir).is_tripped()
    report.add("7 kill-switch drill", _ok(trips >= 1 and resets >= 1 and armed),
               f"trips={trips} resets={resets} currently {'armed' if armed else 'TRIPPED'}")
    return report


def run_live_readiness(settings: AppSettings) -> int:
    report = evaluate_readiness(settings)
    print("LIVE readiness (changes nothing)")
    for check in report.checks:
        print(f"  [{check.status.value:<4}] {check.name:<26} {check.detail}")
    lock = "UNLOCKED" if LIVE_TRADING_AVAILABLE_IN_THIS_BUILD else "LOCKED"
    print(f"  final switch: {lock} (build constant; changed only on the owner's explicit "
          "request after every check above passes)")
    ready = report.healthy
    print("RESULT:", "READY FOR OWNER DECISION" if ready else "NOT READY")
    return EXIT_READY if ready else EXIT_NOT_READY
