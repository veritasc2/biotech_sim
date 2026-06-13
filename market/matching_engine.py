"""
Matching Engine.

Sits between agents and the order book.
Handles: dark pool internalization, market impact slippage,
fill publication to Redis Streams, and last-price tracking.
"""
from __future__ import annotations

import random
from typing import Optional

import structlog

from market.order import Fill, Order, OrderType, Side
from market.order_book import OrderBook

log = structlog.get_logger()


class MatchingEngine:
    def __init__(
        self,
        order_book: OrderBook,
        dark_pool_fraction: float = 0.30,
        tick_size: float = 0.01,
        streams_producer=None,          # optional streams.producer.StreamProducer
    ):
        self._book = order_book
        self._dark_pool_fraction = dark_pool_fraction
        self._tick_size = tick_size
        self._producer = streams_producer

        self.last_price: Optional[float] = None
        self.last_tick: int = 0
        self.fills: list[Fill] = []

        # Running VWAP accumulators
        self._vwap_value: float = 0.0
        self._vwap_volume: int = 0

    # ─── Public interface ─────────────────────────────────────────────────────

    def process(self, order: Order) -> list[Fill]:
        """
        Route order through dark pool check, then to lit order book.
        """
        # Dark pool: retail orders have a chance of being internally matched
        # at mid-price without hitting the lit book.
        if (
            order.agent_type == "retail"
            and order.order_type == OrderType.MARKET
            and random.random() < self._dark_pool_fraction
            and self._book.mid_price is not None
        ):
            fills = self._dark_pool_fill(order)
        else:
            fills = self._book.submit(order)

        self._record_fills(fills, order.tick)
        return fills

    def cancel(self, order_id) -> bool:
        return self._book.cancel(order_id)

    # ─── Internals ────────────────────────────────────────────────────────────

    def _dark_pool_fill(self, order: Order) -> list[Fill]:
        """Simulate internalization at mid-price."""
        mid = self._book.mid_price
        price = self._round_tick(mid)
        fill = Fill(
            order_id=order.order_id,
            agent_id=order.agent_id,
            agent_type=order.agent_type,
            side=order.side,
            fill_price=price,
            fill_size=order.size,
            tick=order.tick,
        )
        order.filled = order.size
        from market.order import OrderStatus
        order.status = OrderStatus.FILLED
        log.debug("dark_pool.fill", agent=order.agent_id, price=price, size=order.size)
        return [fill]

    def _record_fills(self, fills: list[Fill], tick: int):
        if not fills:
            return
        for f in fills:
            self.fills.append(f)
            # Update last price
            self.last_price = f.fill_price
            self.last_tick = tick
            # VWAP accumulator
            self._vwap_value  += f.fill_price * f.fill_size
            self._vwap_volume += f.fill_size

        # Publish to Redis Streams if producer is available
        if self._producer:
            self._producer.publish_fills(fills)

    def _round_tick(self, price: float) -> float:
        return round(round(price / self._tick_size) * self._tick_size, 6)

    @property
    def vwap(self) -> Optional[float]:
        if self._vwap_volume == 0:
            return None
        return self._vwap_value / self._vwap_volume

    @property
    def total_volume(self) -> int:
        return self._vwap_volume

    def reset(self):
        """Called between Monte Carlo runs."""
        self._book.clear()
        self.last_price = None
        self.last_tick = 0
        self.fills.clear()
        self._vwap_value = 0.0
        self._vwap_volume = 0
