"""
Monte Carlo Runner.

Runs N independent simulations in parallel using Ray.
Each run gets a fresh BiotechMarketModel instance.
Terminal states are collected and returned for aggregation.

The CrewAI crew outputs are cached across runs — only the
stochastic parameters (agent sizes, latencies, positioning)
vary between runs.
"""
from __future__ import annotations

import random
from typing import Optional
from uuid import uuid4

import structlog

from ingestion.schemas import BiotechEvent, SimulationRequest
from simulation.state import TerminalState

log = structlog.get_logger()

# Store path in 1% of runs
_PATH_SAMPLE_RATE = 0.01


def _run_single(
    event_dict: dict,
    config: dict,
    sim_index: int,
    scenario_id: str,
    store_path: bool,
    seed: Optional[int],
) -> dict:
    """
    Worker function — runs in a Ray remote process.
    Must be top-level (not a lambda) for Ray serialization.
    """
    if seed is not None:
        random.seed(seed + sim_index)

    # Re-validate event from dict (Ray processes can't share Pydantic objects directly)
    from ingestion.schemas import BiotechEvent
    from simulation.model import BiotechMarketModel
    from uuid import UUID

    event = BiotechEvent.model_validate(event_dict)
    if isinstance(scenario_id, str):
        scenario_id = UUID(scenario_id)

    model = BiotechMarketModel(
        event=event,
        config=config,
        sim_index=sim_index,
        scenario_id=scenario_id,
        store_path=store_path,
    )
    terminal = model.run()
    return terminal.to_dict()


class MonteCarloRunner:
    def __init__(self, config: dict):
        self._cfg       = config
        self._n_runs    = config["simulation"]["monte_carlo"].get("n_runs", 10_000)  # fallback; overridden per request
        self._batch     = config["simulation"]["monte_carlo"]["batch_size"]
        self._n_cpus    = config["simulation"]["monte_carlo"]["ray_num_cpus"]

    def run(self, request: SimulationRequest) -> list[TerminalState]:
        n_runs     = request.n_runs or self._n_runs
        seed       = request.random_seed
        scenario_id = str(uuid4())
        event_dict  = request.event.model_dump(mode="json")

        log.info("monte_carlo.start", ticker=request.event.ticker, n_runs=n_runs)

        try:
            import ray
            if not ray.is_initialized():
                ray.init(num_cpus=self._n_cpus, ignore_reinit_error=True, logging_level="error")
            results = self._run_ray(event_dict, scenario_id, n_runs, seed)
        except ImportError:
            log.warning("monte_carlo.ray_not_available", fallback="sequential")
            results = self._run_sequential(event_dict, scenario_id, n_runs, seed)

        log.info("monte_carlo.done", n_runs=len(results))
        return results

    def _run_ray(self, event_dict, scenario_id, n_runs, seed) -> list[TerminalState]:
        import ray

        remote_fn = ray.remote(_run_single)
        futures = [
            remote_fn.remote(
                event_dict, self._cfg, i, scenario_id,
                random.random() < _PATH_SAMPLE_RATE,
                seed,
            )
            for i in range(n_runs)
        ]
        raw_results = ray.get(futures)
        return [TerminalState(**r) for r in raw_results]

    def _run_sequential(self, event_dict, scenario_id, n_runs, seed) -> list[TerminalState]:
        results = []
        for i in range(n_runs):
            store_path = random.random() < _PATH_SAMPLE_RATE
            raw = _run_single(event_dict, self._cfg, i, scenario_id, store_path, seed)
            results.append(TerminalState(**raw))
        return results
