"""
Event Parser — Claude API layer.

Takes raw text (press release, tweet thread, clinical abstract, user paste)
and returns a structured BiotechEvent via Claude's structured output.

Claude is only called ONCE per simulation request, at ingestion time.
It is NOT in the Monte Carlo hot path.
"""
from __future__ import annotations

import json
import os
from typing import Optional

import anthropic
import structlog

from ingestion.schemas import BiotechEvent, PreEventMarketState, SimulationRequest
from ingestion.surprise_score import compute_surprise

log = structlog.get_logger()

_SYSTEM_PROMPT = """
You are an expert biotech equity analyst and clinical trial data interpreter.
Your job is to extract structured data from raw biotech event text and return
a single valid JSON object that conforms exactly to the BiotechEvent schema.

Rules:
- Be precise about numerical values. Extract p-values, hazard ratios, response
  rates exactly as stated. Do not round.
- If a field is not mentioned or cannot be inferred, set it to null.
- For surprise assessment: compare stated results against any analyst consensus
  figures mentioned. If no consensus is given, leave expected fields null.
- outcome: set to "positive" if primary endpoint met, "negative" if not met,
  "mixed" if primary missed but secondary data was meaningful, "neutral" for
  administrative events.
- narrative_summary: 2-3 sentence plain-English summary of the key signal for
  a portfolio manager who has 10 seconds to decide.

Return ONLY valid JSON. No commentary, no markdown code fences.
""".strip()

_USER_TEMPLATE = """
EVENT TEXT:
{raw_text}

TICKER: {ticker}
CURRENT PRICE: ${price}
SHORT INTEREST: {si_pct}%
OPTIONS IMPLIED MOVE: ±{implied_move_pct}%
ADTV (30d shares): {adtv}

Extract the BiotechEvent JSON now.
""".strip()


class EventParser:
    def __init__(self, model: str = "claude-sonnet-4-6"):
        self._client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
        self._model = model

    def parse(
        self,
        raw_text: str,
        ticker: str,
        pre_price: float,
        short_interest_pct: float,
        options_implied_move: float,
        adtv_30d: int,
        **market_kwargs,
    ) -> BiotechEvent:
        """
        Send raw text to Claude; return a validated BiotechEvent.
        Raises ValueError if Claude's response cannot be parsed.
        """
        user_msg = _USER_TEMPLATE.format(
            raw_text=raw_text,
            ticker=ticker,
            price=pre_price,
            si_pct=short_interest_pct,
            implied_move_pct=round(options_implied_move * 100, 1),
            adtv=adtv_30d,
        )

        log.info("event_parser.calling_claude", ticker=ticker, model=self._model)

        response = self._client.messages.create(
            model=self._model,
            max_tokens=2048,
            system=_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": user_msg}],
        )

        raw_json = response.content[0].text.strip()

        try:
            data = json.loads(raw_json)
        except json.JSONDecodeError as exc:
            log.error("event_parser.json_decode_error", error=str(exc), raw=raw_json[:200])
            raise ValueError(f"Claude returned invalid JSON: {exc}") from exc

        # Inject market state if not already present in the extracted JSON
        if "market_state" not in data or data["market_state"] is None:
            data["market_state"] = {
                "pre_price": pre_price,
                "short_interest_pct": short_interest_pct,
                "options_implied_move": options_implied_move,
                "adtv_30d": adtv_30d,
                **market_kwargs,
            }

        # Ensure ticker is set
        data.setdefault("ticker", ticker)

        try:
            event = BiotechEvent.model_validate(data)
        except Exception as exc:
            log.error("event_parser.validation_error", error=str(exc))
            raise ValueError(f"Claude output failed BiotechEvent validation: {exc}") from exc

        # Compute surprise score after validation
        event = compute_surprise(event)

        log.info(
            "event_parser.parsed",
            ticker=ticker,
            event_type=event.event_type,
            outcome=event.outcome,
            surprise_score=event.surprise_score,
            surprise_level=event.surprise_level,
        )
        return event

    def parse_to_simulation_request(
        self,
        raw_text: str,
        ticker: str,
        pre_price: float,
        short_interest_pct: float,
        options_implied_move: float,
        adtv_30d: int,
        n_runs: Optional[int] = None,
        label: Optional[str] = None,
        **market_kwargs,
    ) -> SimulationRequest:
        event = self.parse(
            raw_text=raw_text,
            ticker=ticker,
            pre_price=pre_price,
            short_interest_pct=short_interest_pct,
            options_implied_move=options_implied_move,
            adtv_30d=adtv_30d,
            **market_kwargs,
        )
        return SimulationRequest(event=event, n_runs=n_runs, label=label)
