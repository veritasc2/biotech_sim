"""
Pod Shop Agent.

Models Citadel / Millennium / Point72 style multi-manager platform.
Each PodShopAgent represents ONE pod within a shop.
- Hard daily PnL stop-loss
- Independent positioning from other pods
- Short bias pre-event in crowded names (configurable)
- Stop-loss covering creates cascade buying in positive surprise scenarios
"""
from __future__ import annotations

import random

from agents.base_agent import BaseMarketAgent
from ingestion.schemas import BiotechEvent, EventOutcome, SurpriseLevel
from market.order import Side


class PodAgent(BaseMarketAgent):

    AGENT_TYPE = "pod_shop"

    def __init__(
        self,
        unique_id: int,
        model,
        reference_price: float,
        reaction_tick: int,
        aum: float,
        daily_pnl_stop_pct: float = 0.015,
        max_position_pct_adtv: float = 0.05,
        adtv: int = 5_000_000,
        initial_short_fraction: float = 0.0,   # 0 = no pre-event short
        leverage_max: float = 2.0,
    ):
        super().__init__(unique_id, model, reference_price, reaction_tick)
        self._aum               = aum
        self._daily_stop        = daily_pnl_stop_pct * aum
        self._max_position      = int(adtv * max_position_pct_adtv)
        self._leverage_max      = leverage_max
        self._stop_triggered    = False
        self._event_processed   = False

        # Pre-event positioning (some pods are short into the event)
        if initial_short_fraction > 0:
            pre_short = int(self._max_position * initial_short_fraction)
            self.position = -pre_short
            self.cash     = pre_short * reference_price

    def on_event(self, event: BiotechEvent) -> None:
        self._event_processed = True
        self._pending_event   = event

    def step(self) -> None:
        if not self.has_reacted():
            return

        # Check daily PnL stop first
        if not self._stop_triggered and self.total_pnl <= -self._daily_stop:
            self._trigger_stop()
            return

        if self._stop_triggered:
            return

        # Process event on first eligible tick
        if self._event_processed:
            self._react_to_event(self._pending_event)
            self._event_processed = False

    def _react_to_event(self, event: BiotechEvent) -> None:
        score = event.surprise_score or 0.0
        outcome = event.outcome

        if outcome == EventOutcome.POSITIVE:
            # Cover any shorts first
            if self.position < 0:
                self.submit_market(Side.BUY, abs(self.position))
            # Add long if strong beat
            if event.surprise_level in (SurpriseLevel.STRONG_BEAT, SurpriseLevel.BEAT):
                buy_size = min(
                    int(self._max_position * min(score / 3.0, 1.0)),
                    self._max_position - max(self.position, 0),
                )
                if buy_size > 0:
                    price = (self.model.engine.last_price or self.reference_price) * 1.002
                    self.submit_limit(Side.BUY, buy_size, price)

        elif outcome == EventOutcome.NEGATIVE:
            # Close any longs
            if self.position > 0:
                self.submit_market(Side.SELL, self.position)
            # Short on strong miss
            if event.surprise_level in (SurpriseLevel.STRONG_MISS, SurpriseLevel.MISS):
                cb = self.model.circuit_breaker
                short_size = int(self._max_position * min(abs(score) / 3.0, 1.0))
                short_size = int(short_size * cb.ssr_sell_size_multiplier())
                if short_size > 0 and abs(self.position) < self._max_position:
                    price = (self.model.engine.last_price or self.reference_price) * 0.998
                    self.submit_limit(Side.SELL, short_size, price)

    def _trigger_stop(self) -> None:
        """Hard stop: immediately flatten position."""
        self._stop_triggered = True
        if self.position > 0:
            self.submit_market(Side.SELL, self.position)
        elif self.position < 0:
            self.submit_market(Side.BUY, abs(self.position))
