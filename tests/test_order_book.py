"""
Unit tests for the order book and matching engine.
"""
import pytest
from market.order import Order, OrderType, Side
from market.order_book import OrderBook
from market.matching_engine import MatchingEngine


def make_limit(side, size, price, agent_id="a1", tick=0):
    return Order(agent_id=agent_id, agent_type="test",
                 side=side, order_type=OrderType.LIMIT,
                 size=size, price=price, tick=tick)


def make_market(side, size, agent_id="a1", tick=0):
    return Order(agent_id=agent_id, agent_type="test",
                 side=side, order_type=OrderType.MARKET,
                 size=size, price=None, tick=tick)


class TestOrderBook:
    def setup_method(self):
        self.book = OrderBook()

    def test_empty_book_no_mid(self):
        assert self.book.mid_price is None
        assert self.book.best_bid  is None
        assert self.book.best_ask  is None

    def test_resting_bid_ask(self):
        self.book.submit(make_limit(Side.BUY,  100, 99.00))
        self.book.submit(make_limit(Side.SELL, 100, 101.00))
        assert self.book.best_bid == 99.00
        assert self.book.best_ask == 101.00
        assert self.book.mid_price == 100.00
        assert self.book.spread    == 2.00

    def test_limit_fills_immediately(self):
        # Resting ask at 100
        self.book.submit(make_limit(Side.SELL, 200, 100.00, "seller"))
        # Aggressive buy limit at 100 should match
        fills = self.book.submit(make_limit(Side.BUY, 100, 100.00, "buyer"))
        assert len(fills) == 2   # one for buyer, one for seller
        assert fills[0].fill_price == 100.00
        assert fills[0].fill_size  == 100

    def test_partial_fill(self):
        self.book.submit(make_limit(Side.SELL, 50, 100.00, "seller"))
        fills = self.book.submit(make_limit(Side.BUY, 200, 100.00, "buyer"))
        # Only 50 shares available
        total_filled = sum(f.fill_size for f in fills if f.agent_id == "buyer")
        assert total_filled == 50

    def test_market_order_consumes_all(self):
        for i in range(5):
            self.book.submit(make_limit(Side.SELL, 100, 100.00 + i, f"s{i}"))
        fills = self.book.submit(make_market(Side.BUY, 300, "buyer"))
        total = sum(f.fill_size for f in fills if f.agent_id == "buyer")
        assert total == 300

    def test_price_time_priority(self):
        # Two asks at same price — earlier one should fill first
        self.book.submit(make_limit(Side.SELL, 100, 100.00, "first",  tick=0))
        self.book.submit(make_limit(Side.SELL, 100, 100.00, "second", tick=1))
        fills = self.book.submit(make_market(Side.BUY, 100, "buyer"))
        seller_fills = [f for f in fills if f.agent_id in ("first", "second")]
        assert seller_fills[0].agent_id == "first"

    def test_cancel(self):
        order = make_limit(Side.BUY, 100, 99.00)
        self.book.submit(order)
        assert self.book.best_bid == 99.00
        self.book.cancel(order.order_id)
        assert self.book.best_bid is None


class TestMatchingEngine:
    def setup_method(self):
        from unittest.mock import MagicMock
        book = OrderBook()
        self.engine = MatchingEngine(book, dark_pool_fraction=0.0)
        self.engine.last_price = 100.0

    def test_market_buy_updates_last_price(self):
        from market.order_book import OrderBook
        book = OrderBook()
        engine = MatchingEngine(book, dark_pool_fraction=0.0)
        book.submit(make_limit(Side.SELL, 100, 101.00, "seller"))
        engine.last_price = 100.0
        order = make_market(Side.BUY, 100, "buyer")
        fills = engine.process(order)
        assert engine.last_price == 101.00

    def test_dark_pool_internalization(self):
        """With 100% dark pool fraction, retail market orders should fill at mid."""
        from market.order_book import OrderBook
        book = OrderBook()
        book.submit(make_limit(Side.BUY,  100, 99.00, "bid"))
        book.submit(make_limit(Side.SELL, 100, 101.00, "ask"))
        engine = MatchingEngine(book, dark_pool_fraction=1.0)
        engine.last_price = 100.0
        order = Order(agent_id="r1", agent_type="retail",
                      side=Side.BUY, order_type=OrderType.MARKET,
                      size=50, price=None, tick=0)
        fills = engine.process(order)
        assert len(fills) == 1
        assert fills[0].fill_price == 100.0   # mid-price
