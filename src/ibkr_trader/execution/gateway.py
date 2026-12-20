"""Execution gateway interface and the only implementation in Phase 1."""

from __future__ import annotations

import logging
from typing import Protocol

from ibkr_trader.core.errors import OrderSubmissionDisabledError
from ibkr_trader.core.safety import ORDER_SUBMISSION_AVAILABLE_IN_THIS_BUILD
from ibkr_trader.risk.engine import ApprovedOrder

logger = logging.getLogger(__name__)


class ExecutionGateway(Protocol):
    def submit(self, order: ApprovedOrder) -> str:
        """Submit an approved order; return a broker order reference."""
        ...


class DisabledExecutionGateway:
    """Refuses every submission. The default and only gateway in Phase 1."""

    def submit(self, order: ApprovedOrder) -> str:
        if not isinstance(order, ApprovedOrder):
            raise TypeError("execution accepts only ApprovedOrder issued by the RiskEngine")
        logger.warning(
            "order submission refused: disabled in this build",
            extra={"decision_id": order.decision_id, "symbol": order.intent.instrument.symbol},
        )
        # Unconditional: this class never submits, whatever the build flag says.
        raise OrderSubmissionDisabledError(
            "order submission is disabled "
            f"(ORDER_SUBMISSION_AVAILABLE_IN_THIS_BUILD={ORDER_SUBMISSION_AVAILABLE_IN_THIS_BUILD})"
        )
