"""
SimulationState — terminal state persisted per Monte Carlo run.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional
from uuid import UUID, uuid4


@dataclass
class TerminalState:
    """
    Persisted to TimescaleDB at the end of each simulation run.
    Designed to be lightweight — no tick-by-tick data stored here.
    """
    run_id: UUID                             = field(default_factory=uuid4)
    scenario_id: UUID                        = field(default_factory=uuid4)
    sim_index: int                           = 0

    # Core price outcome
    terminal_price: float                    = 0.0
    price_return_pct: float                  = 0.0       # (terminal - reference) / reference
    reference_price: float                   = 0.0

    # Volume
    total_volume: int                        = 0
    vwap: Optional[float]                    = None

    # Volatility
    realised_vol: Optional[float]            = None      # computed from sampled price path

    # Agent positions at termination (agent_type → net shares)
    agent_positions: dict[str, int]          = field(default_factory=dict)

    # PnL per agent type
    pnl_by_agent: dict[str, float]           = field(default_factory=dict)

    # Market structure events
    halt_triggered: bool                     = False
    ssr_triggered: bool                      = False
    halt_count: int                          = 0

    # Sampled price path (only stored for 1% of runs for debugging)
    price_path: Optional[list[float]]        = None

    # Attribution: price contribution per agent type (basis points)
    price_attribution_bps: dict[str, float]  = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "run_id":              str(self.run_id),
            "scenario_id":         str(self.scenario_id),
            "sim_index":           self.sim_index,
            "terminal_price":      self.terminal_price,
            "price_return_pct":    self.price_return_pct,
            "reference_price":     self.reference_price,
            "total_volume":        self.total_volume,
            "vwap":                self.vwap,
            "realised_vol":        self.realised_vol,
            "agent_positions":     self.agent_positions,
            "pnl_by_agent":        self.pnl_by_agent,
            "halt_triggered":      self.halt_triggered,
            "ssr_triggered":       self.ssr_triggered,
            "halt_count":          self.halt_count,
            "price_path":          self.price_path,
            "price_attribution_bps": self.price_attribution_bps,
        }
