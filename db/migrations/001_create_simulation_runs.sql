-- TimescaleDB migration: simulation terminal states
-- Run once after CREATE EXTENSION IF NOT EXISTS timescaledb;

CREATE TABLE IF NOT EXISTS simulation_runs (
    run_id              UUID          NOT NULL,
    scenario_id         UUID          NOT NULL,
    sim_index           INTEGER       NOT NULL,

    -- Core price outcome
    terminal_price      DOUBLE PRECISION NOT NULL,
    price_return_pct    DOUBLE PRECISION NOT NULL,
    reference_price     DOUBLE PRECISION NOT NULL,

    -- Volume
    total_volume        BIGINT,
    vwap                DOUBLE PRECISION,
    realised_vol        DOUBLE PRECISION,

    -- Agent positions & PnL (JSON maps: agent_type → value)
    agent_positions     JSONB,
    pnl_by_agent        JSONB,

    -- Market structure events
    halt_triggered      BOOLEAN DEFAULT FALSE,
    ssr_triggered       BOOLEAN DEFAULT FALSE,
    halt_count          INTEGER DEFAULT 0,

    -- Sampled price path (1% of runs; null otherwise)
    price_path          JSONB,

    -- Attribution in basis points
    price_attribution_bps JSONB,

    -- Timestamps
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    PRIMARY KEY (run_id, created_at)
);

-- Convert to hypertable (TimescaleDB)
SELECT create_hypertable(
    'simulation_runs',
    'created_at',
    if_not_exists => TRUE
);

-- Indexes for common query patterns
CREATE INDEX IF NOT EXISTS idx_sim_runs_scenario
    ON simulation_runs (scenario_id, sim_index);

CREATE INDEX IF NOT EXISTS idx_sim_runs_return
    ON simulation_runs (scenario_id, price_return_pct);

-- Scenarios metadata table
CREATE TABLE IF NOT EXISTS scenarios (
    scenario_id         UUID          PRIMARY KEY,
    label               TEXT,
    ticker              TEXT          NOT NULL,
    event_type          TEXT          NOT NULL,
    event_outcome       TEXT,
    surprise_score      DOUBLE PRECISION,
    surprise_level      TEXT,
    reference_price     DOUBLE PRECISION,
    n_runs              INTEGER,
    created_at          TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
    event_payload       JSONB         -- full BiotechEvent JSON
);
