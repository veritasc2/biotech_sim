"""
Retail Investor Agent.

Models Robinhood / Reddit WallStreetBets style momentum chaser.
- Reacts 30–300 seconds after institutional flow
- FOMO amplification: larger buy as price keeps rising
- OTM call buyer (modeled as additional buy pressure from gamma cascade)
- No shorting; no stop-loss discipline
"""
from __future__ import annotations

import random

from agents.base_agent import BaseMarketAgent
from ingestion.schemas import BiotechEvent, EventOutcome, SurpriseLevel
from market.order import Side


class RetailAgent(BaseMarketAgent):

    AGENT_TYPE = "retail"

    def __init__(
        self,
        unique_id: int,
        model,
        reference_price: float,
        reaction_tick: int,
        position_size_usd: float,
        fomo_multiplier: float = 1.8,
        buys_otm_calls: bool = False,  # drives extra gamma demand if True
    ):
        super().__init__(unique_id, model, reference_price, reaction_tick)
        self._position_usd    = position_size_usd
        self._fomo_mult       = fomo_multiplier
        self._buys_calls      = buys_otm_calls
        self._event           = None
        self._has_traded      = False

    def on_event(self, event: BiotechEvent) -> None:
        self._event = event

    def step(self) -> None:
        if self._has_traded or self._event is None:
            return
        if not self.has_reacted():
            return

        event = self._event
        price = self.model.engine.last_price or self.reference_price

        # Only buy (retail rarely shorts biotech)
        if event.outcome == EventOutcome.POSITIVE:
            # FOMO: more aggressive if price is already moving
            price_move = (price - self.reference_price) / self.reference_price
            fomo_scale = 1.0 + max(0.0, price_move) * (self._fomo_mult - 1.0)

            raw_shares = int((self._position_usd * fomo_scale) / max(price, 0.01))
            shares = min(raw_shares, 10_000)   # hard cap per retail agent

            if shares > 0:
                # Market buy — retail doesn't use limit orders for momentum trades
                self.submit_market(Side.BUY, shares)

                # OTM call buying → injected as extra buy pressure via gamma cascade module
                if self._buys_calls and self.model.gamma_cascade:
                    otm_delta_shares = int(shares * 0.4)
                    self.model.gamma_cascade.add_retail_call_demand(
                        price, otm_delta_shares, self.model.tick
                    )

        elif event.outcome == EventOutcome.NEGATIVE:
            # Some retail panic-sells if they were already long
            if self.position > 0:
                sell_fraction = random.uniform(0.3, 1.0)
                shares = int(self.position * sell_fraction)
                if shares > 0:
                    self.submit_market(Side.SELL, shares)

        self._has_traded = True
