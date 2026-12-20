"""Registry of strategies approved to run. Empty until a strategy is implemented.

Proprietary strategies belong in a private package; they register here at
startup. The LIVE readiness gate requires at least one registered strategy.
"""

from __future__ import annotations

from ibkr_trader.strategies.base import Strategy

_REGISTERED: list[Strategy] = []


def register(strategy: Strategy) -> None:
    if any(s.strategy_id == strategy.strategy_id for s in _REGISTERED):
        raise ValueError(f"strategy {strategy.strategy_id!r} already registered")
    _REGISTERED.append(strategy)


def registered() -> tuple[Strategy, ...]:
    return tuple(_REGISTERED)
