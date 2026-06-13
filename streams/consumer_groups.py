"""
Redis Streams Consumer Groups.

Each agent archetype has its own consumer group on the event stream.
Groups are created idempotently (safe to call multiple times).
"""
from __future__ import annotations

import structlog
import redis

log = structlog.get_logger()

# Consumer group names — must match config/redis.yaml
GROUPS = {
    "market_maker":        "cg:market_maker",
    "pod_shop":            "cg:pod_shop",
    "quant_fund":          "cg:quant_fund",
    "long_only":           "cg:long_only",
    "hedge_fund":          "cg:hedge_fund",
    "retail":              "cg:retail",
    "index_fund":          "cg:index_fund",
    "market_neutral":      "cg:market_neutral",
    "options_participant": "cg:options",
}


def ensure_groups(r: redis.Redis, stream: str = "biotech:events") -> None:
    """
    Create all consumer groups on the stream if they don't already exist.
    Uses XGROUP CREATE with MKSTREAM so the stream itself is also created.
    """
    for agent_type, group_name in GROUPS.items():
        try:
            r.xgroup_create(stream, group_name, id="0", mkstream=True)
            log.info("consumer_group.created", stream=stream, group=group_name)
        except redis.exceptions.ResponseError as exc:
            if "BUSYGROUP" in str(exc):
                log.debug("consumer_group.exists", group=group_name)
            else:
                raise


def read_event(
    r: redis.Redis,
    agent_type: str,
    consumer_name: str,
    stream: str = "biotech:events",
    count: int = 1,
    block_ms: int = 0,
) -> list[dict]:
    """
    Read next undelivered message from the stream for this agent type's group.
    Returns list of parsed payload dicts.
    block_ms=0 means return immediately if nothing available.
    """
    import json
    group = GROUPS[agent_type]
    messages = r.xreadgroup(
        groupname=group,
        consumername=consumer_name,
        streams={stream: ">"},
        count=count,
        block=block_ms,
    )
    results = []
    if messages:
        for _stream, entries in messages:
            for msg_id, fields in entries:
                payload = json.loads(fields[b"payload"])
                results.append({"msg_id": msg_id, "payload": payload})
    return results


def acknowledge(
    r: redis.Redis,
    agent_type: str,
    msg_id: bytes,
    stream: str = "biotech:events",
) -> None:
    """ACK a message so Redis knows this consumer has processed it."""
    group = GROUPS[agent_type]
    r.xack(stream, group, msg_id)
