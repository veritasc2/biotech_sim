"""
Tests for ingestion layer: schemas, surprise score.
Claude API calls are mocked.
"""
import pytest
from ingestion.schemas import (
    BiotechEvent, ConsensusExpectation, DrugProgram, EventOutcome,
    EventType, PreEventMarketState, SurpriseLevel, TrialEndpoints,
)
from ingestion.surprise_score import compute_surprise


def make_market_state(**kwargs):
    defaults = dict(
        pre_price=100.0,
        short_interest_pct=10.0,
        options_implied_move=0.40,
        adtv_30d=5_000_000,
    )
    defaults.update(kwargs)
    return PreEventMarketState(**defaults)


class TestBiotechEventSchema:
    def test_outcome_derived_from_endpoints(self):
        event = BiotechEvent(
            event_type=EventType.PHASE3_TOPLINE,
            ticker="TEST",
            market_state=make_market_state(),
            endpoints=TrialEndpoints(
                primary_endpoint="OS",
                primary_met=True,
                p_value=0.001,
                secondary_met=True,
                safety_acceptable=True,
            ),
        )
        assert event.outcome == EventOutcome.POSITIVE

    def test_outcome_negative_from_endpoints(self):
        event = BiotechEvent(
            event_type=EventType.PHASE3_TOPLINE,
            ticker="TEST",
            market_state=make_market_state(),
            endpoints=TrialEndpoints(
                primary_endpoint="PFS",
                primary_met=False,
                secondary_met=False,
            ),
        )
        assert event.outcome == EventOutcome.NEGATIVE

    def test_mixed_outcome(self):
        event = BiotechEvent(
            event_type=EventType.PHASE3_TOPLINE,
            ticker="TEST",
            market_state=make_market_state(),
            endpoints=TrialEndpoints(
                primary_endpoint="OS",
                primary_met=False,
                secondary_met=True,
            ),
        )
        assert event.outcome == EventOutcome.MIXED


class TestSurpriseScore:
    def _make_event(self, actual_hr, expected_hr, implied_move=0.40, safety_ok=True):
        return BiotechEvent(
            event_type=EventType.PHASE3_TOPLINE,
            ticker="TEST",
            outcome=EventOutcome.POSITIVE,
            market_state=make_market_state(options_implied_move=implied_move),
            endpoints=TrialEndpoints(
                primary_endpoint="OS",
                primary_met=actual_hr < expected_hr,
                hazard_ratio=actual_hr,
                safety_acceptable=safety_ok,
            ),
            consensus=ConsensusExpectation(
                expected_hazard_ratio=expected_hr,
                options_implied_move=implied_move,
            ),
        )

    def test_strong_beat(self):
        """HR 0.55 vs expected 0.75 — should be a strong beat."""
        event = self._make_event(0.55, 0.75)
        event = compute_surprise(event)
        assert event.surprise_score > 1.5
        assert event.surprise_level == SurpriseLevel.STRONG_BEAT

    def test_in_line(self):
        """HR matches consensus exactly."""
        event = self._make_event(0.70, 0.70)
        event = compute_surprise(event)
        assert -0.5 <= event.surprise_score <= 0.5
        assert event.surprise_level == SurpriseLevel.IN_LINE

    def test_strong_miss(self):
        """HR 0.90 vs expected 0.70 — miss."""
        event = self._make_event(0.90, 0.70)
        event.outcome = EventOutcome.NEGATIVE
        event = compute_surprise(event)
        assert event.surprise_score < -0.5

    def test_safety_concern_dampens_positive(self):
        """Even a beat should be dampened by safety issues."""
        event = self._make_event(0.50, 0.75, safety_ok=False)
        event = compute_surprise(event)
        dampened = event.surprise_score
        clean = self._make_event(0.50, 0.75, safety_ok=True)
        clean = compute_surprise(clean)
        assert dampened < clean.surprise_score
