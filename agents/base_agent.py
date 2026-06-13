"""
Base Mesa Agent for all biotech market participants.

All 9 agent archetypes inherit from this. Provides:
  - Position tracking (shares held, cash)
  - PnL computation against reference price
  - Order submission helper
  - Abstract step() method (Mesa scheduler calls this each tick)
"""
from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from typing import Optional

import mesa

from market.order import Order, OrderType, Side
from ingestion.schemas import BiotechEvent


class BaseMarketAgent(mesa.Agent, ABC):

    AGENT_TYPE: str = "base"

    def __init__(
        self,
        unique_id: int,
        model: "mesa.Model",
        reference_price: float,
        reaction_tick: int = 0,
    ):
        super().__init__(unique_id, model)
        self.reference_price = reference_price
        self.reaction_tick   = reaction_tick   # tick at which this agent reacts to event

        # Position state
        self.position: int        = 0          # shares (negative = short)
        self.cash: float          = 0.0
        self.realized_pnl: float  = 0.0
        self.fills: list          = []

        # Risk state
        self.active_orders: list[Order] = []
        self._agent_uid = f"{self.AGENT_TYPE}_{unique_id}"

    # ─── Abstract interface ───────────────────────────────────────────────────

    @abstractmethod
    def on_event(self, event: BiotechEvent) -> None:
        """Called when the biotech event fires. Sets internal state."""
        ...

    @abstractmethod
    def step(self) -> None:
        """Mesa scheduler calls this each tick."""
        ...

    # ─── Helpers ─────────────────────────────────────────────────────────────

    def submit_limit(self, side: Side, size: int, price: float) -> Optional[Order]:
        if size <= 0:
            return None
        order = Order(
            agent_id=self._agent_uid,
            agent_type=self.AGENT_TYPE,
            side=side,
            order_type=OrderType.LIMIT,
            size=size,
            price=round(price, 2),
            tick=self.model.tick,
        )
        self.active_orders.append(order)
        fills = self.model.engine.process(order)
        self._process_fills(fills)
        return order

    def submit_market(self, side: Side, size: int) -> Optional[Order]:
        if size <= 0:
            return None
        order = Order(
            agent_id=self._agent_uid,
            agent_type=self.AGENT_TYPE,
            side=side,
            order_type=OrderType.MARKET,
            size=size,
            price=None,
            tick=self.model.tick,
        )
        self.active_orders.append(order)
        fills = self.model.engine.process(order)
        self._process_fills(fills)
        return order

    def _process_fills(self, fills):
        for fill in fills:
            if fill.agent_id != self._agent_uid:
                continue
            self.fills.append(fill)
            if fill.side == Side.BUY:
                self.position += fill.fill_size
                self.cash     -= fill.fill_price * fill.fill_size
            else:
                self.position -= fill.fill_size
                self.cash     += fill.fill_price * fill.fill_size

    @property
    def unrealized_pnl(self) -> float:
        price = self.model.engine.last_price or self.reference_price
        return self.position * (price - self.reference_price) + self.cash

    @property
    def total_pnl(self) -> float:
        return self.unrealized_pnl + self.realized_pnl

    def has_reacted(self) -> bool:
        return self.model.tick >= self.reaction_tick
