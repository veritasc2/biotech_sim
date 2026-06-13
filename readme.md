# 🧬 biotech-sim

**A multi-agent system that simulates how Wall Street actually reacts to drug trial headlines.**

You paste in a Phase 3 readout. It runs 10,000 world simulations. It tells you whether the pods are covering shorts, whether the gamma cascade is live, and what the stock is doing in 30 minutes.

> Built by a hedge fund analyst who got tired of being surprised.

---

```
$ POST /simulate  ←  Phase 3 OS data, HR=0.61, p=0.0003, vs consensus HR=0.72

Running 10,000 simulations...  [████████████████████] done in 4.2s

TICKER: MRNA  |  REF: $142.50  |  EVENT: phase3_topline  |  SURPRISE: STRONG_BEAT (+2.1σ)

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 SCENARIO                      PROB    MOVE         PRICE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 🚀 Squeeze + Gamma Cascade     18%    +65→+120%    $235–$313
 📈 Strong institutional buy    34%    +30→+65%     $185–$235
 ↗  Moderate beat               28%    +10→+30%     $157–$185
 ➡  Sell the news               12%    -5→+10%      $135–$157
 ⬇  Profit-taking               8%     -20→-5%      $114–$135
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 EXPECTED MOVE: +41.2%  |  95% CI: $142→$260  |  P(gain): 76%

 AGENT ATTRIBUTION
 ├─ Pod shops (stop-loss cover)     +8.2%   ← 11 of 15 pods hit daily stop
 ├─ Long-only (VWAP accumulation)   +7.9%
 ├─ Options (gamma cascade)         +6.4%   ← $145 strike wall active
 ├─ Hedge funds (catalyst trade)    +5.1%
 ├─ Retail (FOMO)                   +4.8%   ← 30s lag, OTM call buying
 ├─ Quant/trend-following           +3.3%
 ├─ Index ETF rebalancing           +2.1%
 └─ Market neutral (pairs arb)      -2.4%   ← shorting competitor

 ⚠  SHORT SQUEEZE RISK: 31.4%  (SI=12.4%, DTC=3.2)
 ⚠  GAMMA WALL ACTIVE: $145 strike, 18k OI
 ✓  CIRCUIT BREAKER: 3.1% probability
```

---

## Why this exists

Every biotech binary event ends the same way: the stock moves, Twitter has 400 takes, and everyone acts like the direction was obvious in hindsight.

It wasn't. The move isn't just a function of whether the trial passed. It's a function of:

- How much the result *surprised* consensus and options-implied probability
- Whether the stock was crowded short (pod shops covering = forced buying)  
- What the options chain looked like (gamma cascade above key strikes)
- Which agent types dominate the order flow and in what sequence
- Whether the market maker book had already widened to 15× normal spread

This system models all of that simultaneously. Nine agent archetypes run in parallel, submitting orders to a shared limit order book. Price emerges from their interactions. Run it 10,000 times. Read the distribution.

---

## The mechanics nobody talks about publicly

### The Pod Shop Cascade

Pod shops (Citadel, Millennium, Point72, Balyasny) are multi-manager platforms where independent PMs run with a hard daily PnL stop. When a biotech name gaps up 30% on a positive readout:

1. Pod A is short. It immediately hits its daily loss limit. It buys to cover.
2. This lifts the price 2%. Pod B, which had correlated exposure, now hits *its* stop.
3. Pod B covers. Price lifts another 1.5%.
4. Sequential covering creates a cascade disproportionate to the fundamental move.

In heavily-shorted biotech names, pod stop-loss covering has been responsible for **20–40% of the initial gap-up**. The model simulates 3–8 independent pods per shop with stochastic short allocations and correlated but non-identical risk budgets.

### The Gamma Cascade

Before a known binary event (PDUFA date, trial readout), retail and hedge funds buy OTM calls. Market makers who sold those calls must delta-hedge:

1. Retail buys $145 strike calls when stock is at $142.
2. Market maker sells the calls → buys ~0.35δ worth of stock to hedge.
3. Positive readout → stock moves to $150. Delta of $145 calls jumps from 0.35 → 0.75.
4. Market maker must buy more stock to re-hedge. This is gamma.
5. The larger the OTM call OI at a given strike, the more violent the move through that level.

The system models the aggregate gamma exposure across all strikes using the pre-event options chain, and injects delta-hedge demand at each price tick.

### The IV Crush

Post-event, implied volatility collapses 30–70% regardless of direction. This affects the gamma cascade calculation and creates a second wave of delta-hedge demand as market makers unwind their now-mismatched hedges.

### The Retail Lag

Retail isn't dumb — they're just slow. The 30–300 second reaction lag is modeled with a FOMO amplifier: the more the price has already moved by the time retail acts, the larger their position size. This is what creates the "second wave" in biotech moves that looks like momentum continuation but is really just delayed order flow.

---

## Architecture

```
RAW EVENT TEXT / JSON
        │
        ▼
┌─────────────────────┐
│   Claude API (NLP)  │  ← Parses free-text readout → structured BiotechEvent
│   event_parser.py   │    Runs ONCE. Not in the Monte Carlo loop.
└────────┬────────────┘
         │
         ▼
┌─────────────────────┐
│  Surprise Score     │  ← (actual - expected) / implied_uncertainty
│  surprise_score.py  │    Hazard ratio, ORR, or binary outcome models
└────────┬────────────┘
         │
         ▼ Published to Redis Stream
┌──────────────────────────────────────────────────────────┐
│                   Redis Streams                          │
│  9 consumer groups, each with a calibrated read delay:  │
│  market_maker: 0ms  │  pod_shop: 10-500ms               │
│  hedge_fund: 1-5s   │  long_only: 5-15s                 │
│  retail: 30-300s    │  index_fund: end-of-day            │
└────────────────────────┬─────────────────────────────────┘
                         │
         ┌───────────────┴──────────────────┐
         │                                  │
         ▼                                  ▼
  FAST AGENTS (Mesa)               SLOW AGENTS (CrewAI)
  Pure Python. No LLMs.            LLM-reasoned decisions.
  Called every tick.               Run once, cached across MC runs.
  ─────────────────                ──────────────────────────────
  market_maker.py                  long_only.py
  pod_shop.py                      └─ ResearchAnalyst crew
  quant_fund.py                    hedge_fund.py
  retail.py                        └─ CatalystAnalyst crew
  index_fund.py
  market_neutral.py
         │                                  │
         └───────────────┬──────────────────┘
                         │
                         ▼
              ┌──────────────────────┐
              │   Limit Order Book   │  ← Price-time priority matching
              │   Matching Engine    │     Spread: 12× normal at event
              │   Circuit Breaker    │     LULD halt on ±20% in 5min
              └──────────┬───────────┘
                         │
                         ▼
              ┌──────────────────────┐
              │  Monte Carlo Runner  │  ← 10,000 runs via Ray (parallel)
              │  10K × fresh model   │    Each run: new latencies, new
              │  instances           │    position sizes, new pod allocations
              └──────────┬───────────┘
                         │
                         ▼
              ┌──────────────────────┐
              │   TimescaleDB        │  ← Terminal state per run:
              │   Terminal State     │    price, volume, agent positions,
              │   Persistence        │    PnL, halt/SSR flags
              │                      │    Full path stored for 1% of runs
              └──────────┬───────────┘
                         │
                         ▼
              ┌──────────────────────┐
              │  ScenarioOutput      │  ← Distribution, attribution,
              │  Aggregator          │    risk flags, CI bands
              └──────────────────────┘
```

---

## The 9 Agents

| Agent | Real-world archetype | Reaction | Key mechanic |
|-------|---------------------|----------|--------------|
| **Market Maker** | Virtu, Citadel Securities | < 1ms | Spread widens 12×; delta-neutral quoting; hard inventory cap |
| **Pod Shop** | Citadel, Millennium, Point72 | 10–500ms | Hard daily PnL stop per pod; cascade on correlated losses |
| **Quant Fund** | D.E. Shaw, Two Sigma | 100ms–2s | Flat pre-event; trend signal activates at ±2% move |
| **Market Neutral** | Renaissance, stat-arb desks | 100ms–2s | Dollar-neutral pairs; competitor stock hedge |
| **Options Participant** | Volatility desks, Jane Street | 1ms–1s | Delta-hedge demand; gamma cascade; IV crush modeling |
| **Hedge Fund** | Baker Bros, OrbiMed, Perceptive | 1–5s | Pre-positioned catalyst trade; CrewAI-reasoned sizing |
| **Long-Only** | Fidelity, ARK, T. Rowe | 5–15s | VWAP accumulation over days; CrewAI fundamental analysis |
| **Retail** | Robinhood, WSB | 30–300s | FOMO multiplier; OTM call buying; 30% dark pool internalized |
| **Index ETF** | Vanguard XBI, iShares | End-of-day | Float-adjusted mechanical rebalancing |

The **fast/slow split** is the key architectural decision. Market makers and pod shops run pure Python Mesa agents — they cannot afford LLM latency. Long-only and hedge funds go through CrewAI crews (ResearchAnalyst → PortfolioManager pipeline) whose output is **cached after the first run** and perturbed stochastically across the 10K simulations. Claude never gets called inside the Monte Carlo loop.

---

## Event input schema

You can pass structured JSON or raw text. Raw text goes through the Claude API parser first.

**Structured:**
```json
{
  "event_type": "phase3_topline",
  "ticker": "MRNA",
  "drug_program": {
    "name": "mRNA-4157",
    "indication": "melanoma_adjuvant",
    "phase": 3
  },
  "endpoints": {
    "primary_endpoint": "DMFS",
    "primary_met": true,
    "p_value": 0.0003,
    "hazard_ratio": 0.61
  },
  "consensus": {
    "expected_hazard_ratio": 0.72,
    "success_probability": 0.55,
    "options_implied_move": 0.38
  },
  "market_state": {
    "pre_price": 142.50,
    "short_interest_pct": 12.4,
    "options_implied_move": 0.38,
    "adtv_30d": 8200000
  },
  "narrative_summary": "mRNA-4157 met primary DMFS endpoint with HR 0.61, significantly beating analyst consensus of HR 0.72."
}
```

**Or just paste the press release:**
```json
{
  "raw_text": "Moderna today announced that mRNA-4157/V940, an individualized neoantigen therapy developed in collaboration with Merck, demonstrated a statistically significant and clinically meaningful improvement in distant metastasis-free survival...",
  "ticker": "MRNA",
  "pre_price": 142.50,
  "short_interest_pct": 12.4,
  "options_implied_move": 0.38,
  "adtv_30d": 8200000
}
```

**Supported event types:**

| Type | Description | Typical impact |
|------|-------------|---------------|
| `phase3_topline` | Primary endpoint readout | ±30–120% |
| `phase2_readout` | Efficacy/safety data | ±15–60% |
| `fda_pdufa_decision` | Approval or rejection | ±20–80% |
| `fda_crl_rejection` | Complete Response Letter | −40–80% |
| `interim_analysis` | Pre-planned interim look | ±10–40% |
| `safety_signal` | AE report / clinical hold | −20–70% |
| `competitor_readout` | Competing trial result | ±5–25% |
| `label_expansion` | sNDA approval | +5–20% |
| `partnership_deal` | Licensing / M&A approach | +10–50% |

---

## Surprise Score

The single most important derived field. Everything else flows from it.

```
Surprise Score = (Actual Outcome − Consensus Expected) / Implied Uncertainty
```

For survival endpoint trials: `log(expected_HR) - log(actual_HR)`, normalised by options-implied uncertainty.

| Score | Level | What happens |
|-------|-------|-------------|
| > +1.5 | STRONG_BEAT | Aggressive buying. Squeeze risk elevated. Gamma cascade likely. |
| +0.5 to +1.5 | BEAT | Institutional accumulation. Orderly rally. |
| -0.5 to +0.5 | IN_LINE | "Sell the news." Pre-positioned longs take profit. |
| -0.5 to -1.5 | MISS | Long-only trimming. Hedge fund covering. |
| < -1.5 | STRONG_MISS | Cascade selling. SSR likely triggered. Program questions. |

Safety concerns dampen positive scores by 65% — a great HR with an SAE flag is a very different animal.

---

## Quick start

**Requirements:** Python 3.11+, Docker, an Anthropic API key.

```bash
git clone https://github.com/yourhandle/biotech-sim
cd biotech-sim

# Start Redis + TimescaleDB
docker-compose up redis timescaledb -d

# Install
pip install -r requirements.txt

# Configure
export ANTHROPIC_API_KEY=sk-ant-...
export DATABASE_URL=postgresql://sim_user:sim_pass@localhost:5432/biotech_sim

# Run the API
uvicorn api.app:app --reload
```

Run a simulation:

```bash
curl -X POST http://localhost:8000/simulate \
  -H "Content-Type: application/json" \
  -d '{
    "event": {
      "event_type": "phase3_topline",
      "ticker": "EXMPL",
      "endpoints": {"primary_endpoint": "OS", "primary_met": true, "p_value": 0.001, "hazard_ratio": 0.62},
      "consensus": {"expected_hazard_ratio": 0.75, "options_implied_move": 0.42},
      "market_state": {"pre_price": 28.50, "short_interest_pct": 18.2, "options_implied_move": 0.42, "adtv_30d": 3200000}
    },
    "n_runs": 1000
  }'
```

For quick iteration without Docker, set `n_runs: 100` — runs sequentially in ~15 seconds without Ray.

---

## Running the tests

```bash
pytest tests/ -v

# Core order book mechanics
pytest tests/test_order_book.py -v

# Surprise score math
pytest tests/test_ingestion.py -v

# Circuit breaker + SSR
pytest tests/test_circuit_breaker.py -v
```

---

## What's stored

Every Monte Carlo run persists a **TerminalState** row to TimescaleDB:

```
terminal_price      │ float    │ Final simulated price
price_return_pct    │ float    │ (terminal - reference) / reference  ← the main output
total_volume        │ bigint   │ Shares traded in simulation
agent_positions     │ jsonb    │ { "pod_shop": -42000, "long_only": 185000, ... }
pnl_by_agent        │ jsonb    │ PnL per archetype (→ attribution analysis)
halt_triggered      │ bool     │ Did LULD circuit breaker fire?
ssr_triggered       │ bool     │ Was Short Sale Restriction activated?
price_path          │ jsonb    │ Sampled path — stored for 1% of runs only
```

Query the distribution for any past scenario:

```bash
GET /scenarios/{scenario_id}/distribution
GET /scenarios/{scenario_id}/attribution
```

---

## Design decisions

**Why Mesa for ABM?** It gives you a scheduler, agent lifecycle management, and a data collector out of the box. The `RandomActivation` scheduler plus injected latency delays is all you need to model staggered reaction timing. You could do this with raw asyncio but you'd be rebuilding Mesa.

**Why Redis Streams over Kafka?** Consumer groups. Each agent archetype is its own group; each pod within a shop is its own consumer in that group. Redis handles distribution across them natively. For 9 agent types and ~30 total consumers, Kafka would be operationally much heavier with no benefit.

**Why is CrewAI only on long-only and hedge funds?** Because LLM calls take 3–8 seconds and the Monte Carlo runner needs to complete 10,000 runs in < 5 seconds. Market makers and pod shops need sub-millisecond logic. The CrewAI output is cached by event_id after the first run — subsequent MC runs draw from the same decision with Gaussian-noised sizing parameters. Claude is called exactly twice per simulation scenario: once by the event parser, once by the long-only crew, once by the hedge fund crew.

**Why TimescaleDB over Postgres?** The hypertable partitioning by `created_at` makes time-range queries on the simulation run history dramatically faster once you have millions of rows from calibration runs. The schema is otherwise plain SQL — if you don't want Timescale, point `DATABASE_URL` at a regular Postgres and drop the `create_hypertable` call.

**Why not tick-by-tick persistence?** A single 10K-run scenario at 1000 ticks per run = 10M rows of tick data. You don't need that. The terminal state captures what you actually care about: what was the final price, who drove it, did anything unusual happen. Full paths are sampled at 1% for debugging edge cases.

---

## Calibration

The system is architecturally complete but the **agent parameters in `config/agents.yaml` are not yet calibrated against historical data** — they're reasonable starting points from domain knowledge.

The calibration pipeline (in `calibration/`) is designed to:

1. Load 200+ labeled historical biotech binary events (Phase 2/3 readouts, PDUFA decisions, 2015–2025)
2. Run each through the simulation with current agent parameters
3. Minimize: `RMSE(simulated_return, actual_return) + CI_coverage_penalty`
4. Bayesian-optimize agent reaction times, position sizing multipliers, cascade thresholds
5. Validate on held-out 2024–2025 events

If you have historical data and want to run calibration: contributions very welcome.

---

## Roadmap

- [ ] Calibration against historical NASDAQ biotech events (200+ events)
- [ ] Multi-ticker scenario: competitor readout cascade modeling
- [ ] Macro overlay: sector ETF flows, risk-off regime detection
- [ ] Pre-market gap vs. regular session modeling (two distinct phases)
- [ ] Plotly Dash interactive UI
- [ ] Real-time PDUFA calendar integration (auto-trigger on FDA decision day)

---

## Stack

| Component | Purpose |
|-----------|---------|
| [Mesa](https://mesa.readthedocs.io/) | Agent-based model framework |
| [CrewAI](https://www.crewai.com/) | LLM-backed agent orchestration (slow path) |
| [Claude API](https://www.anthropic.com/) | Event NLP parsing + institutional reasoning |
| [Redis Streams](https://redis.io/docs/data-types/streams/) | Agent message bus + latency simulation |
| [Ray](https://www.ray.io/) | Parallel Monte Carlo execution |
| [TimescaleDB](https://www.timescale.com/) | Terminal state persistence |
| [FastAPI](https://fastapi.tiangolo.com/) | REST API |
| [NumPy / SciPy](https://numpy.org/) | Distribution aggregation |

---

## Disclaimer

This is a research tool. It models *how market participants might behave* based on historical behavioral patterns — it does not predict future stock prices. The outputs are probability distributions over simulated scenarios, not investment advice. Don't trade off this. You know this already; I'm just saying it.

---

<p align="center">
  Built by a hedge fund analyst · Python 3.11 · MIT License
</p>