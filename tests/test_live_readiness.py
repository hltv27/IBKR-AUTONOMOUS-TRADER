from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from ibkr_trader.app import live_readiness
from ibkr_trader.app.evidence import EVIDENCE_CATEGORY, PAPER_ORDER_ROUNDTRIP_OK
from ibkr_trader.app.live_readiness import (
    EXIT_NOT_READY,
    EXIT_READY,
    evaluate_readiness,
    run_live_readiness,
)
from ibkr_trader.app.main import main
from ibkr_trader.app.paper_snapshot import run_paper_snapshot
from ibkr_trader.core.config import AppSettings, RiskLimitsSettings
from ibkr_trader.core.models import Horizon
from ibkr_trader.database.audit import AuditStore, audit_path
from ibkr_trader.strategies import registry
from tests.fakes import Script, make_client, paper_settings


def statuses(settings: AppSettings) -> dict[str, str]:
    return {c.name: c.status.value for c in evaluate_readiness(settings).checks}


@pytest.fixture
def safe(tmp_path: Path) -> AppSettings:
    return AppSettings(_env_file=None, data_dir=tmp_path)  # type: ignore[arg-type]


@pytest.fixture(autouse=True)
def _clean_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "_REGISTERED", [])


def test_fresh_install_is_not_ready_and_changes_nothing(
    safe: AppSettings, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_live_readiness(safe) == EXIT_NOT_READY
    out = capsys.readouterr().out
    assert "NOT READY" in out and "final switch: LOCKED" in out
    s = statuses(safe)
    for item in ("2 risk limits", "3 strategy", "4 order execution", "5 paper connection",
                 "6 paper order round-trip", "7 kill-switch drill"):
        assert s[item] == "FAIL", item
    assert list(safe.data_dir.iterdir()) == []


def test_successful_paper_snapshot_records_evidence(tmp_path: Path) -> None:
    settings = paper_settings().model_copy(update={"data_dir": tmp_path})
    run_paper_snapshot(settings, [], 2, lambda s: make_client(Script(), s))
    assert statuses(settings)["5 paper connection"] == "OK"


def test_failed_paper_snapshot_records_no_evidence(tmp_path: Path) -> None:
    settings = paper_settings().model_copy(update={"data_dir": tmp_path})
    run_paper_snapshot(settings, [], 1, lambda s: make_client(Script(accounts="U0000001"), s))
    assert statuses(settings)["5 paper connection"] == "FAIL"


def test_kill_switch_drill_via_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                   safe: AppSettings) -> None:
    monkeypatch.setenv("IBKR_TRADER_DATA_DIR", str(safe.data_dir))
    main(["kill-switch", "trip", "--reason", "drill"])
    assert statuses(safe)["7 kill-switch drill"] == "FAIL"  # still tripped
    monkeypatch.setattr("builtins.input", lambda _: "RESET KILL SWITCH")
    main(["kill-switch", "reset"])
    assert statuses(safe)["7 kill-switch drill"] == "OK"


def test_all_evidence_gives_ready_but_live_stays_locked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, test_limits: RiskLimitsSettings
) -> None:
    settings = paper_settings().model_copy(update={"data_dir": tmp_path, "risk": test_limits})
    run_paper_snapshot(settings, [], 2, lambda s: make_client(Script(), s))
    store = AuditStore(audit_path(tmp_path))
    store.record(EVIDENCE_CATEGORY, PAPER_ORDER_ROUNDTRIP_OK, {})
    store.record("kill_switch", "tripped", {})
    store.record("kill_switch", "reset", {})
    registry.register(SimpleNamespace(strategy_id="s1", horizon=Horizon.SWING))  # type: ignore[arg-type]
    monkeypatch.setattr(live_readiness, "ORDER_SUBMISSION_AVAILABLE_IN_THIS_BUILD", True)
    monkeypatch.setattr(live_readiness, "ibapi_version", lambda: (10, 50, 2))

    assert run_live_readiness(settings) == EXIT_READY
    # Passing the gate does not unlock LIVE: configuration still refuses it.
    with pytest.raises(ValidationError, match="LIVE mode is disabled"):
        AppSettings(_env_file=None, mode="live")  # type: ignore[arg-type]


def test_registry_rejects_duplicates() -> None:
    strat = SimpleNamespace(strategy_id="dup", horizon=Horizon.SWING)
    registry.register(strat)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        registry.register(strat)  # type: ignore[arg-type]


