"""
Market Maker Agent.

Models Virtu / Citadel Securities / Jane Street style continuous quoting.
- Quotes bid and ask around mid-price, capturing spread
- Widens spread aggressively at event time
- Maintains hard delta inventory limit
- Sub-millisecond reaction (reaction_tick = 0)
"""
from __future__ import annotations

import random

from agents.base_agent import BaseMarketAgent
from ingestion.schemas import BiotechEvent, SurpriseLevel
from market.microstructure import SpreadModel
from market.order import Side


class MarketMakerAgent(BaseMarketAgent):

    AGENT_TYPE = "market_maker"

    def __init__(
        self,
        unique_id: int,
        model,
        reference_price: float,
        normal_spread_bps: float = 5.0,
        event_spread_multiplier: float = 12.0,
        inventory_limit: int = 50_000,
        quote_size: int = 500,
        delta_limit: float = 0.05,
    ):
        super().__init__(unique_id, model, reference_price, reaction_tick=0)
        self._spread_model   = SpreadModel(normal_spread_bps, event_spread_multiplier)
        self._inventory_limit = inventory_limit
        self._quote_size      = quote_size
        self._delta_limit     = delta_limit
        self._event_fired     = False
        self._quote_skew      = 0.0     # positive = skew asks up (inventory long)

    def on_event(self, event: BiotechEvent) -> None:
        self._event_fired = True
        self._spread_model.on_event(self.model.tick)
        # Adjust quote skew based on direction — MM leans against the move
        if event.surprise_score:
            self._quote_skew = -event.surprise_score * 0.005 * self.reference_price

    def step(self) -> None:
        if not self.has_reacted():
            return

        price = self.model.engine.last_price or self.reference_price
        spread = self._spread_model.current_spread(price, self.model.tick)

        # Cancel stale quotes (simple: we re-quote every tick)
        for order in self.active_orders:
            if not order.is_done:
                self.model.engine.cancel(order.order_id)
        self.active_orders.clear()

        # Inventory skew: if long, lower bid / raise ask to lean flat
        inv_skew = (self.position / max(self._inventory_limit, 1)) * spread * 0.5

        half = spread / 2.0
        bid_price = price - half - inv_skew + self._quote_skew
        ask_price = price + half - inv_skew + self._quote_skew

        # Don't quote if inventory is at limit
        quote_size = self._quote_size
        if abs(self.position) >= self._inventory_limit * 0.9:
            # Lean heavily to reduce inventory; only quote one side
            if self.position > 0:
                self.submit_limit(Side.SELL, quote_size * 3, ask_price)
            else:
                self.submit_limit(Side.BUY,  quote_size * 3, bid_price)
            return

        self.submit_limit(Side.BUY,  quote_size, round(bid_price, 2))
        self.submit_limit(Side.SELL, quote_size, round(ask_price, 2))
