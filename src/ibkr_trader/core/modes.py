"""Operating modes."""

from enum import StrEnum


class TradingMode(StrEnum):
    """System operating mode. The default is always SAFE."""

    SAFE = "safe"
    """No broker connection and no orders. Used for development and self-checks."""

    PAPER = "paper"
    """Connection to an IBKR paper account is permitted (Phase 2+)."""

    LIVE = "live"
    """Real-money trading. Rejected by this build (see `core.safety`)."""
