"""
Delta Hedging Agent — wraps GammaCascadeModel as a Mesa Agent.

Each tick, computes net dealer delta-hedge demand and submits
the corresponding market order to the matching engine.
This is what creates the gamma cascade effect in the simulation.
"""
from __future__ import annotations

from agents.base_agent import BaseMarketAgent
from ingestion.schemas import BiotechEvent
from market.order import Side
from options.gamma_cascade import GammaCascadeModel
from options.iv_surface import IVSurfaceModel


class DeltaHedgingAgent(BaseMarketAgent):

    AGENT_TYPE = "options_participant"

    def __init__(
        self,
        unique_id: int,
        model,
        reference_price: float,
        reaction_tick: int,
        iv_model: IVSurfaceModel,
        gamma_model: GammaCascadeModel,
        hedge_frequency_ticks: int = 5,
    ):
        super().__init__(unique_id, model, reference_price, reaction_tick)
        self._iv      = iv_model
        self._gamma   = gamma_model
        self._freq    = hedge_frequency_ticks
        self._event   = None

    def on_event(self, event: BiotechEvent) -> None:
        self._event = event
        self._iv.on_event(self.model.tick)
        self._gamma._prev_agg_delta = 0.0   # reset on event

    def step(self) -> None:
        if self._event is None or not self.has_reacted():
            return
        if self.model.tick % self._freq != 0:
            return

        spot = self.model.engine.last_price or self.reference_price
        demand = self._gamma.compute_delta_hedge_demand(spot, self.model.tick)

        if demand > 50:
            self.submit_market(Side.BUY, demand)
        elif demand < -50:
            self.submit_market(Side.SELL, abs(demand))
