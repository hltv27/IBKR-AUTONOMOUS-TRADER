"""Configuration loading and validation.

All settings come from environment variables (prefix ``IBKR_TRADER_``) or a
local, git-ignored ``.env`` file. Nested groups use ``__``, for example
``IBKR_TRADER_BROKER__PORT``.

Validation is fail-closed: anything ambiguous or unsafe is rejected at startup.
Nothing here invents account parameters or risk limits; where the owner has not
supplied a value, the dependent feature stays disabled.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict, SettingsError

from ibkr_trader.core.errors import ConfigurationError
from ibkr_trader.core.models import Instrument
from ibkr_trader.core.modes import TradingMode
from ibkr_trader.core.safety import LIVE_TRADING_AVAILABLE_IN_THIS_BUILD

#: Well-known IBKR default socket ports for LIVE sessions (TWS 7496, IB Gateway 4001).
#: A paper-mode configuration pointing at one of these is rejected as a likely mistake.
#: This is a tripwire, not a guarantee: ports are user-configurable in TWS / IB Gateway.
KNOWN_LIVE_DEFAULT_PORTS: frozenset[int] = frozenset({7496, 4001})


class BrokerSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    host: str = "127.0.0.1"
    port: int | None = Field(default=None, ge=1, le=65535)
    client_id: int | None = Field(default=None, ge=0)
    account_id: SecretStr | None = None
    read_only: bool = True
    """Mirror of the IB Gateway "Read-Only API" setting. Must stay True in this build."""
    connect_timeout_seconds: float = Field(default=10.0, gt=0, le=120)
    """How long to wait for the API handshake (nextValidId + managedAccounts)."""
    market_data_type: Literal[1, 2, 3, 4] | None = None
    """Optional `reqMarketDataType` value. Unset: the Gateway's default applies.
    IBKR documents 1=live, 2=frozen, 3=delayed, 4=delayed-frozen; check your
    market-data subscriptions before choosing."""


class RiskLimitsSettings(BaseModel):
    """Hard risk limits. Every field is required: there are no built-in defaults.

    If this whole group is absent, the Risk Engine rejects every order.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    max_order_notional: Decimal = Field(gt=0)
    max_position_notional: Decimal = Field(gt=0)
    max_gross_exposure: Decimal = Field(gt=0)
    max_daily_loss: Decimal = Field(gt=0)
    """Positive number. Trading that adds risk stops once today's P&L <= -max_daily_loss."""
    max_orders_per_day: int = Field(gt=0)
    allow_short_selling: bool

    @model_validator(mode="after")
    def _coherent(self) -> Self:
        if self.max_order_notional > self.max_position_notional:
            raise ValueError("max_order_notional cannot exceed max_position_notional")
        if self.max_position_notional > self.max_gross_exposure:
            raise ValueError("max_position_notional cannot exceed max_gross_exposure")
        return self


class MaCrossoverSettings(BaseModel):
    """Moving-average crossover parameters. Every field is required: there are
    no built-in periods, symbols, sizes or stops. If this group is absent, no strategy runs."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    symbols: tuple[str, ...] = Field(min_length=1, max_length=50)
    """ETFs (or stocks) traded in USD. Env value is a JSON list, e.g. ``["AAA","BBB@EXCH"]``:
    ``SYMBOL@EXCHANGE`` sets the IBKR primary exchange for a symbol listed on several
    exchanges; a bare symbol means its US listing."""
    primary_exchanges: dict[str, str] = Field(default_factory=dict)
    """symbol -> IBKR primary exchange code; filled from ``SYMBOL@EXCHANGE`` entries."""
    fast_period: int = Field(ge=2, le=500)
    slow_period: int = Field(ge=3, le=500)
    """Periods in completed daily bars."""
    average: Literal["sma", "ema"]
    position_notional: Decimal = Field(gt=0)
    """USD to allocate per entry; quantity = floor(position_notional / last close)."""
    stop_loss_pct: Decimal = Field(gt=0, lt=100)
    """Sell the whole long position when a completed daily close is at or below
    the broker's average cost minus this percentage (e.g. 8 = 8 %)."""

    @model_validator(mode="before")
    @classmethod
    def _split_exchanges(cls, data: object) -> object:
        if not isinstance(data, dict) or "symbols" not in data:
            return data
        raw = data["symbols"]
        if isinstance(raw, str):
            raw = raw.split(",")
        if not isinstance(raw, list | tuple):
            return data
        symbols: list[str] = []
        exchanges: dict[str, str] = dict(data.get("primary_exchanges") or {})
        for entry in raw:
            text = str(entry).strip().upper()
            if not text:
                continue
            symbol, sep, exchange = text.partition("@")
            symbols.append(symbol)
            if sep:
                exchanges[symbol] = exchange
        return {**data, "symbols": tuple(symbols), "primary_exchanges": exchanges}

    @model_validator(mode="after")
    def _valid_symbols(self) -> Self:
        for symbol in self.symbols:
            Instrument(symbol, primary_exchange=self.primary_exchanges.get(symbol))
        if len(set(self.symbols)) != len(self.symbols):
            raise ValueError("symbols must not repeat")
        unknown = set(self.primary_exchanges) - set(self.symbols)
        if unknown:
            raise ValueError("primary_exchanges names symbols that are not configured")
        return self

    def instrument(self, symbol: str) -> Instrument:
        return Instrument(symbol, primary_exchange=self.primary_exchanges.get(symbol))

    @model_validator(mode="after")
    def _periods(self) -> Self:
        if self.fast_period >= self.slow_period:
            raise ValueError("fast_period must be smaller than slow_period")
        return self


class AppSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="IBKR_TRADER_",
        env_nested_delimiter="__",
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="forbid",
        frozen=True,
    )

    mode: TradingMode = TradingMode.SAFE
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: Literal["json", "text"] = "json"
    data_dir: Path = Path("var")
    broker: BrokerSettings = BrokerSettings()
    risk: RiskLimitsSettings | None = None
    strategy: MaCrossoverSettings | None = None

    @model_validator(mode="after")
    def _enforce_safety(self) -> Self:
        if self.mode is TradingMode.LIVE and not LIVE_TRADING_AVAILABLE_IN_THIS_BUILD:
            raise ValueError(
                "LIVE mode is disabled in this build. It cannot be enabled through "
                "configuration; it requires a reviewed code change."
            )
        if (self.strategy is not None and self.risk is not None
                and self.strategy.position_notional > self.risk.max_order_notional):
            raise ValueError(
                "strategy.position_notional exceeds risk.max_order_notional: "
                "every entry would be rejected"
            )
        if not self.broker.read_only:
            raise ValueError("broker.read_only must be true in this build")
        if self.mode is TradingMode.PAPER:
            if self.broker.port is None or self.broker.client_id is None:
                raise ValueError("paper mode requires broker.port and broker.client_id")
            if self.broker.port in KNOWN_LIVE_DEFAULT_PORTS:
                raise ValueError(
                    f"broker.port {self.broker.port} is an IBKR default LIVE port; "
                    "refusing to start in paper mode"
                )
            account = self.broker.account_id
            if account is not None and not account.get_secret_value().startswith("DU"):
                raise ValueError(
                    "broker.account_id does not look like an IBKR paper account; "
                    "refusing to start in paper mode"
                )
        return self

    def sensitive_values(self) -> tuple[str, ...]:
        """Raw secret values that the log redactor must mask."""
        values: list[str] = []
        if self.broker.account_id is not None:
            values.append(self.broker.account_id.get_secret_value())
        return tuple(v for v in values if v)


def describe_validation_error(exc: ValidationError) -> list[str]:
    """Render a ValidationError WITHOUT input values.

    Pydantic's default message echoes the offending input, which could include
    an account identifier. Only the field location and message are kept.
    """
    lines: list[str] = []
    for err in exc.errors(include_input=False, include_url=False):
        location = ".".join(str(part) for part in err["loc"]) or "<settings>"
        lines.append(f"{location}: {err['msg']}")
    return lines


def load_settings(env_file: Path | None = Path(".env")) -> AppSettings:
    """Load and validate settings. Raises ConfigurationError with a redacted message."""
    try:
        return AppSettings(_env_file=env_file)
    except ValidationError as exc:
        raise ConfigurationError("; ".join(describe_validation_error(exc))) from None
    except SettingsError as exc:
        # Raised before validation when a value cannot be decoded (e.g. a list
        # variable that is not JSON). The message names the field, not the value.
        raise ConfigurationError(str(exc)) from None
