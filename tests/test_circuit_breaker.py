"""
Tests for circuit breaker and SSR logic.
"""
import pytest
from market.circuit_breaker import CircuitBreaker


class TestCircuitBreaker:
    def setup_method(self):
        self.cb = CircuitBreaker(
            halt_threshold_pct=20.0,
            window_ticks=50,
            reopen_delay_ticks=10,
            ssr_threshold_pct=-10.0,
            ssr_velocity_reduction=0.20,
        )
        self.cb.set_reference(100.0, 0)

    def test_no_halt_normal_move(self):
        assert self.cb.check(105.0, 10) is True
        assert self.cb.state.halted is False

    def test_halt_on_20pct_move(self):
        # Move from 100 to 121 within the window
        result = self.cb.check(121.0, 10)
        assert result is False
        assert self.cb.state.halted is True
        assert self.cb.state.halt_count == 1

    def test_resumes_after_delay(self):
        self.cb.check(121.0, 10)   # trigger halt at tick 10
        assert self.cb.check(121.0, 15) is False  # still halted
        # Resume after reopen_delay_ticks=10 → tick 20
        assert self.cb.check(121.0, 21) is True
        assert self.cb.state.halted is False

    def test_ssr_triggers_on_decline(self):
        # -10% decline
        self.cb.check(90.0, 5)
        assert self.cb.state.ssr_active is True
        assert self.cb.ssr_sell_size_multiplier() == pytest.approx(0.80)

    def test_no_ssr_on_small_decline(self):
        self.cb.check(95.0, 5)
        assert self.cb.state.ssr_active is False
        assert self.cb.ssr_sell_size_multiplier() == 1.0

    def test_reset(self):
        self.cb.check(121.0, 10)
        self.cb.check(90.0, 15)
        self.cb.reset()
        assert self.cb.state.halted is False
        assert self.cb.state.ssr_active is False
        assert self.cb.state.halt_count == 0
