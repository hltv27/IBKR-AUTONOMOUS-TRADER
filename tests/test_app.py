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
