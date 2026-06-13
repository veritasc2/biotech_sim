"""
Persistence layer — writes terminal states to TimescaleDB.

Uses psycopg2 with connection pooling for throughput.
Batch-inserts terminal states after each Monte Carlo run completes.
"""
from __future__ import annotations

import json
import os
from typing import Optional
from uuid import UUID

import psycopg2
import psycopg2.extras
import psycopg2.pool
import structlog

from ingestion.schemas import BiotechEvent, SimulationRequest
from simulation.state import TerminalState

log = structlog.get_logger()


class SimulationRepository:

    def __init__(self, dsn: Optional[str] = None):
        self._dsn = dsn or os.environ.get("DATABASE_URL", "")
        self._pool: Optional[psycopg2.pool.ThreadedConnectionPool] = None

    def connect(self, minconn: int = 2, maxconn: int = 20) -> None:
        self._pool = psycopg2.pool.ThreadedConnectionPool(minconn, maxconn, dsn=self._dsn)
        log.info("db.connected", pool_min=minconn, pool_max=maxconn)

    def close(self) -> None:
        if self._pool:
            self._pool.closeall()

    # ─── Scenario metadata ────────────────────────────────────────────────────

    def save_scenario(
        self,
        scenario_id: UUID,
        request: SimulationRequest,
        n_runs: int,
    ) -> None:
        event = request.event
        conn = self._pool.getconn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO scenarios
                        (scenario_id, label, ticker, event_type, event_outcome,
                         surprise_score, surprise_level, reference_price, n_runs,
                         event_payload)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (scenario_id) DO NOTHING
                    """,
                    (
                        str(scenario_id),
                        request.label,
                        event.ticker,
                        event.event_type,
                        event.outcome,
                        event.surprise_score,
                        event.surprise_level,
                        event.market_state.pre_price,
                        n_runs,
                        json.dumps(event.model_dump(mode="json")),
                    ),
                )
            conn.commit()
        finally:
            self._pool.putconn(conn)

    # ─── Terminal state batch insert ──────────────────────────────────────────

    def save_terminal_states(self, states: list[TerminalState]) -> None:
        """Batch-insert all terminal states for a scenario."""
        if not states:
            return

        rows = [
            (
                str(s.run_id),
                str(s.scenario_id),
                s.sim_index,
                s.terminal_price,
                s.price_return_pct,
                s.reference_price,
                s.total_volume,
                s.vwap,
                s.realised_vol,
                json.dumps(s.agent_positions),
                json.dumps(s.pnl_by_agent),
                s.halt_triggered,
                s.ssr_triggered,
                s.halt_count,
                json.dumps(s.price_path) if s.price_path else None,
                json.dumps(s.price_attribution_bps),
            )
            for s in states
        ]

        conn = self._pool.getconn()
        try:
            with conn.cursor() as cur:
                psycopg2.extras.execute_values(
                    cur,
                    """
                    INSERT INTO simulation_runs (
                        run_id, scenario_id, sim_index,
                        terminal_price, price_return_pct, reference_price,
                        total_volume, vwap, realised_vol,
                        agent_positions, pnl_by_agent,
                        halt_triggered, ssr_triggered, halt_count,
                        price_path, price_attribution_bps
                    ) VALUES %s
                    """,
                    rows,
                    page_size=500,
                )
            conn.commit()
            log.info("db.saved_terminal_states", count=len(states))
        except Exception as exc:
            conn.rollback()
            log.error("db.save_failed", error=str(exc))
            raise
        finally:
            self._pool.putconn(conn)

    # ─── Queries ──────────────────────────────────────────────────────────────

    def get_return_distribution(self, scenario_id: UUID) -> list[float]:
        """Return all price_return_pct values for a scenario."""
        conn = self._pool.getconn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT price_return_pct FROM simulation_runs WHERE scenario_id = %s",
                    (str(scenario_id),),
                )
                return [row[0] for row in cur.fetchall()]
        finally:
            self._pool.putconn(conn)

    def get_agent_attribution(self, scenario_id: UUID) -> dict[str, list[float]]:
        """Return pnl_by_agent for all runs — used to compute attribution."""
        conn = self._pool.getconn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT pnl_by_agent FROM simulation_runs WHERE scenario_id = %s",
                    (str(scenario_id),),
                )
                result: dict[str, list[float]] = {}
                for (pnl_json,) in cur.fetchall():
                    for agent_type, pnl in (pnl_json or {}).items():
                        result.setdefault(agent_type, []).append(pnl)
            return result
        finally:
            self._pool.putconn(conn)
