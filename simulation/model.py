"""
BiotechMarketModel — the Mesa Model.

Owns: order book, matching engine, circuit breaker, all agents.
The scheduler calls each agent's step() every tick.
"""
from __future__ import annotations

import random
from typing import Optional

import mesa

from ingestion.schemas import BiotechEvent
from market.circuit_breaker import CircuitBreaker
from market.matching_engine import MatchingEngine
from market.microstructure import MarketImpactModel, seed_order_book
from market.order_book import OrderBook
from options.gamma_cascade import GammaCascadeModel
from options.iv_surface import IVSurfaceModel
from simulation.state import TerminalState
from streams.latency_config import latency_to_ticks, sample_latency_ms


class BiotechMarketModel(mesa.Model):
    """
    One instance = one Monte Carlo run.
    Instantiated fresh for each of the 10,000 simulations.
    """

    def __init__(
        self,
        event: BiotechEvent,
        config: dict,
        sim_index: int = 0,
        scenario_id=None,
        store_path: bool = False,
    ):
        super().__init__()
        self.event      = event
        self.cfg        = config
        self.sim_index  = sim_index
        self.scenario_id = scenario_id
        self.store_path = store_path

        self.tick: int  = 0
        self._event_tick: int = config["simulation"]["pre_event_ticks"]
        self._total_ticks: int = (
            self._event_tick
            + config["simulation"]["event_window_ticks"]
            + config["simulation"]["post_event_ticks"]
        )
        self._tick_duration_ms: int = config["simulation"]["tick_duration_ms"]
        self._event_fired: bool = False

        ref_price = event.market_state.pre_price

        # ── Market infrastructure ─────────────────────────────────────────
        self.order_book      = OrderBook()
        self.engine          = MatchingEngine(
            order_book=self.order_book,
            dark_pool_fraction=config["simulation"]["dark_pool"]["internalization_fraction"],
            tick_size=config["simulation"]["tick_size_cents"] / 100.0,
        )
        self.engine.last_price = ref_price

        self.circuit_breaker = CircuitBreaker(
            halt_threshold_pct=config["simulation"]["halt"]["threshold_pct"],
            window_ticks=config["simulation"]["halt"]["window_ticks"],
            reopen_delay_ticks=config["simulation"]["halt"]["reopen_delay_ticks"],
            ssr_threshold_pct=config["simulation"]["ssr"]["trigger_pct"],
            ssr_velocity_reduction=config["simulation"]["ssr"]["downside_velocity_reduction"],
        )
        self.circuit_breaker.set_reference(ref_price, 0)

        # ── Options infrastructure ─────────────────────────────────────────
        pre_iv = event.market_state.options_implied_move * (252 ** 0.5)
        self.iv_model = IVSurfaceModel(pre_event_iv=pre_iv)
        self.gamma_cascade = GammaCascadeModel(iv_model=self.iv_model)
        chain = GammaCascadeModel.build_synthetic_chain(
            spot=ref_price,
            implied_move=event.market_state.options_implied_move,
            adtv=event.market_state.adtv_30d,
        )
        self.gamma_cascade.load_chain(chain)

        # ── Scheduler ────────────────────────────────────────────────────
        self.schedule = mesa.time.RandomActivation(self)

        # ── Seed order book ───────────────────────────────────────────────
        from market.microstructure import SpreadModel
        sm = SpreadModel()
        spread = sm.current_spread(ref_price, 0)
        seed_order_book(self.engine, ref_price, spread)

        # ── Instantiate agents ────────────────────────────────────────────
        self._build_agents(config, event)

        # ── Price path recording (optional) ──────────────────────────────
        self._price_path: list[float] = [] if store_path else None

    # ─── Agent factory ────────────────────────────────────────────────────────

    def _build_agents(self, cfg: dict, event: BiotechEvent):
        from agents.fast.market_maker  import MarketMakerAgent
        from agents.fast.pod_shop      import PodAgent
        from agents.fast.retail        import RetailAgent
        from agents.fast.quant_fund    import QuantFundAgent
        from agents.fast.index_fund    import IndexFundAgent
        from agents.fast.market_neutral import MarketNeutralAgent
        from agents.slow.long_only     import LongOnlyAgent
        from agents.slow.hedge_fund    import HedgeFundAgent
        from options.delta_hedging     import DeltaHedgingAgent

        ac  = cfg["agents"]
        ref = event.market_state.pre_price
        adtv = event.market_state.adtv_30d
        uid = 0

        def next_id():
            nonlocal uid
            uid += 1
            return uid

        def rtick(agent_type: str) -> int:
            ms = sample_latency_ms(agent_type)
            return self._event_tick + latency_to_ticks(ms, self._tick_duration_ms)

        # Market makers
        mm_cfg = ac["market_maker"]
        for _ in range(mm_cfg["count"]):
            a = MarketMakerAgent(
                next_id(), self, ref,
                normal_spread_bps=mm_cfg["spread_normal_bps"],
                event_spread_multiplier=mm_cfg["spread_event_multiplier"],
                inventory_limit=mm_cfg["inventory_limit_shares"],
                quote_size=mm_cfg["quote_size_shares"],
            )
            self.schedule.add(a)

        # Pod shops
        ps_cfg = ac["pod_shop"]
        for shop_idx, n_pods in enumerate(ps_cfg["pods_per_shop"]):
            shop_aum = random.uniform(2e9, 20e9)
            for pod_idx in range(n_pods):
                pre_short = random.uniform(0.0, 0.3) if event.market_state.short_interest_pct > 10 else 0.0
                a = PodAgent(
                    next_id(), self, ref,
                    reaction_tick=rtick("pod_shop"),
                    aum=shop_aum / n_pods,
                    adtv=adtv,
                    initial_short_fraction=pre_short,
                )
                self.schedule.add(a)

        # Long-only
        lo_cfg = ac["long_only"]
        for _ in range(lo_cfg["count"]):
            aum = random.uniform(lo_cfg["aum_range_bn"][0], lo_cfg["aum_range_bn"][1]) * 1e9
            a = LongOnlyAgent(
                next_id(), self, ref,
                reaction_tick=rtick("long_only"),
                aum=aum,
                max_position_pct=lo_cfg["max_position_pct_aum"],
            )
            self.schedule.add(a)

        # Hedge funds
        hf_cfg = ac["hedge_fund"]
        for _ in range(hf_cfg["count"]):
            nav = random.uniform(hf_cfg["aum_range_bn"][0], hf_cfg["aum_range_bn"][1]) * 1e9
            pre_long = random.uniform(0.02, 0.06) if random.random() < 0.6 else 0.0
            a = HedgeFundAgent(
                next_id(), self, ref,
                reaction_tick=rtick("hedge_fund"),
                nav=nav,
                adtv=adtv,
                pre_event_long_fraction=pre_long,
            )
            self.schedule.add(a)

        # Quant funds
        qf_cfg = ac["quant_fund"]
        for _ in range(qf_cfg["count"]):
            a = QuantFundAgent(next_id(), self, ref, reaction_tick=rtick("quant_fund"), adtv=adtv)
            self.schedule.add(a)

        # Retail
        rt_cfg = ac["retail"]
        for i in range(rt_cfg["count"]):
            pos_usd = random.uniform(rt_cfg["position_size_usd_range"][0], rt_cfg["position_size_usd_range"][1])
            buys_calls = random.random() < rt_cfg["otm_call_probability"]
            a = RetailAgent(
                next_id(), self, ref,
                reaction_tick=rtick("retail"),
                position_size_usd=pos_usd,
                buys_otm_calls=buys_calls,
            )
            self.schedule.add(a)

        # Index funds
        idx_cfg = ac["index_fund"]
        for _ in range(idx_cfg["count"]):
            aum = random.uniform(10e9, 100e9)
            a = IndexFundAgent(next_id(), self, ref, aum=aum)
            self.schedule.add(a)

        # Market neutral
        mn_cfg = ac["market_neutral"]
        for _ in range(mn_cfg["count"]):
            a = MarketNeutralAgent(next_id(), self, ref, reaction_tick=rtick("market_neutral"))
            self.schedule.add(a)

        # Delta hedging (options)
        opt_cfg = ac["options_participant"]
        for _ in range(opt_cfg["count"]):
            a = DeltaHedgingAgent(
                next_id(), self, ref,
                reaction_tick=rtick("options_participant"),
                iv_model=self.iv_model,
                gamma_model=self.gamma_cascade,
                hedge_frequency_ticks=opt_cfg["delta_hedge_frequency_ticks"],
            )
            self.schedule.add(a)

    # ─── Simulation loop ──────────────────────────────────────────────────────

    def step(self) -> None:
        """Advance one tick."""
        price = self.engine.last_price or self.event.market_state.pre_price

        # Check circuit breaker before processing
        if not self.circuit_breaker.check(price, self.tick):
            self.tick += 1
            return

        # Fire event on the designated tick
        if self.tick == self._event_tick and not self._event_fired:
            self._fire_event()

        self.schedule.step()

        if self._price_path is not None and self.tick % 5 == 0:
            self._price_path.append(self.engine.last_price or price)

        self.tick += 1

    def run(self) -> TerminalState:
        """Run all ticks and return the terminal state."""
        while self.tick < self._total_ticks:
            self.step()
        return self._collect_terminal_state()

    def _fire_event(self) -> None:
        self._event_fired = True
        for agent in self.schedule.agents:
            if hasattr(agent, "on_event"):
                agent.on_event(self.event)

    def _collect_terminal_state(self) -> TerminalState:
        from simulation.state import TerminalState
        ref   = self.event.market_state.pre_price
        price = self.engine.last_price or ref

        positions: dict[str, int]   = {}
        pnl: dict[str, float]       = {}
        for agent in self.schedule.agents:
            atype = agent.AGENT_TYPE
            positions[atype] = positions.get(atype, 0) + agent.position
            pnl[atype]       = pnl.get(atype, 0.0) + agent.total_pnl

        return TerminalState(
            scenario_id=self.scenario_id,
            sim_index=self.sim_index,
            terminal_price=price,
            price_return_pct=(price - ref) / ref if ref > 0 else 0.0,
            reference_price=ref,
            total_volume=self.engine.total_volume,
            vwap=self.engine.vwap,
            agent_positions=positions,
            pnl_by_agent=pnl,
            halt_triggered=self.circuit_breaker.state.halt_count > 0,
            ssr_triggered=self.circuit_breaker.state.ssr_active,
            halt_count=self.circuit_breaker.state.halt_count,
            price_path=self._price_path,
        )
