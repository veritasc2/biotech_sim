"""
Output Aggregator.

Takes the list of 10K TerminalStates and produces
a ScenarioOutput with probability distribution,
agent attribution, risk flags, and confidence intervals.
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from simulation.state import TerminalState


@dataclass
class ScenarioOutcome:
    label: str
    probability: float
    price_move_low_pct: float
    price_move_high_pct: float
    price_low: float
    price_high: float
    primary_driver: str


@dataclass
class AgentAttribution:
    agent_type: str
    direction: str           # "buy" | "sell" | "neutral"
    price_contribution_pct: float
    mechanism: str


@dataclass
class RiskFlags:
    short_squeeze_probability: float
    gamma_cascade_active: bool
    circuit_breaker_probability: float
    ssr_probability: float
    liquidity_warning: bool


@dataclass
class ScenarioOutput:
    ticker: str
    event_type: str
    reference_price: float
    n_runs: int

    # Distribution summary
    expected_price: float
    expected_return_pct: float
    probability_of_gain: float
    ci_95_low: float
    ci_95_high: float
    ci_68_low: float
    ci_68_high: float

    # Scenario buckets
    outcomes: list[ScenarioOutcome]

    # Attribution
    attribution: list[AgentAttribution]

    # Risk flags
    risk_flags: RiskFlags

    # Raw return distribution (for histogram)
    return_distribution: list[float] = field(default_factory=list)


def aggregate(
    states: list[TerminalState],
    event,
) -> ScenarioOutput:
    returns = [s.price_return_pct for s in states]
    prices  = [s.terminal_price   for s in states]
    ref     = states[0].reference_price if states else event.market_state.pre_price

    arr = np.array(returns)
    expected_return  = float(np.mean(arr))
    expected_price   = ref * (1 + expected_return)
    prob_gain        = float(np.mean(arr > 0))

    p2_5, p16, p84, p97_5 = float(np.percentile(arr, 2.5)), float(np.percentile(arr, 16)), float(np.percentile(arr, 84)), float(np.percentile(arr, 97.5))

    # Bucket into outcome scenarios
    outcomes = _bucket_outcomes(arr, ref)

    # Attribution
    attribution = _compute_attribution(states)

    # Risk flags
    risk_flags = _compute_risk_flags(states, event)

    return ScenarioOutput(
        ticker=event.ticker,
        event_type=event.event_type,
        reference_price=ref,
        n_runs=len(states),
        expected_price=round(expected_price, 2),
        expected_return_pct=round(expected_return * 100, 2),
        probability_of_gain=round(prob_gain * 100, 1),
        ci_95_low=round(ref * (1 + p2_5), 2),
        ci_95_high=round(ref * (1 + p97_5), 2),
        ci_68_low=round(ref * (1 + p16), 2),
        ci_68_high=round(ref * (1 + p84), 2),
        outcomes=outcomes,
        attribution=attribution,
        risk_flags=risk_flags,
        return_distribution=[round(r * 100, 2) for r in returns],
    )


def _bucket_outcomes(arr: np.ndarray, ref: float) -> list[ScenarioOutcome]:
    n = len(arr)
    buckets = [
        ("+65% and above",     arr >= 0.65,  "Pod short-cover + gamma cascade"),
        ("+30% to +65%",       (arr >= 0.30) & (arr < 0.65),  "Strong institutional buying"),
        ("+10% to +30%",       (arr >= 0.10) & (arr < 0.30),  "Orderly institutional accumulation"),
        ("-5% to +10%",        (arr >= -0.05) & (arr < 0.10), "Sell-the-news / pre-positioned profit-taking"),
        ("-5% to -20%",        (arr >= -0.20) & (arr < -0.05), "Trimming / safety concern"),
        ("-20% to -50%",       (arr >= -0.50) & (arr < -0.20), "Material miss / hedge fund selling"),
        ("Below -50%",         arr < -0.50,   "Complete failure / program abandoned"),
    ]
    results = []
    for label, mask, driver in buckets:
        prob = float(np.mean(mask))
        if prob < 0.001:
            continue
        subset = arr[mask]
        if len(subset) == 0:
            continue
        results.append(ScenarioOutcome(
            label=label,
            probability=round(prob * 100, 1),
            price_move_low_pct=round(float(np.min(subset)) * 100, 1),
            price_move_high_pct=round(float(np.max(subset)) * 100, 1),
            price_low=round(ref * (1 + float(np.min(subset))), 2),
            price_high=round(ref * (1 + float(np.max(subset))), 2),
            primary_driver=driver,
        ))
    return results


def _compute_attribution(states: list[TerminalState]) -> list[AgentAttribution]:
    """
    Average PnL per agent type → convert to price contribution.
    """
    pnl_totals: dict[str, list[float]] = {}
    for s in states:
        for atype, pnl in (s.pnl_by_agent or {}).items():
            pnl_totals.setdefault(atype, []).append(pnl)

    ref = states[0].reference_price if states else 1.0
    total_abs_pnl = sum(
        abs(statistics.mean(vals)) for vals in pnl_totals.values()
    ) or 1.0

    results = []
    mechanisms = {
        "market_maker":        "Spread capture; delta-neutral quoting",
        "pod_shop":            "Stop-loss cascade; short covering",
        "long_only":           "VWAP accumulation; new position initiation",
        "hedge_fund":          "Catalyst trade; pre-positioned long/short",
        "retail":              "FOMO momentum; OTM call buying",
        "quant_fund":          "Trend signal; factor momentum",
        "index_fund":          "Float-adjusted weight rebalancing",
        "market_neutral":      "Pairs spread compression",
        "options_participant": "Delta hedging; gamma cascade",
    }
    for atype, pnls in sorted(pnl_totals.items(), key=lambda x: -abs(statistics.mean(x[1]))):
        mean_pnl = statistics.mean(pnls)
        contrib  = round(mean_pnl / total_abs_pnl * 100, 2)  # as % of total price action
        direction = "buy" if mean_pnl > 0 else ("sell" if mean_pnl < 0 else "neutral")
        results.append(AgentAttribution(
            agent_type=atype,
            direction=direction,
            price_contribution_pct=abs(contrib) * (1 if mean_pnl >= 0 else -1),
            mechanism=mechanisms.get(atype, ""),
        ))
    return results


def _compute_risk_flags(states: list[TerminalState], event) -> RiskFlags:
    n = len(states)
    squeeze_prob = float(np.mean([
        1 for s in states
        if s.price_return_pct > 0.50   # proxy: large up-move with halt
    ])) if n > 0 else 0.0

    halt_prob  = float(np.mean([s.halt_triggered for s in states])) if n > 0 else 0.0
    ssr_prob   = float(np.mean([s.ssr_triggered   for s in states])) if n > 0 else 0.0

    si = event.market_state.short_interest_pct
    gamma_active = event.market_state.options_implied_move > 0.30

    return RiskFlags(
        short_squeeze_probability=round(squeeze_prob * 100, 1),
        gamma_cascade_active=gamma_active,
        circuit_breaker_probability=round(halt_prob * 100, 1),
        ssr_probability=round(ssr_prob * 100, 1),
        liquidity_warning=event.market_state.adtv_30d < 2_000_000,
    )
