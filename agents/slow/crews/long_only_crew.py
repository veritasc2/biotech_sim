"""
Long-Only Fund CrewAI Crew.

Two-agent crew: ResearchAnalyst → PortfolioManager.
Analyst reads the event and produces a research memo.
PM reads the memo and outputs a PositionInstruction.

This crew runs ONCE per scenario. Its output is cached and
perturbed stochastically across Monte Carlo runs.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import structlog
from crewai import Agent, Crew, Task
from langchain_anthropic import ChatAnthropic

from ingestion.schemas import BiotechEvent

log = structlog.get_logger()

_PROMPT_DIR = Path(__file__).parent / "prompts"


def _load_prompt(name: str) -> str:
    return (_PROMPT_DIR / f"{name}.txt").read_text()


class PositionInstruction:
    """Structured output from the PM agent."""
    __slots__ = ("direction", "size_pct_aum", "urgency",
                 "max_slippage_bps", "rationale", "conviction")

    def __init__(self, **kwargs):
        for k in self.__slots__:
            setattr(self, k, kwargs.get(k))


def run_long_only_crew(event: BiotechEvent, model_name: str = "claude-sonnet-4-6") -> PositionInstruction:
    """
    Execute the two-agent crew and return a PositionInstruction.
    Called once per scenario; result is cached by LongOnlyAgent.
    """
    llm = ChatAnthropic(
        model=model_name,
        anthropic_api_key=os.environ["ANTHROPIC_API_KEY"],
        max_tokens=1024,
    )

    analyst = Agent(
        role="Senior Biotech Research Analyst",
        goal="Produce a rigorous scientific and commercial assessment of the biotech event",
        backstory=_load_prompt("research_analyst"),
        llm=llm,
        verbose=False,
        allow_delegation=False,
    )

    pm = Agent(
        role="Portfolio Manager",
        goal="Translate the analyst memo into a precise position instruction",
        backstory=_load_prompt("portfolio_manager"),
        llm=llm,
        verbose=False,
        allow_delegation=False,
    )

    event_summary = (
        f"Ticker: {event.ticker}\n"
        f"Event: {event.event_type}\n"
        f"Outcome: {event.outcome}\n"
        f"Surprise Score: {event.surprise_score} ({event.surprise_level})\n"
        f"Narrative: {event.narrative_summary}\n"
        f"Pre-Price: ${event.market_state.pre_price}\n"
        f"Short Interest: {event.market_state.short_interest_pct}%\n"
        f"Options Implied Move: ±{event.market_state.options_implied_move * 100:.1f}%\n"
    )
    if event.endpoints:
        ep = event.endpoints
        event_summary += (
            f"Primary Endpoint Met: {ep.primary_met}\n"
            f"P-value: {ep.p_value}\n"
            f"Hazard Ratio: {ep.hazard_ratio}\n"
        )

    analyst_task = Task(
        description=f"Analyze this biotech event:\n\n{event_summary}",
        agent=analyst,
        expected_output="JSON research memo with scientific/commercial assessment",
    )

    pm_task = Task(
        description=(
            "Based on the analyst's research memo, produce a PositionInstruction JSON. "
            "Current portfolio weight in this stock: 1.5% of AUM. Fund AUM: $8B."
        ),
        agent=pm,
        expected_output="JSON PositionInstruction",
    )

    crew = Crew(agents=[analyst, pm], tasks=[analyst_task, pm_task], verbose=False)

    try:
        result = crew.kickoff()
        # Parse the PM's final output
        raw = str(result).strip()
        # Find JSON block
        start = raw.find("{")
        end   = raw.rfind("}") + 1
        data  = json.loads(raw[start:end]) if start >= 0 else {}
        instruction = PositionInstruction(**data)
        log.info("long_only_crew.done", ticker=event.ticker,
                 direction=instruction.direction, conviction=instruction.conviction)
        return instruction

    except Exception as exc:
        log.error("long_only_crew.failed", error=str(exc))
        # Fallback: hold
        return PositionInstruction(
            direction="hold", size_pct_aum=0.0, urgency="low",
            max_slippage_bps=10, rationale="Crew error — defaulting to hold", conviction=0.0
        )
