"""Moving-average crossover strategy: pure logic, config, and dry-run command.

All prices, periods, symbols and sizes here are arbitrary TEST values.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from ibkr_trader.app.live_readiness import evaluate_readiness
from ibkr_trader.app.strategy_signals import (
    EXIT_CONFIG_ERROR,
    EXIT_OK,
    EXIT_SAFETY,
    history_duration,
    run_strategy_signals,
)
from ibkr_trader.core.config import AppSettings, MaCrossoverSettings, RiskLimitsSettings
from ibkr_trader.core.models import Bar, PortfolioSnapshot, Position, Side
from ibkr_trader.database.audit import AuditStore, audit_path
from ibkr_trader.risk.kill_switch import KillSwitch
from ibkr_trader.strategies.factory import configured_strategies
from ibkr_trader.strategies.ma_crossover import (
    MaCrossoverStrategy,
    Signal,
    completed_daily_bars,
    evaluate_closes,
    moving_averages,
)
from tests.fakes import Script, make_client, paper_settings

D = Decimal


def params(**overrides: object) -> MaCrossoverSettings:
    values: dict[str, object] = {"symbols": ("AAA",), "fast_period": 2, "slow_period": 3,
                                 "average": "sma", "position_notional": D("1000"),
                                 "stop_loss_pct": D("8")}
    values.update(overrides)
    return MaCrossoverSettings(**values)  # type: ignore[arg-type]


def daily(symbol: str, closes: list[str], last_day: date = date(2026, 12, 18)) -> list[Bar]:
    days = [last_day - timedelta(days=len(closes) - 1 - i) for i in range(len(closes))]
    return [Bar(symbol, d.strftime("%Y%m%d"), D(c), D(c), D(c), D(c), D(1))
            for d, c in zip(days, closes, strict=True)]


def holding(symbol: str, qty: str, avg_cost: str | None = None) -> PortfolioSnapshot:
    cost = D(avg_cost) if avg_cost is not None else None
    return PortfolioSnapshot(positions={symbol: Position(symbol, D(qty), D("10"), cost)})


# Closes chosen so that SMA(2) crosses SMA(3) on the last bar.
CROSS_UP = ["10", "10", "9", "12"]     # fast 9.5->10.5, slow ~9.67->10.33
CROSS_DOWN = ["10", "10", "11", "8"]   # fast 10.5->9.5, slow ~10.33->9.67
STAY_BELOW = ["12", "11", "10", "9"]


# --- averages and signals ----------------------------------------------------
def test_sma_values() -> None:
    assert moving_averages([D(1), D(2), D(3), D(4)], 2, "sma") == [D("1.5"), D("2.5"), D("3.5")]


def test_ema_seeded_with_sma() -> None:
    values = moving_averages([D(1), D(2), D(3)], 2, "ema")
    assert values[0] == D("1.5")
    assert values[1] == D(2) / 3 * 3 + (1 - D(2) / 3) * D("1.5")


def test_insufficient_history_gives_no_signal() -> None:
    ev = evaluate_closes("AAA", [D(1), D(2), D(3)], 2, 3, "sma")
    assert ev.signal is Signal.INSUFFICIENT_DATA


@pytest.mark.parametrize(("closes", "signal"), [
    (CROSS_UP, Signal.CROSS_UP), (CROSS_DOWN, Signal.CROSS_DOWN),
    (STAY_BELOW, Signal.BELOW), (["9", "10", "11", "12"], Signal.ABOVE),
    (["10", "10", "10", "10"], Signal.BELOW),
])
def test_signals(closes: list[str], signal: Signal) -> None:
    assert evaluate_closes("AAA", [D(c) for c in closes], 2, 3, "sma").signal is signal


# --- proposals -----------------------------------------------------------------
def test_cross_up_when_flat_buys_whole_shares() -> None:
    intents = MaCrossoverStrategy(params()).propose(PortfolioSnapshot.empty(),
                                                    {"AAA": daily("AAA", CROSS_UP)})
    assert len(intents) == 1
    assert intents[0].side is Side.BUY
    assert intents[0].quantity == D(83)  # floor(1000 / 12)
    assert intents[0].reference_price == D(12)
    assert intents[0].strategy_id == "ma_crossover"


def test_cross_up_when_already_long_does_nothing() -> None:
    strategy = MaCrossoverStrategy(params())
    assert strategy.propose(holding("AAA", "5"), {"AAA": daily("AAA", CROSS_UP)}) == []


def test_notional_below_one_share_does_nothing() -> None:
    strategy = MaCrossoverStrategy(params(position_notional=D("5")))
    assert strategy.propose(PortfolioSnapshot.empty(), {"AAA": daily("AAA", CROSS_UP)}) == []


def test_no_entry_mid_trend() -> None:
    strategy = MaCrossoverStrategy(params())
    bars = {"AAA": daily("AAA", ["9", "10", "11", "12"])}
    assert strategy.propose(PortfolioSnapshot.empty(), bars) == []


@pytest.mark.parametrize("closes", [CROSS_DOWN, STAY_BELOW])
def test_exit_sells_whole_long_position(closes: list[str]) -> None:
    intents = MaCrossoverStrategy(params()).propose(holding("AAA", "7"),
                                                    {"AAA": daily("AAA", closes)})
    assert [(i.side, i.quantity) for i in intents] == [(Side.SELL, D(7))]


def test_short_positions_are_never_touched() -> None:
    strategy = MaCrossoverStrategy(params())
    for closes in (CROSS_UP, CROSS_DOWN):
        assert strategy.propose(holding("AAA", "-3"), {"AAA": daily("AAA", closes)}) == []


def test_unconfigured_symbols_and_missing_data_are_ignored() -> None:
    strategy = MaCrossoverStrategy(params(symbols=("AAA", "BBB")))
    bars = {"ZZZ": daily("ZZZ", CROSS_UP)}
    assert strategy.propose(holding("ZZZ", "1"), bars) == []


# --- stop-loss -------------------------------------------------------------------
# Trend stays up (no trend exit), so only the stop can sell. Cost 100, stop 8 % -> 92.
RISING_TO = ["80", "85", "90"]


def _rising(last: str) -> dict[str, list[Bar]]:
    return {"AAA": daily("AAA", [*RISING_TO, last])}


@pytest.mark.parametrize(("last", "sells"), [("92", True), ("91", True), ("92.01", False)])
def test_stop_loss_at_eight_percent_below_cost(last: str, sells: bool) -> None:
    strategy = MaCrossoverStrategy(params())
    assert evaluate_closes("AAA", [D(c) for c in [*RISING_TO, last]], 2, 3,
                           "sma").signal in (Signal.ABOVE, Signal.CROSS_UP)
    intents = strategy.propose(holding("AAA", "7", avg_cost="100"), _rising(last))
    assert [(i.side, i.quantity) for i in intents] == ([(Side.SELL, D(7))] if sells else [])


def test_stop_price() -> None:
    strategy = MaCrossoverStrategy(params())
    assert strategy.stop_price(Position("AAA", D(1), D(1), D("100"))) == D("92")
    assert strategy.stop_price(Position("AAA", D(1), D(1), None)) is None
    assert strategy.stop_price(Position("AAA", D(-1), D(1), D("100"))) is None
    assert strategy.stop_price(None) is None


def test_stop_fires_even_without_enough_history_for_averages() -> None:
    intents = MaCrossoverStrategy(params()).propose(
        holding("AAA", "3", avg_cost="100"), {"AAA": daily("AAA", ["90"])})
    assert [(i.side, i.quantity) for i in intents] == [(Side.SELL, D(3))]


def test_unknown_cost_disables_stop_but_not_trend_exit() -> None:
    strategy = MaCrossoverStrategy(params())
    assert strategy.propose(holding("AAA", "3"), _rising("88")) == []  # far below any cost
    assert len(strategy.propose(holding("AAA", "3"), {"AAA": daily("AAA", CROSS_DOWN)})) == 1


def test_stop_never_touches_shorts() -> None:
    strategy = MaCrossoverStrategy(params())
    assert strategy.propose(holding("AAA", "-3", avg_cost="100"), _rising("88")) == []


def test_broker_avg_cost_reaches_portfolio(tmp_path: Path,
                                           capsys: pytest.CaptureFixture[str]) -> None:
    script = Script(positions=[("AAA", D(5), 100.0)],
                    daily_closes={"AAA": _closes([*RISING_TO, "91"])})
    run_strategy_signals(_signals_settings(tmp_path), 2, lambda s: make_client(script, s),
                         now=lambda: NOW)
    out = capsys.readouterr().out
    assert "stop 92.0000" in out and "SELL 5 AAA" in out


# --- completed bars ------------------------------------------------------------
def test_todays_bar_is_dropped_before_the_close() -> None:
    bars = daily("AAA", ["1", "2", "3"], last_day=date(2026, 12, 18))
    before_close = datetime(2026, 12, 18, 20, 0, tzinfo=UTC)   # 15:00 New York
    after_close = datetime(2026, 12, 18, 21, 30, tzinfo=UTC)   # 16:30 New York
    assert [b.close for b in completed_daily_bars(bars, before_close)] == [D(1), D(2)]
    assert [b.close for b in completed_daily_bars(bars, after_close)] == [D(1), D(2), D(3)]


def test_future_intraday_and_malformed_bars_are_dropped() -> None:
    now = datetime(2026, 12, 18, 23, 0, tzinfo=UTC)
    good = daily("AAA", ["1"], last_day=date(2026, 12, 17))
    junk = [Bar("AAA", "20261219", D(1), D(1), D(1), D(1), None),
            Bar("AAA", "1767225600", D(1), D(1), D(1), D(1), None,
                timestamp=datetime(2026, 1, 1, tzinfo=UTC)),
            Bar("AAA", "2026AB01", D(1), D(1), D(1), D(1), None),
            Bar("AAA", "20261340", D(1), D(1), D(1), D(1), None)]
    assert completed_daily_bars([*junk, *good], now) == good


def test_completed_bars_require_aware_time() -> None:
    with pytest.raises(ValueError):
        completed_daily_bars([], datetime(2026, 12, 18))  # noqa: DTZ001


# --- configuration -------------------------------------------------------------
def test_strategy_absent_by_default() -> None:
    settings = AppSettings(_env_file=None)  # type: ignore[call-arg]
    assert settings.strategy is None
    assert configured_strategies(settings) == ()


def test_strategy_from_env_file(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text('IBKR_TRADER_STRATEGY__SYMBOLS=["aaa","BBB"]\n'
                   "IBKR_TRADER_STRATEGY__FAST_PERIOD=2\nIBKR_TRADER_STRATEGY__SLOW_PERIOD=3\n"
                   "IBKR_TRADER_STRATEGY__AVERAGE=ema\n"
                   "IBKR_TRADER_STRATEGY__POSITION_NOTIONAL=100\n"
                   "IBKR_TRADER_STRATEGY__STOP_LOSS_PCT=8\n", encoding="utf-8")
    settings = AppSettings(_env_file=env)  # type: ignore[call-arg]
    assert settings.strategy is not None
    assert settings.strategy.symbols == ("AAA", "BBB")
    assert [s.strategy_id for s in configured_strategies(settings)] == ["ma_crossover"]


@pytest.mark.parametrize("overrides", [
    {"fast_period": 3, "slow_period": 3}, {"fast_period": 5, "slow_period": 3},
    {"symbols": ()}, {"symbols": ("AAA", "aaa")}, {"symbols": ("A A",)},
    {"average": "wma"}, {"position_notional": D(0)}, {"fast_period": 1},
    {"stop_loss_pct": D(0)}, {"stop_loss_pct": D(100)}, {"stop_loss_pct": D(-8)},
])
def test_invalid_strategy_settings(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        params(**overrides)


def test_partial_strategy_group_is_rejected() -> None:
    with pytest.raises(ValidationError):
        AppSettings(_env_file=None, strategy={"symbols": ["AAA"]})  # type: ignore[arg-type,call-arg]


def test_position_notional_must_fit_risk_limit(test_limits: RiskLimitsSettings) -> None:
    with pytest.raises(ValidationError, match="position_notional"):
        AppSettings(_env_file=None, risk=test_limits,  # type: ignore[call-arg]
                    strategy=params(position_notional=D("5000")))


def test_comma_list_in_env_is_a_redacted_config_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from ibkr_trader.app.main import main
    monkeypatch.setenv("IBKR_TRADER_STRATEGY__SYMBOLS", "AAA,BBB")
    assert main(["check"]) == 2
    assert "CONFIGURATION ERROR" in capsys.readouterr().err


def test_readiness_item_3_follows_configuration(tmp_path: Path) -> None:
    def status(settings: AppSettings) -> str:
        return {c.name: c.status.value for c in evaluate_readiness(settings).checks}["3 strategy"]
    base = AppSettings(_env_file=None, data_dir=tmp_path)  # type: ignore[call-arg]
    assert status(base) == "FAIL"
    assert status(base.model_copy(update={"strategy": params()})) == "OK"


# --- dry-run command -------------------------------------------------------------
def _closes(values: list[str]) -> list[tuple[str, float]]:
    return [(b.label, float(b.close)) for b in daily("X", values)]


NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def _signals_settings(tmp_path: Path, **strategy: object) -> AppSettings:
    return paper_settings().model_copy(
        update={"data_dir": tmp_path, "strategy": params(**strategy)})


def test_history_duration() -> None:
    assert history_duration(4) == "16 D"
    assert history_duration(200) == "300 D"
    assert history_duration(600) == "3 Y"


def test_signals_requires_paper_and_strategy(tmp_path: Path) -> None:
    safe = AppSettings(_env_file=None, data_dir=tmp_path)  # type: ignore[call-arg]
    assert run_strategy_signals(safe, 1) == EXIT_CONFIG_ERROR
    assert run_strategy_signals(paper_settings(), 1) == EXIT_CONFIG_ERROR


def test_signals_dry_run_proposes_but_never_submits(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = _signals_settings(tmp_path, symbols=("AAA", "BBB"))
    script = Script(positions=[("BBB", D(4), 10.0)],
                    daily_closes={"AAA": _closes(CROSS_UP), "BBB": _closes(CROSS_DOWN)})
    code = run_strategy_signals(settings, 2, lambda s: make_client(script, s), now=lambda: NOW)
    out = capsys.readouterr().out
    assert code == EXIT_OK
    assert "AAA      cross_up" in out and "BBB      cross_down" in out
    assert "BUY 83 AAA" in out and "SELL 4 BBB" in out
    assert "NOT submitted" in out
    assert "REJECTED" in out  # no risk limits configured: fail-closed
    assert any(c.startswith("reqHistoricalData AAA 16 D 1 day") for c in script.calls)
    assert not any("rder" in c for c in script.calls)  # no order call of any kind
    assert script.calls[-1] == "disconnect"
    assert AuditStore(audit_path(tmp_path)).count("strategy", "signals evaluated") == 1


def test_signals_risk_precheck_with_limits(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], test_limits: RiskLimitsSettings
) -> None:
    settings = _signals_settings(tmp_path).model_copy(update={"risk": test_limits})
    script = Script(daily_closes={"AAA": _closes(CROSS_UP)})
    run_strategy_signals(settings, 2, lambda s: make_client(script, s), now=lambda: NOW)
    assert "BUY 83 AAA MKT (ref 12.0)  risk: would pass" in capsys.readouterr().out


def test_signals_live_account_trips_kill_switch(tmp_path: Path) -> None:
    settings = _signals_settings(tmp_path)
    script = Script(accounts="U0000001")
    assert run_strategy_signals(settings, 1, lambda s: make_client(script, s)) == EXIT_SAFETY
    assert KillSwitch(tmp_path).is_tripped()


# --- primary exchange (non-US listings) -------------------------------------------
def test_symbol_at_exchange_entries(tmp_path: Path) -> None:
    p = params(symbols=["cspx@lseetf", "CNDX@LSEETF", "SPY"])
    assert p.symbols == ("CSPX", "CNDX", "SPY")
    assert p.primary_exchanges == {"CSPX": "LSEETF", "CNDX": "LSEETF"}
    assert p.instrument("CSPX").primary_exchange == "LSEETF"
    assert p.instrument("SPY").primary_exchange is None


@pytest.mark.parametrize("symbols", [["CSPX@"], ["CSPX@LSE ETF"], ["CSPX@LSEETF", "CSPX"]])
def test_invalid_exchange_entries(symbols: list[str]) -> None:
    with pytest.raises(ValidationError):
        params(symbols=symbols)


def test_exchange_for_unconfigured_symbol_is_rejected() -> None:
    with pytest.raises(ValidationError, match="not configured"):
        params(symbols=["AAA"], primary_exchanges={"ZZZ": "LSEETF"})


def test_exchange_from_env_reaches_requests_and_intents(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    env = tmp_path / ".env"
    env.write_text('IBKR_TRADER_STRATEGY__SYMBOLS=["CSPX@LSEETF"]\n'
                   "IBKR_TRADER_STRATEGY__FAST_PERIOD=2\nIBKR_TRADER_STRATEGY__SLOW_PERIOD=3\n"
                   "IBKR_TRADER_STRATEGY__AVERAGE=sma\n"
                   "IBKR_TRADER_STRATEGY__POSITION_NOTIONAL=1000\n"
                   "IBKR_TRADER_STRATEGY__STOP_LOSS_PCT=8\n", encoding="utf-8")
    loaded = AppSettings(_env_file=env)  # type: ignore[call-arg]
    assert loaded.strategy is not None
    settings = paper_settings().model_copy(update={"data_dir": tmp_path,
                                                   "strategy": loaded.strategy})
    seen: list[object] = []
    script = Script(daily_closes={"CSPX": _closes(CROSS_UP)})

    def factory(s: AppSettings):  # type: ignore[no-untyped-def]
        client = make_client(script, s)
        original = client._contract_factory

        def spy(instrument):  # type: ignore[no-untyped-def]
            seen.append(instrument)
            return original(instrument)
        client._contract_factory = spy
        return client

    assert run_strategy_signals(settings, 2, factory, now=lambda: NOW) == EXIT_OK
    assert [getattr(i, "primary_exchange", None) for i in seen] == ["LSEETF"]
    intents = MaCrossoverStrategy(loaded.strategy).propose(
        PortfolioSnapshot.empty(), {"CSPX": daily("CSPX", CROSS_UP)})
    assert intents[0].instrument.primary_exchange == "LSEETF"
