"""
Long-Only Fund Agent (slow path).

Wraps the CrewAI long_only_crew.
- Crew runs once per scenario; output cached
- Per Monte Carlo run: perturb size and urgency with Gaussian noise
- Executes as VWAP order over reaction_tick + vwap_ticks window
"""
from __future__ import annotations

import random

from agents.base_agent import BaseMarketAgent
from agents.slow.crews.long_only_crew import PositionInstruction, run_long_only_crew
from ingestion.schemas import BiotechEvent
from market.order import Side


_CREW_CACHE: dict[str, PositionInstruction] = {}   # keyed by event_id


class LongOnlyAgent(BaseMarketAgent):

    AGENT_TYPE = "long_only"

    def __init__(
        self,
        unique_id: int,
        model,
        reference_price: float,
        reaction_tick: int,
        aum: float,
        max_position_pct: float = 0.05,
        vwap_ticks: int = 200,         # spread buy over N ticks
    ):
        super().__init__(unique_id, model, reference_price, reaction_tick)
        self._aum            = aum
        self._max_pos_pct    = max_position_pct
        self._vwap_ticks     = vwap_ticks
        self._instruction: PositionInstruction | None = None
        self._target_shares: int  = 0
        self._shares_sent: int    = 0
        self._vwap_start_tick: int = 0
        self._event: BiotechEvent | None = None

    def on_event(self, event: BiotechEvent) -> None:
        self._event = event
        key = str(event.event_id)

        if key not in _CREW_CACHE:
            _CREW_CACHE[key] = run_long_only_crew(event)

        base = _CREW_CACHE[key]
        # Perturb size and conviction slightly across MC runs
        noise = random.gauss(1.0, 0.10)   # ±10% std
        self._instruction = PositionInstruction(
            direction=base.direction,
            size_pct_aum=max(0.0, (base.size_pct_aum or 0.0) * noise),
            urgency=base.urgency,
            max_slippage_bps=base.max_slippage_bps,
            rationale=base.rationale,
            conviction=max(0.0, min(1.0, (base.conviction or 0.5) * noise)),
        )

    def step(self) -> None:
        if self._instruction is None or not self.has_reacted():
            return

        inst = self._instruction
        if inst.direction == "hold":
            return

        price = self.model.engine.last_price or self.reference_price

        if self._target_shares == 0:
            # First eligible tick: calculate target
            delta_value  = self._aum * (inst.size_pct_aum or 0.0)
            delta_shares = int(delta_value / max(price, 0.01))
            if inst.direction == "sell":
                delta_shares = -delta_shares

            # Clamp to max position
            max_shares = int(self._aum * self._max_pos_pct / max(price, 0.01))
            self._target_shares = max(-max_shares, min(max_shares, delta_shares))
            self._vwap_start_tick = self.model.tick
            return

        # VWAP execution: split order evenly over vwap_ticks
        elapsed = self.model.tick - self._vwap_start_tick
        if elapsed >= self._vwap_ticks:
            return

        remaining = self._target_shares - self._shares_sent
        ticks_left = self._vwap_ticks - elapsed
        slice_size = int(remaining / max(ticks_left, 1))

        if slice_size == 0:
            return

        side = Side.BUY if slice_size > 0 else Side.SELL
        # Use limit slightly above/below mid to get fill but limit impact
        limit_offset = price * (inst.max_slippage_bps or 10) / 10_000
        limit_price  = price + limit_offset if side == Side.BUY else price - limit_offset

        self.submit_limit(side, abs(slice_size), round(limit_price, 2))
        self._shares_sent += slice_size
