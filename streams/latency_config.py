"""
Latency configuration for agent consumer groups.

Each entry maps an agent type to a (min_ms, max_ms) delay drawn from
a uniform distribution BEFORE the agent reads from its Redis Stream.
This is what creates the realistic staggered reaction to biotech events.
"""
from __future__ import annotations

import random
from typing import Tuple

# (min_ms, max_ms) — injected before XREADGROUP call
LATENCY_MS: dict[str, Tuple[int, int]] = {
    "market_maker":        (0,          1),
    "pod_shop":            (10,         500),
    "quant_fund":          (100,        2_000),
    "market_neutral":      (100,        2_000),
    "options_participant": (1,          1_000),
    "long_only":           (5_000,      15_000),
    "hedge_fund":          (1_000,      5_000),
    "retail":              (30_000,     300_000),
    "index_fund":          (28_800_000, 28_800_000),   # end-of-day
}


def sample_latency_ms(agent_type: str) -> int:
    """Return a sampled latency in milliseconds for this agent type."""
    lo, hi = LATENCY_MS.get(agent_type, (0, 0))
    return random.randint(lo, hi)


def latency_to_ticks(latency_ms: int, tick_duration_ms: int = 100) -> int:
    """Convert latency in ms to simulation ticks."""
    return max(0, latency_ms // tick_duration_ms)
