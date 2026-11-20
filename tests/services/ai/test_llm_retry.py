"""Unit tests for shared LLM 429 / rate-limit retry helpers."""

from __future__ import annotations

import httpx
import openai
import pytest

from app.services.ai import llm_retry

pytestmark = pytest.mark.no_infrastructure


def _rate_limit_error(*, retry_after: str | None = "2", message: str = "Rate limit exceeded"):
    req = httpx.Request("POST", "https://example.test/v1/chat/completions")
    headers = {"retry-after": retry_after} if retry_after is not None else {}
    resp = httpx.Response(429, headers=headers, request=req)
    return openai.RateLimitError(message, response=resp, body={"error": {"message": message}})


def test_is_rate_limit_error_detects_openai_and_status_text():
    assert llm_retry.is_rate_limit_error(_rate_limit_error()) is True
    assert llm_retry.is_rate_limit_error(RuntimeError("HTTP 429 Too Many Requests")) is True
    assert llm_retry.is_rate_limit_error(RuntimeError("rate limit exceeded")) is True
    assert llm_retry.is_rate_limit_error(ValueError("invalid json")) is False


def test_parse_retry_after_seconds_from_header_and_missing():
    assert llm_retry.parse_retry_after_seconds(_rate_limit_error(retry_after="3")) == 3.0
    assert llm_retry.parse_retry_after_seconds(_rate_limit_error(retry_after="1.5")) == 1.5
    assert llm_retry.parse_retry_after_seconds(_rate_limit_error(retry_after=None)) is None
    assert llm_retry.parse_retry_after_seconds(RuntimeError("no header")) is None


def test_compute_backoff_delay_exponential_and_retry_after():
    # attempt 0 → base 1; attempt 1 → 2; attempt 3 → capped at 8
    assert llm_retry.compute_backoff_delay(0, base_delay=1.0, max_delay=8.0, jitter_ratio=0.0) == 1.0
    assert llm_retry.compute_backoff_delay(1, base_delay=1.0, max_delay=8.0, jitter_ratio=0.0) == 2.0
    assert llm_retry.compute_backoff_delay(3, base_delay=1.0, max_delay=8.0, jitter_ratio=0.0) == 8.0
    # Retry-After wins when larger than exponential
    assert (
        llm_retry.compute_backoff_delay(
            0, base_delay=1.0, max_delay=8.0, retry_after=5.0, jitter_ratio=0.0
        )
        == 5.0
    )


@pytest.mark.asyncio
async def test_call_with_llm_retry_respects_retry_after_then_succeeds(monkeypatch):
    sleeps: list[float] = []

    async def fake_sleep(seconds: float):
        sleeps.append(seconds)

    monkeypatch.setattr(llm_retry.asyncio, "sleep", fake_sleep)

    calls = {"n": 0}

    async def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise _rate_limit_error(retry_after="2")
        return "ok"

    result = await llm_retry.call_with_llm_retry(flaky, max_attempts=5, jitter_ratio=0.0)
    assert result == "ok"
    assert calls["n"] == 3
    assert sleeps == [2.0, 2.0]


@pytest.mark.asyncio
async def test_call_with_llm_retry_exhausts_and_reraises(monkeypatch):
    async def fake_sleep(_seconds: float):
        return None

    monkeypatch.setattr(llm_retry.asyncio, "sleep", fake_sleep)

    async def always_429():
        raise _rate_limit_error(retry_after="1")

    with pytest.raises(openai.RateLimitError):
        await llm_retry.call_with_llm_retry(always_429, max_attempts=3, jitter_ratio=0.0)


@pytest.mark.asyncio
async def test_call_with_llm_retry_does_not_retry_non_rate_limit():
    async def boom():
        raise ValueError("bad schema")

    with pytest.raises(ValueError, match="bad schema"):
        await llm_retry.call_with_llm_retry(boom, max_attempts=5)


@pytest.mark.asyncio
async def test_adaptive_semaphore_reduces_on_rate_limit_then_restores():
    gate = llm_retry.AdaptiveConcurrencyGate(initial=4, min_limit=1, restore_after_successes=2)
    assert gate.limit == 4
    await gate.note_rate_limit()
    assert gate.limit == 1
    await gate.note_success()
    assert gate.limit == 1
    await gate.note_success()
    assert gate.limit == 4
