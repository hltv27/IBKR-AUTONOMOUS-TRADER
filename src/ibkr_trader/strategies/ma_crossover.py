"""Moving-average crossover, long-only, on completed daily bars (swing horizon).

Rules (generic textbook trend-following; every number comes from the owner's
configuration, none is built in):

* Entry: on the latest completed daily bar the fast average crosses ABOVE the
  slow one (fast <= slow on the previous bar, fast > slow now) and the account
  holds no position in the symbol -> BUY ``floor(position_notional / close)``.
* Exit: the fast average is BELOW the slow one (a fresh cross or an exit missed
  while the system was off) and the account is long -> SELL the whole position.
* Stop-loss: the latest completed close is at or below the broker's average cost
  minus ``stop_loss_pct`` and the account is long -> SELL the whole position.
  Evaluated on daily closes only: an intraday drop or an opening gap can exit
  well below the stop level. A resting broker-side stop order is required before
  LIVE (Phase 3); this rule is the strategy-side backstop. Without a known
  average cost the stop cannot be evaluated (reported, not guessed).
* After any exit, re-entry needs a new upward cross.
* Entries need a fresh cross: a system started mid-trend does not chase it.
* Short positions are never opened and never touched by this strategy.

Proposals are market orders with the last completed close as reference price.
They carry no authority: the Risk Engine decides, and this build cannot submit.

Known limitation: the strategy treats ANY long position in a configured symbol
as its own. Configure only symbols that you do not hold for other reasons.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import ROUND_FLOOR, Decimal
from enum import StrEnum
from typing import Literal
from zoneinfo import ZoneInfo

from ibkr_trader.core.config import MaCrossoverSettings
from ibkr_trader.core.models import (
    Bar,
    Horizon,
    Instrument,
    OrderIntent,
    OrderType,
    PortfolioSnapshot,
    Position,
    Side,
)

STRATEGY_ID = "ma_crossover"
NEW_YORK = ZoneInfo("America/New_York")
#: A daily bar dated today counts as complete only after this New York time.
#: Regular close is 16:00 ET; the margin covers late prints. Early-close days
#: are treated conservatively (the bar is used from this time onwards).
DAILY_BAR_FINAL_AFTER = time(16, 15)

Average = Literal["sma", "ema"]


class Signal(StrEnum):
    CROSS_UP = "cross_up"
    CROSS_DOWN = "cross_down"
    ABOVE = "above"
    BELOW = "below"
    INSUFFICIENT_DATA = "insufficient_data"


@dataclass(frozen=True, slots=True)
class SymbolEvaluation:
    symbol: str
    signal: Signal
    bars_used: int
    last_close: Decimal | None
    fast: Decimal | None
    slow: Decimal | None


def bar_date(bar: Bar) -> date | None:
    """Daily bars carry a ``YYYYMMDD`` label. Anything else is not a daily bar."""
    if bar.timestamp is not None or len(bar.label) != 8 or not bar.label.isdigit():
        return None
    try:
        return datetime.strptime(bar.label, "%Y%m%d").date()  # noqa: DTZ007 (date only)
    except ValueError:
        return None


def completed_daily_bars(bars: Sequence[Bar], now: datetime) -> list[Bar]:
    """Keep only finished daily bars, oldest first, one per date.

    A bar dated today (New York) is kept only after ``DAILY_BAR_FINAL_AFTER``;
    a bar dated in the future, or without a valid date label, is dropped.
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    local = now.astimezone(NEW_YORK)
    today = local.date()
    by_date: dict[date, Bar] = {}
    for bar in bars:
        day = bar_date(bar)
        if day is None or day > today:
            continue
        if day == today and local.time() < DAILY_BAR_FINAL_AFTER:
            continue
        by_date[day] = bar
    return [by_date[d] for d in sorted(by_date)]


def moving_averages(closes: Sequence[Decimal], period: int, kind: Average) -> list[Decimal]:
    """Average for every bar from index ``period - 1`` onwards.

    SMA: arithmetic mean of the last ``period`` closes. EMA: seeded with the SMA
    of the first ``period`` closes, then ``alpha = 2 / (period + 1)``.
    """
    if period < 1:
        raise ValueError("period must be >= 1")
    if len(closes) < period:
        return []
    n = Decimal(period)
    first = sum(closes[:period], Decimal(0)) / n
    values = [first]
    if kind == "sma":
        window = first * n
        for i in range(period, len(closes)):
            window += closes[i] - closes[i - period]
            values.append(window / n)
        return values
    alpha = Decimal(2) / (n + 1)
    current = first
    for price in closes[period:]:
        current = alpha * price + (1 - alpha) * current
        values.append(current)
    return values


def evaluate_closes(
    symbol: str, closes: Sequence[Decimal], fast_period: int, slow_period: int, kind: Average
) -> SymbolEvaluation:
    if len(closes) < slow_period + 1:
        return SymbolEvaluation(symbol, Signal.INSUFFICIENT_DATA, len(closes),
                                closes[-1] if closes else None, None, None)
    fast = moving_averages(closes, fast_period, kind)
    slow = moving_averages(closes, slow_period, kind)
    # Align: both lists end on the latest bar.
    fast_now, fast_prev = fast[-1], fast[-2]
    slow_now, slow_prev = slow[-1], slow[-2]
    if fast_prev <= slow_prev and fast_now > slow_now:
        signal = Signal.CROSS_UP
    elif fast_prev >= slow_prev and fast_now < slow_now:
        signal = Signal.CROSS_DOWN
    elif fast_now > slow_now:
        signal = Signal.ABOVE
    else:
        signal = Signal.BELOW  # equal averages count as "not above": no entry, exit if long
    return SymbolEvaluation(symbol, signal, len(closes), closes[-1], fast_now, slow_now)


class MaCrossoverStrategy:
    strategy_id = STRATEGY_ID
    horizon = Horizon.SWING

    def __init__(self, params: MaCrossoverSettings) -> None:
        self.params = params

    @property
    def symbols(self) -> tuple[str, ...]:
        return self.params.symbols

    @property
    def history_bars_needed(self) -> int:
        """Completed daily bars to request. EMA gets extra history to converge."""
        base = self.params.slow_period + 1
        return base * 3 if self.params.average == "ema" else base

    def evaluate(self, bars: Mapping[str, Sequence[Bar]]) -> list[SymbolEvaluation]:
        p = self.params
        return [
            evaluate_closes(s, [b.close for b in bars.get(s, ())], p.fast_period,
                            p.slow_period, p.average)
            for s in p.symbols
        ]

    def stop_price(self, position: Position | None) -> Decimal | None:
        """Stop level for a long position, or None (flat, short or cost unknown)."""
        if position is None or position.quantity <= 0 or position.avg_cost is None:
            return None
        return position.avg_cost * (1 - self.params.stop_loss_pct / 100)

    def propose(
        self, portfolio: PortfolioSnapshot, bars: Mapping[str, Sequence[Bar]]
    ) -> list[OrderIntent]:
        intents: list[OrderIntent] = []
        for ev in self.evaluate(bars):
            if ev.last_close is None:
                continue
            position = portfolio.position(ev.symbol)
            held = position.quantity if position is not None else Decimal(0)
            if held > 0:
                stop = self.stop_price(position)
                stop_hit = stop is not None and ev.last_close <= stop
                trend_exit = ev.signal in (Signal.CROSS_DOWN, Signal.BELOW)
                if stop_hit or trend_exit:
                    intents.append(self._intent(ev, Side.SELL, held))
            elif held == 0 and ev.signal is Signal.CROSS_UP:
                quantity = (self.params.position_notional / ev.last_close).to_integral_value(
                    rounding=ROUND_FLOOR)
                if quantity >= 1:
                    intents.append(self._intent(ev, Side.BUY, quantity))
        return intents

    def _intent(self, ev: SymbolEvaluation, side: Side, quantity: Decimal) -> OrderIntent:
        assert ev.last_close is not None  # noqa: S101 (checked by caller)
        return OrderIntent(
            instrument=Instrument(ev.symbol), side=side, quantity=quantity,
            order_type=OrderType.MARKET, reference_price=ev.last_close,
            strategy_id=self.strategy_id, horizon=self.horizon,
        )
