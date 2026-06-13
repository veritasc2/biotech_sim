"""
API routes.

POST /simulate  — run world simulation from a BiotechEvent
GET  /scenarios — list past scenarios
GET  /scenarios/{id}/distribution — return return distribution for histogram
"""
from __future__ import annotations

from uuid import UUID

import structlog
from fastapi import APIRouter, HTTPException, Request

from ingestion.schemas import SimulationRequest
from output.aggregator import ScenarioOutput, aggregate
from simulation.monte_carlo import MonteCarloRunner

log = structlog.get_logger()
router = APIRouter()


@router.post("/simulate", response_model=None)
async def simulate(request: Request, sim_request: SimulationRequest):
    """
    Run the full simulation for a biotech event.
    Returns probability distribution, agent attribution, risk flags.
    """
    config = request.app.state.config
    repo   = request.app.state.repo

    event  = sim_request.event
    log.info("api.simulate", ticker=event.ticker, event_type=event.event_type,
             surprise=event.surprise_score, n_runs=sim_request.n_runs)

    runner = MonteCarloRunner(config)

    try:
        states = runner.run(sim_request)
    except Exception as exc:
        log.error("api.simulate_error", error=str(exc))
        raise HTTPException(status_code=500, detail=str(exc))

    # Aggregate into output
    output: ScenarioOutput = aggregate(states, event)

    # Persist terminal states
    if repo and states:
        try:
            scenario_id = states[0].scenario_id
            repo.save_scenario(scenario_id, sim_request, len(states))
            repo.save_terminal_states(states)
        except Exception as exc:
            log.error("api.persist_error", error=str(exc))
            # Non-fatal — return output even if persistence fails

    return output


@router.get("/scenarios/{scenario_id}/distribution")
async def get_distribution(request: Request, scenario_id: UUID):
    """Return raw return distribution for a past scenario (for histogram rendering)."""
    repo = request.app.state.repo
    if not repo:
        raise HTTPException(status_code=503, detail="Persistence not configured")
    returns = repo.get_return_distribution(scenario_id)
    if not returns:
        raise HTTPException(status_code=404, detail="Scenario not found")
    return {"scenario_id": str(scenario_id), "returns_pct": [r * 100 for r in returns]}


@router.get("/scenarios/{scenario_id}/attribution")
async def get_attribution(request: Request, scenario_id: UUID):
    """Return agent PnL attribution for a scenario."""
    repo = request.app.state.repo
    if not repo:
        raise HTTPException(status_code=503, detail="Persistence not configured")
    data = repo.get_agent_attribution(scenario_id)
    if not data:
        raise HTTPException(status_code=404, detail="Scenario not found")
    return {"scenario_id": str(scenario_id), "pnl_by_agent": data}
