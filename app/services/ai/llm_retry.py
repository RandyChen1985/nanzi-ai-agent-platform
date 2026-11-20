"""Shared LLM call retry helpers for 429 / rate-limit resilience.

Used by metadata AI paths (metric recommend batches, drift add_column) so
application-layer retries with exponential backoff + Retry-After sit above
AgentScope's fixed short retries and OpenAI SDK max_retries=0.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from email.utils import parsedate_to_datetime
from typing import Any, Awaitable, Callable, Optional, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")

DEFAULT_LLM_MAX_ATTEMPTS = 5
DEFAULT_LLM_BASE_DELAY_SECONDS = 1.0
DEFAULT_LLM_MAX_DELAY_SECONDS = 8.0
DEFAULT_JITTER_RATIO = 0.25
RATE_LIMITED_ERROR_CODE = "rate_limited"


def is_rate_limit_error(err: Exception) -> bool:
    """Best-effort classifier for provider rate limits / HTTP 429."""
    try:
        import openai  # type: ignore

        if isinstance(err, openai.RateLimitError):
            return True
    except Exception:
        pass

    status = getattr(err, "status_code", None)
    if status == 429:
        return True

    response = getattr(err, "response", None)
    if response is not None:
        resp_status = getattr(response, "status_code", None)
        if resp_status == 429:
            return True

    msg = str(err).lower()
    markers = (
        "rate limit",
        "rate_limit",
        "too many requests",
        "http 429",
        "status code 429",
        "429 too many",
    )
    return any(m in msg for m in markers)


def _header_get(headers: Any, name: str) -> Optional[str]:
    if headers is None:
        return None
    try:
        value = headers.get(name)
    except Exception:
        try:
            value = headers.get(name.lower())  # type: ignore[attr-defined]
        except Exception:
            return None
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    return str(value).strip() if value is not None else None


def parse_retry_after_seconds(err: Exception) -> Optional[float]:
    """Extract Retry-After delay in seconds from an exception, if present."""
    response = getattr(err, "response", None)
    headers = getattr(response, "headers", None) if response is not None else None
    raw = _header_get(headers, "Retry-After") or _header_get(headers, "retry-after")
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        pass
    try:
        dt = parsedate_to_datetime(raw)
        if dt is None:
            return None
        return max(0.0, float(dt.timestamp() - time.time()))
    except Exception:
        return None


def compute_backoff_delay(
    attempt: int,
    *,
    base_delay: float = DEFAULT_LLM_BASE_DELAY_SECONDS,
    max_delay: float = DEFAULT_LLM_MAX_DELAY_SECONDS,
    retry_after: Optional[float] = None,
    jitter_ratio: float = DEFAULT_JITTER_RATIO,
    rng: Optional[random.Random] = None,
) -> float:
    """Exponential backoff ``min(max_delay, base * 2**attempt)``, honoring Retry-After."""
    safe_attempt = max(0, int(attempt))
    exp = min(float(max_delay), float(base_delay) * (2**safe_attempt))
    delay = exp
    if retry_after is not None:
        delay = max(exp, float(retry_after))
    if jitter_ratio and jitter_ratio > 0:
        generator = rng or random
        # Uniform multiplicative jitter in [1, 1+jitter_ratio]
        delay = delay * (1.0 + generator.random() * float(jitter_ratio))
    return max(0.0, float(delay))


async def call_with_llm_retry(
    func: Callable[[], Awaitable[T]],
    *,
    max_attempts: int = DEFAULT_LLM_MAX_ATTEMPTS,
    base_delay: float = DEFAULT_LLM_BASE_DELAY_SECONDS,
    max_delay: float = DEFAULT_LLM_MAX_DELAY_SECONDS,
    jitter_ratio: float = DEFAULT_JITTER_RATIO,
    retry_on: Optional[Callable[[Exception], bool]] = None,
    on_retry: Optional[Callable[[Exception, int, float], Awaitable[None] | None]] = None,
    log_label: str = "LLM",
) -> T:
    """Invoke ``func`` with exponential backoff on rate-limit / classified errors.

    Exhausts ``max_attempts`` then re-raises the last exception.
    Non-retryable errors are raised immediately.
    """
    classifier = retry_on or is_rate_limit_error
    attempts = max(1, int(max_attempts))
    last_err: Optional[Exception] = None

    for attempt in range(attempts):
        try:
            return await func()
        except Exception as exc:
            last_err = exc
            if attempt >= attempts - 1 or not classifier(exc):
                raise
            retry_after = parse_retry_after_seconds(exc) if is_rate_limit_error(exc) else None
            delay = compute_backoff_delay(
                attempt,
                base_delay=base_delay,
                max_delay=max_delay,
                retry_after=retry_after,
                jitter_ratio=jitter_ratio,
            )
            logger.warning(
                "[%s] call failed (attempt %s/%s), retry in %.2fs: %s",
                log_label,
                attempt + 1,
                attempts,
                delay,
                exc,
            )
            if on_retry is not None:
                maybe = on_retry(exc, attempt, delay)
                if asyncio.iscoroutine(maybe):
                    await maybe
            await asyncio.sleep(delay)

    assert last_err is not None
    raise last_err


class AdaptiveConcurrencyGate:
    """Bounded concurrency that can temporarily shrink on rate limits."""

    def __init__(
        self,
        initial: int,
        *,
        min_limit: int = 1,
        restore_after_successes: int = 3,
    ) -> None:
        self._base = max(1, int(initial))
        self._min_limit = max(1, int(min_limit))
        self._restore_after = max(1, int(restore_after_successes))
        self._limit = self._base
        self._active = 0
        self._success_streak = 0
        self._condition = asyncio.Condition()

    @property
    def limit(self) -> int:
        return self._limit

    @property
    def base(self) -> int:
        return self._base

    async def acquire(self) -> None:
        async with self._condition:
            while self._active >= self._limit:
                await self._condition.wait()
            self._active += 1

    async def release(self) -> None:
        async with self._condition:
            self._active = max(0, self._active - 1)
            self._condition.notify_all()

    async def note_rate_limit(self) -> None:
        async with self._condition:
            # Collapse to min_limit (usually 1) to stop concurrent retry storms.
            self._limit = self._min_limit
            self._success_streak = 0
            self._condition.notify_all()
            logger.info(
                "[AdaptiveConcurrency] rate limit → concurrency=%s (base=%s)",
                self._limit,
                self._base,
            )

    async def note_success(self) -> None:
        async with self._condition:
            if self._limit >= self._base:
                self._success_streak = 0
                return
            self._success_streak += 1
            if self._success_streak >= self._restore_after:
                self._limit = self._base
                self._success_streak = 0
                self._condition.notify_all()
                logger.info(
                    "[AdaptiveConcurrency] restored concurrency=%s after success streak",
                    self._limit,
                )
