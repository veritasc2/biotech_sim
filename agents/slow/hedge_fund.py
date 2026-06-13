"""
Hedge Fund Agent (slow path) — Baker Bros / OrbiMed / Perceptive style.

Pre-positioned catalyst traders. More aggressive than long-only.
Uses a simpler crew: just a CatalystAnalyst role.
"""
from __future__ import annotations

import json
import os
import random
from pathlib import Path

import structlog
from crewai import Agent, Crew, Task
from langchain_anthropic import ChatAnthropic

from agents.base_agent import BaseMarketAgent
from ingestion.schemas import BiotechEvent, EventOutcome, SurpriseLevel
from market.order import Side

log = structlog.get_logger()

_HF_CACHE: dict[str, dict] = {}


def _run_hf_crew(event: BiotechEvent) -> dict:
    """
    Single-agent crew: CatalystAnalyst decides trade size and urgency.
    Returns dict with keys: direction, gross_nav_pct, urgency.
    """
    llm = ChatAnthropic(
        model="claude-sonnet-4-6",
        anthropic_api_key=os.environ["ANTHROPIC_API_KEY"],
        max_tokens=512,
    )
    analyst = Agent(
        role="Catalyst Hedge Fund Analyst",
        goal="Determine optimal trade sizing and urgency for a biotech catalyst event",
        backstory=(
            "You run a dedicated biotech hedge fund. You pre-position into known catalysts "
            "and adjust aggressively on readouts. You are NOT a long-term holder — your "
            "time horizon is days to weeks around the catalyst. Return a JSON object with: "
            "direction ('buy'|'sell'|'hold'), gross_nav_pct (float, max 0.10), urgency ('high'|'medium')."
        ),
        llm=llm,
        verbose=False,
        allow_delegation=False,
    )
    task = Task(
        description=(
            f"Ticker: {event.ticker} | Event: {event.event_type} | "
            f"Outcome: {event.outcome} | Surprise: {event.surprise_level} ({event.surprise_score}) | "
            f"Summary: {event.narrative_summary}"
        ),
        agent=analyst,
        expected_output="JSON with direction, gross_nav_pct, urgency",
    )
    crew = Crew(agents=[analyst], tasks=[task], verbose=False)
    try:
        result = str(crew.kickoff()).strip()
        start, end = result.find("{"), result.rfind("}") + 1
        return json.loads(result[start:end]) if start >= 0 else {}
    except Exception as exc:
        log.error("hf_crew.failed", error=str(exc))
        return {"direction": "hold", "gross_nav_pct": 0.0, "urgency": "medium"}


class HedgeFundAgent(BaseMarketAgent):

    AGENT_TYPE = "hedge_fund"

    def __init__(
        self,
        unique_id: int,
        model,
        reference_price: float,
        reaction_tick: int,
        nav: float,
        leverage_max: float = 3.0,
        adtv: int = 5_000_000,
        pre_event_long_fraction: float = 0.0,
    ):
        super().__init__(unique_id, model, reference_price, reaction_tick)
        self._nav          = nav
        self._leverage_max = leverage_max
        self._adtv         = adtv
        self._instruction  = None
        self._executed     = False

        # Pre-position into known catalyst
        if pre_event_long_fraction > 0:
            shares = int(nav * pre_event_long_fraction / max(reference_price, 0.01))
            self.position = shares
            self.cash     = -shares * reference_price

    def on_event(self, event: BiotechEvent) -> None:
        key = str(event.event_id)
        if key not in _HF_CACHE:
            _HF_CACHE[key] = _run_hf_crew(event)
        base = _HF_CACHE[key]
        noise = random.gauss(1.0, 0.12)
        self._instruction = {
            "direction":    base.get("direction", "hold"),
            "gross_nav_pct": max(0.0, (base.get("gross_nav_pct") or 0.0) * noise),
            "urgency":       base.get("urgency", "medium"),
        }

    def step(self) -> None:
        if self._instruction is None or self._executed or not self.has_reacted():
            return

        inst  = self._instruction
        price = self.model.engine.last_price or self.reference_price

        if inst["direction"] == "hold":
            self._executed = True
            return

        target_value  = self._nav * inst["gross_nav_pct"]
        target_shares = int(target_value / max(price, 0.01))

        # Apply leverage cap
        max_shares = int(self._nav * self._leverage_max / max(price, 0.01))
        target_shares = min(target_shares, max_shares)

        if inst["direction"] == "buy":
            delta = target_shares - max(self.position, 0)
            if delta > 0:
                self.submit_market(Side.BUY, delta)
        else:
            # Sell / short
            cb = self.model.circuit_breaker
            delta = target_shares + min(self.position, 0)   # covers existing short too
            delta = int(delta * cb.ssr_sell_size_multiplier())
            if delta > 0:
                if self.position > 0:
                    self.submit_market(Side.SELL, min(delta, self.position))
                else:
                    self.submit_market(Side.SELL, delta)

        self._executed = True
