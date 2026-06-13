"""
Market Microstructure helpers.

Spread dynamics, market impact, VWAP slippage, and
initial order-book seeding around a reference price.
"""
from __future__ import annotations

import random
from typing import Optional

from market.order import Order, OrderType, Side


class SpreadModel:
    """
    Computes current bid-ask spread multiplier based on event phase.

    Pre-event:   normal spread (1×)
    Event window: spread widens up to event_multiplier× immediately,
                  then mean-reverts over revert_ticks ticks.
    """

    def __init__(
        self,
        normal_spread_bps: float = 5.0,
        event_multiplier: float = 12.0,
        revert_ticks: int = 150,
    ):
        self._normal_bps = normal_spread_bps
        self._event_mult = event_multiplier
        self._revert_ticks = revert_ticks
        self._event_tick: Optional[int] = None

    def on_event(self, tick: int):
        """Call when the biotech event fires."""
        self._event_tick = tick

    def current_spread(self, price: float, tick: int) -> float:
        """Returns current dollar spread."""
        bps = self._normal_bps
        if self._event_tick is not None:
            elapsed = tick - self._event_tick
            if elapsed < self._revert_ticks:
                # Exponential decay back to normal
                decay = (elapsed / self._revert_ticks) ** 2
                mult = self._event_mult * (1 - decay) + 1.0 * decay
                bps = self._normal_bps * mult
        return price * bps / 10_000


class MarketImpactModel:
    """
    Square-root market impact model.

    Impact(bps) = η × √(order_size / ADTV)

    η is calibrated to NASDAQ biotech typical values.
    Slippage is applied as an adverse price shift for the aggressor.
    """

    def __init__(self, eta: float = 0.10, adtv: int = 5_000_000):
        self._eta = eta
        self._adtv = adtv

    def slippage(self, order_size: int, price: float, side: Side) -> float:
        """Returns slippage in dollars (adverse direction)."""
        participation = order_size / max(self._adtv, 1)
        impact_bps = self._eta * (participation ** 0.5) * 10_000
        impact_dollars = price * impact_bps / 10_000
        return impact_dollars if side == Side.BUY else -impact_dollars


def seed_order_book(
    engine,
    reference_price: float,
    spread_dollars: float,
    depth_levels: int = 10,
    size_per_level: int = 1000,
    agent_id: str = "seed",
    tick: int = 0,
):
    """
    Populate the book with resting limit orders around reference_price.
    Called at the start of each simulation run.
    """
    half = spread_dollars / 2.0
    tick_size = 0.01

    for i in range(1, depth_levels + 1):
        # Bids: below mid
        bid_price = round(reference_price - half - (i - 1) * tick_size, 2)
        # Size decreases with depth (realistic shape)
        size = int(size_per_level * (1.0 / (1 + i * 0.3)))
        bid_order = Order(
            agent_id=agent_id, agent_type="seed",
            side=Side.BUY, order_type=OrderType.LIMIT,
            size=size, price=bid_price, tick=tick,
        )
        engine.process(bid_order)

        # Asks: above mid
        ask_price = round(reference_price + half + (i - 1) * tick_size, 2)
        ask_order = Order(
            agent_id=agent_id, agent_type="seed",
            side=Side.SELL, order_type=OrderType.LIMIT,
            size=size, price=ask_price, tick=tick,
        )
        engine.process(ask_order)
