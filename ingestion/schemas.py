"""
Pydantic schemas for all supported biotech event types.
These are the structured objects that flow through the simulation after
the Claude API parses raw text input.
"""
from __future__ import annotations

from enum import Enum
from typing import Optional
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, model_validator


# ─── Enumerations ─────────────────────────────────────────────────────────────

class EventType(str, Enum):
    PHASE2_READOUT        = "phase2_readout"
    PHASE3_TOPLINE        = "phase3_topline"
    FDA_PDUFA_DECISION    = "fda_pdufa_decision"
    FDA_CRL_REJECTION     = "fda_crl_rejection"
    INTERIM_ANALYSIS      = "interim_analysis"
    SAFETY_SIGNAL         = "safety_signal"
    COMPETITOR_READOUT    = "competitor_readout"
    LABEL_EXPANSION       = "label_expansion"
    PARTNERSHIP_DEAL      = "partnership_deal"


class EventOutcome(str, Enum):
    POSITIVE  = "positive"
    NEGATIVE  = "negative"
    MIXED     = "mixed"
    NEUTRAL   = "neutral"


class SurpriseLevel(str, Enum):
    STRONG_BEAT  = "strong_beat"    # Surprise Score > +1.5
    BEAT         = "beat"           # +0.5 to +1.5
    IN_LINE      = "in_line"        # -0.5 to +0.5
    MISS         = "miss"           # -0.5 to -1.5
    STRONG_MISS  = "strong_miss"    # < -1.5


# ─── Sub-models ───────────────────────────────────────────────────────────────

class DrugProgram(BaseModel):
    name: str
    indication: str
    phase: int = Field(ge=1, le=3)
    partner: Optional[str] = None
    mechanism_of_action: Optional[str] = None


class TrialEndpoints(BaseModel):
    primary_endpoint: str
    primary_met: Optional[bool] = None
    p_value: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    hazard_ratio: Optional[float] = None
    hr_confidence_interval: Optional[tuple[float, float]] = None
    response_rate: Optional[float] = None        # for oncology ORR endpoints
    secondary_met: Optional[bool] = None
    safety_acceptable: Optional[bool] = None
    serious_adverse_events: Optional[list[str]] = None


class ConsensusExpectation(BaseModel):
    success_probability: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    expected_hazard_ratio: Optional[float] = None
    expected_response_rate: Optional[float] = None
    analyst_price_targets: Optional[dict[str, float]] = None   # {"mean": 180, "bull": 260, "bear": 90}
    options_implied_move: Optional[float] = None               # e.g. 0.42 = ±42%


class PreEventMarketState(BaseModel):
    pre_price: float = Field(gt=0)
    short_interest_pct: float = Field(ge=0.0, le=100.0)
    days_to_cover: Optional[float] = None
    options_implied_move: float = Field(ge=0.0)                # fraction, e.g. 0.38
    adtv_30d: int = Field(gt=0)                                # average daily trading volume
    institutional_ownership_pct: Optional[float] = None
    borrow_rate_pct: Optional[float] = None                    # annualised stock borrow cost
    days_to_pdufa: Optional[int] = None                        # 0 = event day


class FDADecisionDetails(BaseModel):
    approved: bool
    label_scope: Optional[str] = None
    rems_required: Optional[bool] = None
    crl_reasons: Optional[list[str]] = None
    resubmission_path: Optional[str] = None


class PartnershipDetails(BaseModel):
    partner_name: str
    deal_value_usd_mn: Optional[float] = None
    upfront_usd_mn: Optional[float] = None
    milestone_usd_mn: Optional[float] = None
    royalty_rate_pct: Optional[float] = None


# ─── Master Event Schema ──────────────────────────────────────────────────────

class BiotechEvent(BaseModel):
    """
    Single canonical input object for the simulation.
    Produced by ingestion.event_parser after Claude API extraction.
    """
    event_id: UUID = Field(default_factory=uuid4)
    event_type: EventType
    ticker: str
    exchange: str = "NASDAQ"

    # Core clinical data
    drug_program: Optional[DrugProgram] = None
    endpoints: Optional[TrialEndpoints] = None

    # Market intelligence
    consensus: Optional[ConsensusExpectation] = None
    market_state: PreEventMarketState

    # Type-specific detail blocks
    fda_details: Optional[FDADecisionDetails] = None
    partnership_details: Optional[PartnershipDetails] = None

    # Competitor readout cross-reference
    competitor_ticker: Optional[str] = None
    indication_overlap_pct: Optional[float] = None

    # Free-text summary (used by CrewAI slow agents)
    narrative_summary: str = ""

    # Derived fields — computed post-init
    outcome: Optional[EventOutcome] = None
    surprise_score: Optional[float] = None     # computed by surprise_score.py
    surprise_level: Optional[SurpriseLevel] = None

    @model_validator(mode="after")
    def derive_outcome(self) -> "BiotechEvent":
        """Infer outcome from endpoints if not explicitly set."""
        if self.outcome is None and self.endpoints is not None:
            if self.endpoints.primary_met is True:
                self.outcome = EventOutcome.POSITIVE
            elif self.endpoints.primary_met is False:
                if self.endpoints.secondary_met is True:
                    self.outcome = EventOutcome.MIXED
                else:
                    self.outcome = EventOutcome.NEGATIVE
        if self.outcome is None and self.fda_details is not None:
            self.outcome = EventOutcome.POSITIVE if self.fda_details.approved else EventOutcome.NEGATIVE
        return self

    class Config:
        use_enum_values = True


# ─── Simulation input wrapper ─────────────────────────────────────────────────

class SimulationRequest(BaseModel):
    """Top-level API request: one event, optional overrides."""
    event: BiotechEvent
    n_runs: Optional[int] = Field(default=None, ge=100, le=50000)
    random_seed: Optional[int] = None
    label: Optional[str] = None     # human-readable tag for this scenario
