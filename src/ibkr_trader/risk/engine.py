"""Independent, fail-closed Risk Engine.

The Risk Engine is the ONLY component that can create an `ApprovedOrder`.
It evaluates an `OrderIntent` against hard limits supplied by the owner.

Fail-closed rules:
* No limits configured  -> every intent is rejected.
* Kill switch tripped   -> every intent is rejected.
* Any check that cannot be evaluated -> rejected.

Risk-reducing orders (that shrink an existing position toward zero without
flipping it) bypass the daily-loss, exposure and order-count checks so that
positions can always be reduced. They are still blocked by the kill switch:
flattening under a tripped kill switch is a manual, supervised action.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from ibkr_trader.core.config import RiskLimitsSettings
from ibkr_trader.core.models import OrderIntent, PortfolioSnapshot, utc_now
from ibkr_trader.risk.kill_switch import KillSwitch

logger = logging.getLogger(__name__)

# Capability token: only this module holds it, so `ApprovedOrder(...)` built
# anywhere else fails at construction. Python cannot make this unforgeable;
# combined with the import-boundary tests it turns a bypass into a deliberate,
# reviewable act rather than an accident.
_ISSUER = object()


@dataclass(frozen=True, slots=True)
class RiskContext:
    portfolio: PortfolioSnapshot
    pnl_today: Decimal
    """Net P&L for the current trading day (realized + unrealized), in USD."""
    orders_today: int


@dataclass(frozen=True, slots=True)
class RiskDecision:
    approved: bool
    reasons: tuple[str, ...]
    intent: OrderIntent
    decision_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    evaluated_at: datetime = field(default_factory=utc_now)


@dataclass(frozen=True, slots=True)
class ApprovedOrder:
    """An intent that passed the Risk Engine. Cannot be constructed elsewhere."""

    intent: OrderIntent
    decision_id: str
    _issuer: object = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._issuer is not _ISSUER:
            raise PermissionError("ApprovedOrder can only be issued by the RiskEngine")


class RiskEngine:
    def __init__(self, limits: RiskLimitsSettings | None, kill_switch: KillSwitch) -> None:
        self._limits = limits
        self._kill_switch = kill_switch

    @property
    def limits_configured(self) -> bool:
        return self._limits is not None

    def evaluate(self, intent: OrderIntent, context: RiskContext) -> RiskDecision:
        try:
            reasons = self._violations(intent, context)
        except Exception:  # fail closed on any evaluation error
            logger.exception("risk evaluation error; rejecting")
            reasons = ["risk evaluation error"]
        decision = RiskDecision(approved=not reasons, reasons=tuple(reasons), intent=intent)
        logger.info(
            "risk decision",
            extra={
                "decision_id": decision.decision_id,
                "intent_id": intent.intent_id,
                "symbol": intent.instrument.symbol,
                "approved": decision.approved,
                "reasons": list(decision.reasons),
            },
        )
        return decision

    def issue(self, decision: RiskDecision) -> ApprovedOrder:
        """Convert an approved decision into an executable order token."""
        if not decision.approved:
            raise PermissionError("cannot issue an order for a rejected decision")
        return ApprovedOrder(intent=decision.intent, decision_id=decision.decision_id,
                             _issuer=_ISSUER)

    def _violations(self, intent: OrderIntent, ctx: RiskContext) -> list[str]:
        if self._kill_switch.is_tripped():
            return ["kill switch is tripped"]
        limits = self._limits
        if limits is None:
            return ["risk limits are not configured"]

        reasons: list[str] = []
        symbol = intent.instrument.symbol
        current = ctx.portfolio.position(symbol)
        current_qty = current.quantity if current else Decimal(0)
        current_notional = current.notional if current else Decimal(0)
        resulting_qty = current_qty + intent.signed_quantity
        price = intent.risk_price

        reduces_risk = (
            current_qty != 0
            and abs(resulting_qty) < abs(current_qty)
            and (resulting_qty == 0 or (resulting_qty > 0) == (current_qty > 0))
        )

        if resulting_qty < 0 and not limits.allow_short_selling:
            reasons.append("short selling is not allowed")

        if reduces_risk:
            return reasons

        order_notional = intent.quantity * price
        if order_notional > limits.max_order_notional:
            reasons.append("order notional exceeds max_order_notional")

        resulting_position_notional = abs(resulting_qty) * price
        if resulting_position_notional > limits.max_position_notional:
            reasons.append("resulting position exceeds max_position_notional")

        gross_after = (
            ctx.portfolio.gross_exposure - current_notional + resulting_position_notional
        )
        if gross_after > limits.max_gross_exposure:
            reasons.append("resulting gross exposure exceeds max_gross_exposure")

        if ctx.pnl_today <= -limits.max_daily_loss:
            reasons.append("daily loss limit reached")

        if ctx.orders_today >= limits.max_orders_per_day:
            reasons.append("max_orders_per_day reached")

        return reasons
