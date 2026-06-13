"""
Circuit Breaker & Short Sale Restriction.

LULD (Limit Up / Limit Down) halt simulation:
  - If price moves ±20% within 50 ticks, trading halts.
  - Resumes after 150-tick pause with reset reference price.

Short Sale Restriction (SSR):
  - Activates when price declines ≥10% from prior close.
  - Reduces downside velocity (new short selling restricted).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class CircuitBreakerState:
    halted: bool = False
    halt_tick: Optional[int] = None
    resume_tick: Optional[int] = None
    halt_count: int = 0

    # SSR
    ssr_active: bool = False
    ssr_trigger_price: Optional[float] = None


class CircuitBreaker:
    def __init__(
        self,
        halt_threshold_pct: float = 20.0,
        window_ticks: int = 50,
        reopen_delay_ticks: int = 150,
        ssr_threshold_pct: float = -10.0,
        ssr_velocity_reduction: float = 0.20,
    ):
        self._halt_thresh  = halt_threshold_pct / 100.0
        self._window       = window_ticks
        self._reopen_delay = reopen_delay_ticks
        self._ssr_thresh   = ssr_threshold_pct / 100.0
        self._ssr_reduction= ssr_velocity_reduction

        self.state = CircuitBreakerState()
        self._reference_price: Optional[float] = None
        self._window_open_price: Optional[float] = None
        self._window_open_tick: int = 0

    def set_reference(self, price: float, tick: int):
        """Called at simulation start with pre-event price."""
        self._reference_price = price
        self._window_open_price = price
        self._window_open_tick = tick

    def check(self, current_price: float, tick: int) -> bool:
        """
        Returns True if trading should proceed, False if halted.
        Call every tick before allowing orders to be processed.
        """
        # If currently halted, check for resume
        if self.state.halted:
            if tick >= self.state.resume_tick:
                self._resume(current_price, tick)
            return False   # still halted

        # Advance rolling window
        if tick - self._window_open_tick >= self._window:
            self._window_open_price = current_price
            self._window_open_tick  = tick

        # LULD check
        if self._window_open_price and self._window_open_price > 0:
            move = (current_price - self._window_open_price) / self._window_open_price
            if abs(move) >= self._halt_thresh:
                self._trigger_halt(current_price, tick)
                return False

        # SSR check
        if (
            not self.state.ssr_active
            and self._reference_price
            and self._reference_price > 0
        ):
            decline = (current_price - self._reference_price) / self._reference_price
            if decline <= self._ssr_thresh:
                self.state.ssr_active = True
                self.state.ssr_trigger_price = current_price

        return True

    def ssr_sell_size_multiplier(self) -> float:
        """
        If SSR is active, new short sell orders should be multiplied by this.
        Reduces downside velocity.
        """
        if self.state.ssr_active:
            return 1.0 - self._ssr_reduction
        return 1.0

    def _trigger_halt(self, price: float, tick: int):
        self.state.halted = True
        self.state.halt_tick = tick
        self.state.resume_tick = tick + self._reopen_delay
        self.state.halt_count += 1

    def _resume(self, price: float, tick: int):
        self.state.halted = False
        # Reset window reference to resume price
        self._window_open_price = price
        self._window_open_tick  = tick

    def reset(self):
        self.state = CircuitBreakerState()
        self._window_open_price = self._reference_price
        self._window_open_tick  = 0
