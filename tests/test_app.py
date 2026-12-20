from __future__ import annotations

from pathlib import Path

import pytest

from ibkr_trader.app.main import EXIT_CONFIG_ERROR, EXIT_OK, main
from ibkr_trader.risk.kill_switch import KillSwitch


def test_self_check_passes_in_default_safe_mode(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("IBKR_TRADER_DATA_DIR", str(tmp_path))
    assert main(["check"]) == EXIT_OK
    out = capsys.readouterr().out
    assert "RESULT: HEALTHY" in out
    assert "every order will be rejected" in out
    assert (tmp_path / "trader.sqlite3").exists()


def test_live_mode_exits_with_config_error(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("IBKR_TRADER_MODE", "live")
    assert main(["check"]) == EXIT_CONFIG_ERROR
    assert "LIVE mode is disabled" in capsys.readouterr().err


def test_config_error_does_not_print_account_id(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("IBKR_TRADER_MODE", "paper")
    monkeypatch.setenv("IBKR_TRADER_BROKER__PORT", "4002")
    monkeypatch.setenv("IBKR_TRADER_BROKER__CLIENT_ID", "1")
    monkeypatch.setenv("IBKR_TRADER_BROKER__ACCOUNT_ID", "U7777777")
    assert main(["check"]) == EXIT_CONFIG_ERROR
    captured = capsys.readouterr()
    assert "U7777777" not in captured.err + captured.out


def test_kill_switch_cli_trip_and_status(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("IBKR_TRADER_DATA_DIR", str(tmp_path))
    assert main(["kill-switch", "trip", "--reason", "test"]) == EXIT_OK
    assert KillSwitch(tmp_path).is_tripped()
    main(["kill-switch", "status"])
    assert "TRIPPED" in capsys.readouterr().out


def _fake_factory(script):  # type: ignore[no-untyped-def]
    from tests.fakes import make_client

    return lambda settings: make_client(script, settings)


def test_paper_snapshot_requires_paper_mode(capsys: pytest.CaptureFixture[str]) -> None:
    from ibkr_trader.app.paper_snapshot import EXIT_CONFIG_ERROR as SNAP_CONFIG
    from ibkr_trader.app.paper_snapshot import run_paper_snapshot
    from ibkr_trader.core.config import AppSettings

    assert run_paper_snapshot(AppSettings(_env_file=None), [], 1) == SNAP_CONFIG


def test_paper_snapshot_prints_report_without_account_ids(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from decimal import Decimal

    from ibkr_trader.app.paper_snapshot import EXIT_OK as SNAP_OK
    from ibkr_trader.app.paper_snapshot import run_paper_snapshot
    from tests.fakes import PAPER_ACCOUNT, Script, paper_settings

    script = Script(positions=[("SPY", Decimal("3"), 400.0)], prices={"SPY": {4: 500.0}})
    settings = paper_settings().model_copy(update={"data_dir": tmp_path})
    assert run_paper_snapshot(settings, ["spy"], 2, _fake_factory(script)) == SNAP_OK
    out = capsys.readouterr().out
    assert "NetLiquidation" in out and "SPY" in out and "last 500.0" in out
    assert PAPER_ACCOUNT not in out
    assert "disconnect" in script.calls


def test_paper_snapshot_live_account_trips_kill_switch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from ibkr_trader.app.paper_snapshot import EXIT_SAFETY, run_paper_snapshot
    from tests.fakes import Script, paper_settings

    settings = paper_settings().model_copy(update={"data_dir": tmp_path})
    assert run_paper_snapshot(settings, [], 1, _fake_factory(Script(accounts="U0000009"))) \
        == EXIT_SAFETY
    assert KillSwitch(tmp_path).is_tripped()
    assert "U0000009" not in capsys.readouterr().out
