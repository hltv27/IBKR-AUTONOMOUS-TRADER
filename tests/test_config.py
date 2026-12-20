from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from ibkr_trader.core.config import AppSettings, RiskLimitsSettings, load_settings
from ibkr_trader.core.errors import ConfigurationError
from ibkr_trader.core.modes import TradingMode

FAKE_PAPER_ACCOUNT = "DU0000000"  # fabricated test value, not a real account


def settings(**env: str) -> AppSettings:
    return AppSettings(_env_file=None, **env)  # type: ignore[arg-type]


def test_defaults_are_safe() -> None:
    s = AppSettings(_env_file=None)
    assert s.mode is TradingMode.SAFE
    assert s.broker.read_only is True
    assert s.broker.port is None
    assert s.broker.client_id is None
    assert s.broker.account_id is None
    assert s.risk is None


def test_live_mode_is_rejected() -> None:
    with pytest.raises(ValidationError, match="LIVE mode is disabled"):
        settings(mode="live")


def test_live_mode_rejected_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IBKR_TRADER_MODE", "live")
    with pytest.raises(ConfigurationError, match="LIVE mode is disabled"):
        load_settings(env_file=None)


def test_read_only_cannot_be_disabled() -> None:
    with pytest.raises(ValidationError, match="read_only"):
        settings(broker={"read_only": False})  # type: ignore[arg-type]


def test_paper_requires_port_and_client_id() -> None:
    with pytest.raises(ValidationError, match=r"requires broker\.port"):
        settings(mode="paper")


@pytest.mark.parametrize("port", [7496, 4001])
def test_paper_rejects_known_live_ports(port: int) -> None:
    with pytest.raises(ValidationError, match="LIVE port"):
        settings(mode="paper", broker={"port": port, "client_id": 1})  # type: ignore[arg-type]


def test_paper_rejects_non_paper_account_id() -> None:
    with pytest.raises(ValidationError, match="paper account"):
        settings(mode="paper",
                 broker={"port": 4002, "client_id": 1, "account_id": "U0000000"})  # type: ignore[arg-type]


def test_paper_accepts_complete_configuration() -> None:
    s = settings(mode="paper",
                 broker={"port": 4002, "client_id": 7, "account_id": FAKE_PAPER_ACCOUNT})  # type: ignore[arg-type]
    assert s.mode is TradingMode.PAPER


def test_account_id_never_rendered() -> None:
    s = settings(broker={"account_id": FAKE_PAPER_ACCOUNT})  # type: ignore[arg-type]
    for rendered in (repr(s), str(s), s.model_dump_json(), str(s.model_dump())):
        assert FAKE_PAPER_ACCOUNT not in rendered
    assert s.sensitive_values() == (FAKE_PAPER_ACCOUNT,)


def test_validation_error_message_does_not_leak_input(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IBKR_TRADER_MODE", "paper")
    monkeypatch.setenv("IBKR_TRADER_BROKER__PORT", "4002")
    monkeypatch.setenv("IBKR_TRADER_BROKER__CLIENT_ID", "1")
    monkeypatch.setenv("IBKR_TRADER_BROKER__ACCOUNT_ID", "U9999999")
    with pytest.raises(ConfigurationError) as info:
        load_settings(env_file=None)
    assert "U9999999" not in str(info.value)
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__ is True


def test_nested_env_variables_are_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IBKR_TRADER_BROKER__HOST", "10.0.0.5")
    assert load_settings(env_file=None).broker.host == "10.0.0.5"


def test_empty_values_are_ignored(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("IBKR_TRADER_BROKER__PORT=\nIBKR_TRADER_BROKER__CLIENT_ID=\n", encoding="utf-8")
    assert load_settings(env_file=env).broker.port is None


def test_env_example_loads_in_safe_mode() -> None:
    example = Path(__file__).resolve().parents[1] / ".env.example"
    s = load_settings(env_file=example)
    assert s.mode is TradingMode.SAFE
    assert s.risk is None


def test_unknown_prefixed_variable_is_rejected(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("IBKR_TRADER_MOOD=live\n", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        load_settings(env_file=env)


def test_partial_risk_limits_are_rejected() -> None:
    with pytest.raises(ValidationError):
        settings(risk={"max_order_notional": "100"})  # type: ignore[arg-type]


def test_risk_limits_must_be_coherent() -> None:
    with pytest.raises(ValidationError, match="cannot exceed"):
        RiskLimitsSettings(
            max_order_notional=Decimal("500"), max_position_notional=Decimal("100"),
            max_gross_exposure=Decimal("1000"), max_daily_loss=Decimal("10"),
            max_orders_per_day=1, allow_short_selling=False,
        )


@pytest.mark.parametrize("field", ["max_order_notional", "max_daily_loss"])
def test_risk_limits_must_be_positive(field: str) -> None:
    values: dict[str, object] = {
        "max_order_notional": "1", "max_position_notional": "2", "max_gross_exposure": "3",
        "max_daily_loss": "1", "max_orders_per_day": 1, "allow_short_selling": False,
    }
    values[field] = "0"
    with pytest.raises(ValidationError):
        RiskLimitsSettings(**values)  # type: ignore[arg-type]
