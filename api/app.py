"""
FastAPI application — entry point for the simulation API.
"""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from uuid import uuid4

import structlog
import yaml
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from api.routes import router
from db.persistence import SimulationRepository
from streams.consumer_groups import ensure_groups

log = structlog.get_logger()

_repo: SimulationRepository | None = None
_config: dict = {}


def load_config() -> dict:
    cfg = {}
    for fname in ["simulation.yaml", "agents.yaml", "redis.yaml"]:
        path = os.path.join(os.path.dirname(__file__), "..", "config", fname)
        with open(path) as f:
            cfg.update(yaml.safe_load(f))
    return cfg


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _repo, _config
    _config = load_config()
    app.state.config = _config

    # Database
    db_url = os.environ.get("DATABASE_URL")
    if db_url:
        _repo = SimulationRepository(dsn=db_url)
        _repo.connect()
        app.state.repo = _repo
        log.info("app.db_connected")
    else:
        log.warning("app.no_database_url", note="persistence disabled")
        app.state.repo = None

    yield

    if _repo:
        _repo.close()


app = FastAPI(
    title="NASDAQ Biotech Market Simulation API",
    version="1.0.0",
    description="Agentic equity market simulation for biotech binary events",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router)


@app.get("/health")
async def health():
    return {"status": "ok", "version": "1.0.0"}
