"""Monthly LLM token budget (Redis).

Keys::

    llm:tokens:{YYYY-MM}            global counter (limit LLM_MONTHLY_TOKEN_LIMIT)
    llm:tokens:{user_id}:{YYYY-MM}  per user, only when LLM_USER_MONTHLY_TOKEN_LIMIT is set

``reserve_tokens`` is atomic (INCRBY, then undo when over the limit). Redis being
down never blocks a student: the budget is skipped (one warning per minute) and
the slowapi rate limits still apply. Functions take the Redis client explicitly
(the same one the routers inject), so tests can pass a fake.
"""

from __future__ import annotations

import logging
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from app.core.config import settings

logger = logging.getLogger("educonnect.llm.usage")

_TTL_SECONDS = 35 * 24 * 3600
_WARN_EVERY = 60.0
_last_warning = 0.0


def _warn_redis_down(exc: Exception) -> None:
    global _last_warning  # noqa: PLW0603
    now = time.monotonic()
    if now - _last_warning >= _WARN_EVERY:
        _last_warning = now
        logger.warning("LLM token budget skipped: Redis unavailable (%s)", type(exc).__name__)


def _month() -> str:
    return f"{datetime.now(UTC):%Y-%m}"


def global_key() -> str:
    return f"llm:tokens:{_month()}"


def user_key(user_id: uuid.UUID) -> str:
    return f"llm:tokens:{user_id}:{_month()}"


async def _get(redis: Any, key: str) -> int:  # noqa: ANN401
    return int(await redis.get(key) or 0)


async def get_monthly_tokens(redis: Any) -> int:  # noqa: ANN401
    """Tokens used this month (0 when Redis is unavailable)."""
    if redis is None:
        return 0
    try:
        return await _get(redis, global_key())
    except Exception as exc:  # noqa: BLE001
        _warn_redis_down(exc)
        return 0


async def remaining_tokens(redis: Any) -> int:  # noqa: ANN401
    return max(0, settings.LLM_MONTHLY_TOKEN_LIMIT - await get_monthly_tokens(redis))


async def _reserve_one(redis: Any, key: str, amount: int, limit: int) -> bool:  # noqa: ANN401
    total = int(await redis.incrby(key, amount))
    if total == amount:  # key was just created
        await redis.expire(key, _TTL_SECONDS)
    if total > limit:
        await redis.decrby(key, amount)
        return False
    return True


async def reserve_tokens(redis: Any, estimated: int, user_id: uuid.UUID | None = None) -> bool:  # noqa: ANN401
    """Reserve ``estimated`` tokens. False when the global or user limit would be exceeded."""
    estimated = max(1, int(estimated))
    if redis is None:
        return True
    try:
        if not await _reserve_one(redis, global_key(), estimated, settings.LLM_MONTHLY_TOKEN_LIMIT):
            return False
        user_limit = settings.LLM_USER_MONTHLY_TOKEN_LIMIT
        if user_id is not None and user_limit:
            if not await _reserve_one(redis, user_key(user_id), estimated, user_limit):
                await redis.decrby(global_key(), estimated)  # undo the global reservation
                return False
        return True
    except Exception as exc:  # noqa: BLE001
        _warn_redis_down(exc)
        return True


async def release_tokens(redis: Any, delta: int, user_id: uuid.UUID | None = None) -> None:  # noqa: ANN401
    """Give back ``delta`` reserved tokens (a negative ``delta`` charges extra)."""
    if redis is None or delta == 0:
        return
    try:
        await redis.decrby(global_key(), delta)
        if user_id is not None and settings.LLM_USER_MONTHLY_TOKEN_LIMIT:
            await redis.decrby(user_key(user_id), delta)
    except Exception as exc:  # noqa: BLE001
        _warn_redis_down(exc)
