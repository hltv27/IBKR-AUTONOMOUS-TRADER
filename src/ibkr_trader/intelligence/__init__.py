"""Intelligence: market context, news and optional LLM integration.

Advisory only. Output is `MarketContext`, consumed by strategies. This package
must not import `execution`, `broker` or `risk` internals, and no model output
can create or approve orders (enforced by tests/test_architecture.py).
"""
