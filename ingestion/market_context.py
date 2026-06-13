"""
Market Context Engine.

Fetches pre-event market state from live or cached data sources.
Used to populate PreEventMarketState when callers don't provide it manually.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional

import structlog

log = structlog.get_logger()


@dataclass
class MarketContext:
    pre_price: float
    short_interest_pct: float
    days_to_cover: float
    options_implied_move: float
    adtv_30d: int
    institutional_ownership_pct: Optional[float]
    borrow_rate_pct: Optional[float]


class MarketContextEngine:
    """
    Thin wrapper around data providers.
    Polygon.io for price/volume; supplementary source for SI and IV.
    Falls back to sensible defaults if API keys are not configured.
    """
    def __init__(self):
        self._polygon_key = os.environ.get("POLYGON_API_KEY")

    def fetch(self, ticker: str) -> MarketContext:
        if self._polygon_key:
            return self._fetch_live(ticker)
        log.warning("market_context.no_api_key", ticker=ticker, fallback="defaults")
        return self._defaults(ticker)

    def _fetch_live(self, ticker: str) -> MarketContext:
        try:
            from polygon import RESTClient
            client = RESTClient(self._polygon_key)

            # Previous close
            aggs = list(client.list_aggs(ticker, 1, "day", limit=30))
            pre_price = aggs[-1].close if aggs else 50.0
            adtv_30d = int(sum(a.volume for a in aggs) / max(len(aggs), 1))

            # Snapshot for IV (options)
            snap = client.get_snapshot_option(ticker)
            implied_move = getattr(snap, "implied_volatility", 0.40) / (252 ** 0.5) * (5 ** 0.5)

            return MarketContext(
                pre_price=pre_price,
                short_interest_pct=5.0,      # SI requires separate data vendor
                days_to_cover=2.5,
                options_implied_move=implied_move,
                adtv_30d=adtv_30d,
                institutional_ownership_pct=None,
                borrow_rate_pct=None,
            )
        except Exception as exc:
            log.error("market_context.fetch_failed", ticker=ticker, error=str(exc))
            return self._defaults(ticker)

    @staticmethod
    def _defaults(ticker: str) -> MarketContext:
        return MarketContext(
            pre_price=50.0,
            short_interest_pct=8.0,
            days_to_cover=3.0,
            options_implied_move=0.35,
            adtv_30d=5_000_000,
            institutional_ownership_pct=65.0,
            borrow_rate_pct=3.5,
        )
