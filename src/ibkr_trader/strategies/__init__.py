"""Strategies: intraday, swing and long-term signal generation.

Strategies only PROPOSE trades as `core.models.OrderIntent`. They must not
import `execution` or `broker` (enforced by tests/test_architecture.py).
Implemented: `ma_crossover` (generic, owner-parameterised; see ma_crossover.py).
"""
