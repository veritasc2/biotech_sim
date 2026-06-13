"""
Gamma Cascade Model.

Models the aggregate delta-hedging demand from options market makers.

Mechanism:
  1. Pre-event: retail/hedge funds buy OTM calls
  2. Market makers who sold those calls must delta-hedge by buying stock
  3. As price rises, the delta of OTM calls increases (gamma exposure)
  4. Market makers must buy MORE stock → self-reinforcing upward pressure
  5. Above major OTM call strikes, demand is largest (max gamma)

The cascade injects buy/sell orders into the matching engine
at each tick, proportional to the aggregate gamma exposure at
the current price level.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from options.iv_surface import IVSurfaceModel


@dataclass
class OptionsPosition:
    """Represents aggregate open interest at a single strike."""
    strike: float
    expiry_days: int
    open_interest: int       # number of contracts (each = 100 shares)
    is_call: bool = True


class GammaCascadeModel:
    """
    Computes net delta-hedge demand at each price level.
    Injected into the simulation as synthetic buy/sell pressure.
    """

    def __init__(self, iv_model: IVSurfaceModel):
        self._iv       = iv_model
        self._chain: list[OptionsPosition] = []
        self._prev_agg_delta: float = 0.0
        self._retail_demand_queue: list[tuple[float, int]] = []

    def load_chain(self, positions: list[OptionsPosition]) -> None:
        """Load the pre-event options chain (OI by strike)."""
        self._chain = positions

    def add_retail_call_demand(self, price: float, shares: int, tick: int) -> None:
        """
        Called by RetailAgent when buying OTM calls.
        These are queued and converted to delta-hedge demand.
        """
        self._retail_demand_queue.append((price, shares))

    def compute_delta_hedge_demand(
        self, spot: float, tick: int
    ) -> int:
        """
        Returns net shares the aggregate market-maker book must buy (positive)
        or sell (negative) to re-hedge at current spot price.
        """
        self._iv.update(tick)
        agg_delta = self._aggregate_dealer_delta(spot)

        # Change in aggregate delta = shares to trade
        delta_change = agg_delta - self._prev_agg_delta
        self._prev_agg_delta = agg_delta

        # Add retail call demand (converted at 0.35 delta per call share)
        retail_hedge = sum(s for _, s in self._retail_demand_queue) * 0.35
        self._retail_demand_queue.clear()

        total = int(delta_change * -1 + retail_hedge)
        # Dealers are short gamma (they sold calls), so rising price forces buying
        return total

    def _aggregate_dealer_delta(self, spot: float) -> float:
        """
        Aggregate delta of ALL call positions dealers are short.
        (Dealers sold calls → short delta → must buy stock to hedge)
        """
        total_delta = 0.0
        for pos in self._chain:
            if not pos.is_call:
                continue
            delta = self._iv.option_delta(spot, pos.strike, pos.expiry_days)
            shares = pos.open_interest * 100
            total_delta += delta * shares
        return total_delta

    @staticmethod
    def build_synthetic_chain(
        spot: float,
        implied_move: float,
        adtv: int,
        expiry_days: int = 5,
    ) -> list[OptionsPosition]:
        """
        Build a synthetic pre-event options chain when real data is unavailable.
        OI is highest at ATM and decays with strike distance.
        """
        positions = []
        strikes = [spot * (1 + i * 0.05) for i in range(-4, 10)]
        for strike in strikes:
            moneyness = (strike - spot) / spot
            # OI peaks near ATM, decays for deep OTM
            oi_scale = math.exp(-((moneyness - implied_move * 0.5) ** 2) / (2 * 0.04))
            oi = int(adtv * 0.002 * oi_scale)
            if oi > 0:
                positions.append(OptionsPosition(
                    strike=round(strike, 2),
                    expiry_days=expiry_days,
                    open_interest=oi,
                    is_call=True,
                ))
        return positions
