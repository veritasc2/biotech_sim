"""
Index / ETF Fund Agent.

Models passive funds like Vanguard / iShares XBI.
- End-of-day rebalancer only
- Position change proportional to float-weight shift due to price move
- No discretion — purely rules-based
"""
from __future__ import annotations

from agents.base_agent import BaseMarketAgent
from ingestion.schemas import BiotechEvent
from market.order import Side


class IndexFundAgent(BaseMarketAgent):

    AGENT_TYPE = "index_fund"

    def __init__(
        self,
        unique_id: int,
        model,
        reference_price: float,
        aum: float,
        initial_weight: float = 0.02,         # 2% of ETF in this stock pre-event
        float_shares: int = 200_000_000,
        eod_tick: int = 3900,                  # ~end of session in ticks
    ):
        super().__init__(unique_id, model, reference_price, reaction_tick=eod_tick)
        self._aum             = aum
        self._initial_weight  = initial_weight
        self._float_shares    = float_shares
        self._eod_tick        = eod_tick
        self._event           = None
        self._rebalanced      = False

    def on_event(self, event: BiotechEvent) -> None:
        self._event = event

    def step(self) -> None:
        if self._rebalanced or self._event is None:
            return
        if self.model.tick < self._eod_tick:
            return

        # New target weight: float-adjusted — price move changes market cap weight
        price = self.model.engine.last_price or self.reference_price
        new_market_cap = price * self._float_shares
        # Approximate index reweight (simplified: weight ∝ new price)
        price_return = price / self.reference_price
        new_weight = self._initial_weight * price_return

        target_value    = self._aum * new_weight
        current_value   = self.position * price
        delta_value     = target_value - current_value
        delta_shares    = int(delta_value / max(price, 0.01))

        if delta_shares > 0:
            self.submit_market(Side.BUY, delta_shares)
        elif delta_shares < 0:
            self.submit_market(Side.SELL, abs(delta_shares))

        self._rebalanced = True
