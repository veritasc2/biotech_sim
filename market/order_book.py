"""
Limit Order Book.

Price-time priority, separate bid and ask trees.
Implemented with sorted lists for clarity; swap for sortedcontainers
in production for O(log n) insertion.
"""
from __future__ import annotations

import heapq
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional

from market.order import Fill, Order, OrderStatus, OrderType, Side


@dataclass
class PriceLevel:
    price: float
    orders: list[Order] = field(default_factory=list)

    @property
    def total_size(self) -> int:
        return sum(o.remaining for o in self.orders)

    def remove_done(self):
        self.orders = [o for o in self.orders if not o.is_done]


class OrderBook:
    """
    Central limit order book.
    Bids: max-heap (negate price for Python's min-heap).
    Asks: min-heap.
    """

    def __init__(self):
        # (price, tick, order) tuples — bids negated for max-heap behaviour
        self._bids: list[tuple] = []
        self._asks: list[tuple] = []
        self._orders: dict = {}           # order_id → Order
        self._tick_counter: int = 0

    # ─── Submission ──────────────────────────────────────────────────────────

    def submit(self, order: Order) -> list[Fill]:
        """
        Submit an order. Returns list of fills generated.
        Market orders consume liquidity immediately.
        Limit orders rest on the book if not immediately matchable.
        """
        self._orders[order.order_id] = order
        fills: list[Fill] = []

        if order.order_type == OrderType.MARKET:
            fills = self._match_market(order)
        else:
            fills = self._match_limit(order)
            if not order.is_done:
                self._add_to_book(order)

        return fills

    def cancel(self, order_id) -> bool:
        order = self._orders.get(order_id)
        if order and not order.is_done:
            order.status = OrderStatus.CANCELLED
            return True
        return False

    # ─── Matching ─────────────────────────────────────────────────────────────

    def _match_market(self, order: Order) -> list[Fill]:
        fills = []
        book_side = self._asks if order.side == Side.BUY else self._bids
        while order.remaining > 0 and book_side:
            neg_price, tick, resting = heapq.heappop(book_side)
            price = -neg_price if order.side == Side.BUY else neg_price  # un-negate asks
            if resting.is_done:
                continue
            fill_size = min(order.remaining, resting.remaining)
            fills += self._execute(order, resting, price, fill_size)
            if not resting.is_done:
                heapq.heappush(book_side, (neg_price, tick, resting))
        return fills

    def _match_limit(self, order: Order) -> list[Fill]:
        fills = []
        if order.side == Side.BUY:
            # Match against asks at or below limit price
            while order.remaining > 0 and self._asks:
                ask_price, tick, resting = self._asks[0]
                if resting.is_done:
                    heapq.heappop(self._asks)
                    continue
                if ask_price > order.price:
                    break
                heapq.heappop(self._asks)
                fill_size = min(order.remaining, resting.remaining)
                fills += self._execute(order, resting, ask_price, fill_size)
                if not resting.is_done:
                    heapq.heappush(self._asks, (ask_price, tick, resting))
        else:
            # Match against bids at or above limit price
            while order.remaining > 0 and self._bids:
                neg_bid, tick, resting = self._bids[0]
                bid_price = -neg_bid
                if resting.is_done:
                    heapq.heappop(self._bids)
                    continue
                if bid_price < order.price:
                    break
                heapq.heappop(self._bids)
                fill_size = min(order.remaining, resting.remaining)
                fills += self._execute(order, resting, bid_price, fill_size)
                if not resting.is_done:
                    heapq.heappush(self._bids, (-bid_price, tick, resting))
        return fills

    def _execute(self, aggressor: Order, resting: Order, price: float, size: int) -> list[Fill]:
        aggressor.filled  += size
        resting.filled    += size
        aggressor.status   = OrderStatus.FILLED if aggressor.remaining == 0 else OrderStatus.PARTIAL
        resting.status     = OrderStatus.FILLED if resting.remaining  == 0 else OrderStatus.PARTIAL

        return [
            Fill(order_id=aggressor.order_id, agent_id=aggressor.agent_id,
                 agent_type=aggressor.agent_type, side=aggressor.side,
                 fill_price=price, fill_size=size, tick=aggressor.tick),
            Fill(order_id=resting.order_id,   agent_id=resting.agent_id,
                 agent_type=resting.agent_type, side=resting.side,
                 fill_price=price, fill_size=size, tick=resting.tick),
        ]

    def _add_to_book(self, order: Order):
        if order.side == Side.BUY:
            heapq.heappush(self._bids, (-order.price, order.tick, order))
        else:
            heapq.heappush(self._asks, (order.price, order.tick, order))

    # ─── Market state queries ─────────────────────────────────────────────────

    @property
    def best_bid(self) -> Optional[float]:
        while self._bids:
            neg_p, _, o = self._bids[0]
            if o.is_done:
                heapq.heappop(self._bids)
                continue
            return -neg_p
        return None

    @property
    def best_ask(self) -> Optional[float]:
        while self._asks:
            p, _, o = self._asks[0]
            if o.is_done:
                heapq.heappop(self._asks)
                continue
            return p
        return None

    @property
    def mid_price(self) -> Optional[float]:
        bid, ask = self.best_bid, self.best_ask
        if bid and ask:
            return (bid + ask) / 2.0
        return bid or ask

    @property
    def spread(self) -> Optional[float]:
        bid, ask = self.best_bid, self.best_ask
        if bid and ask:
            return ask - bid
        return None

    def bid_depth(self, levels: int = 5) -> list[tuple[float, int]]:
        """Returns [(price, size)] for top N bid levels."""
        seen: dict[float, int] = {}
        for neg_p, _, o in sorted(self._bids):
            if not o.is_done:
                p = -neg_p
                seen[p] = seen.get(p, 0) + o.remaining
        return sorted(seen.items(), reverse=True)[:levels]

    def ask_depth(self, levels: int = 5) -> list[tuple[float, int]]:
        seen: dict[float, int] = {}
        for p, _, o in sorted(self._asks):
            if not o.is_done:
                seen[p] = seen.get(p, 0) + o.remaining
        return sorted(seen.items())[:levels]

    def clear(self):
        """Reset book — called between simulation runs."""
        self._bids.clear()
        self._asks.clear()
        self._orders.clear()
