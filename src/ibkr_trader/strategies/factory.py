"""Build the strategies the owner configured. No configuration, no strategy."""

from __future__ import annotations

from ibkr_trader.core.config import AppSettings
from ibkr_trader.strategies.base import Strategy
from ibkr_trader.strategies.ma_crossover import MaCrossoverStrategy
from ibkr_trader.strategies.registry import registered


def configured_strategies(settings: AppSettings) -> tuple[Strategy, ...]:
    built: list[Strategy] = []
    if settings.strategy is not None:
        built.append(MaCrossoverStrategy(settings.strategy))
    return (*built, *registered())
