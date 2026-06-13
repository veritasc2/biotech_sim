"""
Redis Streams Producer.

Publishes biotech events and fill notifications to their respective streams.
Called once per simulation scenario (not per Monte Carlo run).
"""
from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import redis
import structlog

from market.order import Fill

log = structlog.get_logger()


def _serialise(obj: Any) -> str:
    """JSON-serialise objects including UUID and float edge cases."""
    def default(o):
        if isinstance(o, UUID):
            return str(o)
        raise TypeError(f"Unserializable: {type(o)}")
    return json.dumps(obj, default=default)


class StreamProducer:
    def __init__(
        self,
        redis_client: redis.Redis,
        event_stream: str   = "biotech:events",
        fill_stream: str    = "biotech:fills",
        price_stream: str   = "biotech:prices",
        maxlen: int         = 10_000,
    ):
        self._r      = redis_client
        self._event  = event_stream
        self._fill   = fill_stream
        self._price  = price_stream
        self._maxlen = maxlen

    def publish_event(self, event_dict: dict) -> str:
        """
        Publish parsed BiotechEvent to the event stream.
        Returns the Redis message ID.
        """
        msg_id = self._r.xadd(
            self._event,
            {"payload": _serialise(event_dict)},
            maxlen=self._maxlen,
            approximate=True,
        )
        log.info("stream.event_published", stream=self._event, msg_id=msg_id,
                 ticker=event_dict.get("ticker"))
        return msg_id

    def publish_fills(self, fills: list[Fill]) -> None:
        """Publish fill notifications so agents can update positions."""
        pipe = self._r.pipeline(transaction=False)
        for f in fills:
            pipe.xadd(
                self._fill,
                {
                    "order_id":   str(f.order_id),
                    "agent_id":   f.agent_id,
                    "agent_type": f.agent_type,
                    "side":       f.side,
                    "price":      str(f.fill_price),
                    "size":       str(f.fill_size),
                    "tick":       str(f.tick),
                },
                maxlen=self._maxlen,
                approximate=True,
            )
        pipe.execute()

    def publish_price_tick(self, price: float, tick: int, volume: int) -> None:
        """Publish mid-price update for downstream consumers (retail momentum model)."""
        self._r.xadd(
            self._price,
            {"price": str(price), "tick": str(tick), "volume": str(volume)},
            maxlen=self._maxlen,
            approximate=True,
        )
