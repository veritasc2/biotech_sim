"""
Quant / Stat-Arb Fund Agent.

Models D.E. Shaw / Two Sigma systematic style.
- Flat before binary event (avoids unquantifiable risk)
- Activates trend-following signal once price move exceeds threshold
- Factor-based position sizing
"""
from __future__ import annotations

from agents.base_agent import BaseMarketAgent
from ingestion.schemas import BiotechEvent, EventOutcome
from market.order import Side


class QuantFundAgent(BaseMarketAgent):

    AGENT_TYPE = "quant_fund"

    def __init__(
        self,
        unique_id: int,
        model,
        reference_price: float,
        reaction_tick: int,
        adtv: int = 5_000_000,
        max_position_pct_adtv: float = 0.03,
        trend_threshold_pct: float = 0.02,
    ):
        super().__init__(unique_id, model, reference_price, reaction_tick)
        self._max_pos      = int(adtv * max_position_pct_adtv)
        self._threshold    = trend_threshold_pct
        self._event        = None
        self._positioned   = False

    def on_event(self, event: BiotechEvent) -> None:
        self._event = event

    def step(self) -> None:
        if self._event is None or not self.has_reacted():
            return

        price = self.model.engine.last_price or self.reference_price
        move  = (price - self.reference_price) / self.reference_price

        # Enter once trend signal exceeds threshold
        if not self._positioned:
            if move >= self._threshold and self._event.outcome == EventOutcome.POSITIVE:
                size = min(self._max_pos, self._max_pos - self.position)
                if size > 0:
                    self.submit_market(Side.BUY, size)
                    self._positioned = True

            elif move <= -self._threshold and self._event.outcome == EventOutcome.NEGATIVE:
                size = min(self._max_pos, self._max_pos + self.position)
                cb   = self.model.circuit_breaker
                size = int(size * cb.ssr_sell_size_multiplier())
                if size > 0:
                    self.submit_market(Side.SELL, size)
                    self._positioned = True
        else:
            # Simple exit: reverse when momentum fades (move halves from peak)
            # In a real system this would be a factor model signal
            if self.position > 0 and move < self._threshold * 0.5:
                self.submit_market(Side.SELL, self.position)
                self._positioned = False
            elif self.position < 0 and move > -self._threshold * 0.5:
                self.submit_market(Side.BUY, abs(self.position))
                self._positioned = False
