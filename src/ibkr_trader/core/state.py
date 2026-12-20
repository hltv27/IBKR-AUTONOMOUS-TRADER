"""Process-wide status snapshot, used by the self-check and (later) the dashboard."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from ibkr_trader.core.models import utc_now
from ibkr_trader.core.modes import TradingMode


@dataclass(frozen=True, slots=True)
class SystemStatus:
    mode: TradingMode
    kill_switch_tripped: bool
    risk_limits_configured: bool
    order_submission_enabled: bool
    broker_connected: bool
    started_at: datetime = field(default_factory=utc_now)
