"""
Surprise Score computation.

Surprise Score = (Actual - Expected) / Implied_Uncertainty

  > +1.5  → STRONG_BEAT  — triggers aggressive buying, squeeze risk high
  +0.5 to +1.5 → BEAT
  -0.5 to +0.5 → IN_LINE — often produces sell-the-news dynamics
  -0.5 to -1.5 → MISS
  < -1.5  → STRONG_MISS  — cascade selling
"""
from __future__ import annotations

import math
from typing import Optional

from ingestion.schemas import (
    BiotechEvent, ConsensusExpectation, EventOutcome,
    SurpriseLevel, TrialEndpoints,
)


def _hazard_ratio_surprise(
    actual_hr: float,
    expected_hr: float,
    implied_move: float,
) -> float:
    """
    For survival endpoint trials. Lower HR = better drug effect.
    Beat = actual HR < expected HR.
    Surprise is normalised by the options-implied uncertainty.
    """
    # Convert HR to log scale for symmetry; flip sign (lower is better)
    log_beat = math.log(expected_hr) - math.log(actual_hr)
    # Implied uncertainty in log-HR space ≈ implied_move / 3  (empirical calibration)
    implied_uncertainty = implied_move / 3.0
    return log_beat / (implied_uncertainty + 1e-9)


def _response_rate_surprise(
    actual_rr: float,
    expected_rr: float,
    implied_move: float,
) -> float:
    """For ORR-based endpoints (e.g. Phase 2 solid tumour trials)."""
    beat = actual_rr - expected_rr
    implied_uncertainty = implied_move / 4.0
    return beat / (implied_uncertainty + 1e-9)


def _binary_outcome_surprise(
    outcome: EventOutcome,
    success_probability: float,
    implied_move: float,
) -> float:
    """
    When there is no continuous metric (FDA decision, safety signal).
    Based on Bayesian surprise: log(P(outcome) / P(expected)).
    Positive outcome when success was unlikely = high positive surprise.
    """
    p = max(min(success_probability, 0.99), 0.01)
    if outcome == EventOutcome.POSITIVE:
        raw = math.log(1.0 / p)          # more surprising the lower the prior
    elif outcome == EventOutcome.NEGATIVE:
        raw = -math.log(1.0 / (1.0 - p))
    else:
        raw = 0.0
    # Normalise to roughly the same scale as the continuous metrics
    return raw / (implied_move + 1e-9) * 0.5


def _surprise_level(score: float) -> SurpriseLevel:
    if score > 1.5:
        return SurpriseLevel.STRONG_BEAT
    elif score > 0.5:
        return SurpriseLevel.BEAT
    elif score > -0.5:
        return SurpriseLevel.IN_LINE
    elif score > -1.5:
        return SurpriseLevel.MISS
    else:
        return SurpriseLevel.STRONG_MISS


def compute_surprise(event: BiotechEvent) -> BiotechEvent:
    """
    Mutates event in-place: sets surprise_score and surprise_level.
    Returns the modified event for chaining.
    """
    consensus: Optional[ConsensusExpectation] = event.consensus
    endpoints: Optional[TrialEndpoints] = event.endpoints

    implied_move = (
        consensus.options_implied_move if consensus and consensus.options_implied_move else 0.30
    )

    score: float = 0.0

    if endpoints and consensus:
        # Hazard ratio-based (survival trials)
        if (
            endpoints.hazard_ratio is not None
            and consensus.expected_hazard_ratio is not None
        ):
            score = _hazard_ratio_surprise(
                actual_hr=endpoints.hazard_ratio,
                expected_hr=consensus.expected_hazard_ratio,
                implied_move=implied_move,
            )

        # Response rate-based (Phase 2 ORR trials)
        elif (
            endpoints.response_rate is not None
            and consensus.expected_response_rate is not None
        ):
            score = _response_rate_surprise(
                actual_rr=endpoints.response_rate,
                expected_rr=consensus.expected_response_rate,
                implied_move=implied_move,
            )

        # Primary endpoint met/miss with success probability
        elif endpoints.primary_met is not None and consensus.success_probability is not None:
            score = _binary_outcome_surprise(
                outcome=event.outcome,
                success_probability=consensus.success_probability,
                implied_move=implied_move,
            )

    elif event.fda_details and consensus and consensus.success_probability is not None:
        # FDA decision — binary
        score = _binary_outcome_surprise(
            outcome=event.outcome,
            success_probability=consensus.success_probability,
            implied_move=implied_move,
        )

    # Safety signal adjustment: if primary was positive but safety issues exist,
    # dampen surprise score substantially.
    if (
        endpoints
        and endpoints.safety_acceptable is False
        and score > 0
    ):
        score *= 0.35

    event.surprise_score = round(score, 4)
    event.surprise_level = _surprise_level(score)
    return event
