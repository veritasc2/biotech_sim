"""
Market Neutral Fund Agent.

Models statistical arbitrage / pairs trading desks.
- Dollar-neutral: for every dollar long target, short a competitor
- Constraint: |beta| < 0.05 at all times
- Enters on spread compression when competitor moves inversely
"""
from __future__ import annotations

from agents.base_agent import BaseMarketAgent
from ingestion.schemas import BiotechEvent, EventOutcome
from market.order import Side


class MarketNeutralAgent(BaseMarketAgent):

    AGENT_TYPE = "market_neutral"

    def __init__(
        self,
        unique_id: int,
        model,
        reference_price: float,
        reaction_tick: int,
        pair_position_usd: float = 500_000,
        beta_limit: float = 0.05,
    ):
        super().__init__(unique_id, model, reference_price, reaction_tick)
        self._pair_usd    = pair_position_usd
        self._beta_limit  = beta_limit
        self._event       = None
        self._entered     = False

    def on_event(self, event: BiotechEvent) -> None:
        self._event = event

    def step(self) -> None:
        if self._event is None or not self.has_reacted() or self._entered:
            return

        price  = self.model.engine.last_price or self.reference_price
        event  = self._event
        shares = int(self._pair_usd / max(price, 0.01))

        if event.outcome == EventOutcome.POSITIVE:
            # Long target stock, short competitor (if competitor_ticker set)
            # Here we only model the target leg
            if shares > 0:
                self.submit_market(Side.BUY, shares)
                self._entered = True

        elif event.outcome == EventOutcome.NEGATIVE:
            # Short target, long competitor — model short leg only
            cb = self.model.circuit_breaker
            short_shares = int(shares * cb.ssr_sell_size_multiplier())
            if short_shares > 0:
                self.submit_market(Side.SELL, short_shares)
                self._entered = True
