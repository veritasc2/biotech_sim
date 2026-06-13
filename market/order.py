"""
Order and Fill dataclasses — the atomic units of market activity.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional
from uuid import UUID, uuid4


class Side(str, Enum):
    BUY  = "buy"
    SELL = "sell"


class OrderType(str, Enum):
    LIMIT  = "limit"
    MARKET = "market"


class OrderStatus(str, Enum):
    PENDING    = "pending"
    PARTIAL    = "partial"
    FILLED     = "filled"
    CANCELLED  = "cancelled"


@dataclass
class Order:
    agent_id: str
    agent_type: str
    side: Side
    order_type: OrderType
    size: int                           # shares
    price: Optional[float]             # None for market orders
    tick: int                           # simulation tick submitted
    order_id: UUID = field(default_factory=uuid4)
    filled: int = 0
    status: OrderStatus = OrderStatus.PENDING

    @property
    def remaining(self) -> int:
        return self.size - self.filled

    @property
    def is_done(self) -> bool:
        return self.status in (OrderStatus.FILLED, OrderStatus.CANCELLED)


@dataclass
class Fill:
    order_id: UUID
    agent_id: str
    agent_type: str
    side: Side
    fill_price: float
    fill_size: int
    tick: int
    fill_id: UUID = field(default_factory=uuid4)
