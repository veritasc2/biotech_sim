"""
IV Surface Model.

Pre-event: elevated IV reflecting binary event risk.
Post-event: IV crush — volatility collapses once the event resolves.

The implied move is the options market's pricing of ±X% move.
IV crush is modeled as an exponential decay back to baseline IV.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional


@dataclass
class IVState:
    current_iv: float          # annualized IV, e.g. 1.80 = 180%
    baseline_iv: float         # IV after event resolves
    pre_event_iv: float        # IV just before event
    crush_happened: bool = False
    crush_tick: Optional[int] = None


class IVSurfaceModel:
    """
    Tracks implied volatility through a biotech binary event.

    Pre-event IV is elevated to price in the binary outcome risk.
    At event, IV crushes by iv_crush_fraction immediately.
    Post-event IV decays to baseline_iv over crush_revert_ticks.
    """

    def __init__(
        self,
        pre_event_iv: float,           # e.g. 1.80 (180% annualized)
        baseline_iv: float = 0.60,     # normal biotech IV post-event
        iv_crush_fraction: float = 0.55,
        crush_revert_ticks: int = 300,
    ):
        self._crush_fraction  = iv_crush_fraction
        self._revert_ticks    = crush_revert_ticks
        self.state = IVState(
            current_iv=pre_event_iv,
            baseline_iv=baseline_iv,
            pre_event_iv=pre_event_iv,
        )

    def on_event(self, tick: int) -> None:
        """Call when the biotech event fires — triggers IV crush."""
        crushed_iv = self.state.pre_event_iv * (1.0 - self._crush_fraction)
        self.state.current_iv   = max(crushed_iv, self.state.baseline_iv)
        self.state.crush_happened = True
        self.state.crush_tick   = tick

    def update(self, tick: int) -> None:
        """Call each tick to decay IV toward baseline."""
        if not self.state.crush_happened:
            return
        elapsed = tick - self.state.crush_tick
        if elapsed >= self._revert_ticks:
            self.state.current_iv = self.state.baseline_iv
            return
        progress = elapsed / self._revert_ticks
        self.state.current_iv = (
            self.state.current_iv * (1 - progress)
            + self.state.baseline_iv * progress
        )

    @property
    def implied_daily_move(self) -> float:
        """Convert annualized IV to daily expected move (1 std dev)."""
        return self.state.current_iv / math.sqrt(252)

    def option_delta(self, spot: float, strike: float, expiry_days: int) -> float:
        """
        Approximate Black-Scholes delta for a call option.
        Uses current IV surface.
        """
        if expiry_days <= 0 or spot <= 0 or strike <= 0:
            return 0.0
        t = expiry_days / 252.0
        sigma = self.state.current_iv
        d1 = (math.log(spot / strike) + 0.5 * sigma ** 2 * t) / (sigma * math.sqrt(t))
        # Φ(d1) approximation
        return self._norm_cdf(d1)

    @staticmethod
    def _norm_cdf(x: float) -> float:
        return 0.5 * (1.0 + math.erf(x / math.sqrt(2)))
