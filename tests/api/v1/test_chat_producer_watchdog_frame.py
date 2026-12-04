"""producer 看门狗强杀时必须给客户端补终态错误帧。

历史缺口：看门狗超时只 ``producer_task.cancel()`` + 释放会话锁，队列里什么都
不放。若 producer 卡在不可取消的 await 上，SSE 会一直下发 keepalive，前端既
收不到 ``done`` 也收不到 ``error``，工具卡永远停在「仍在处理中」；即使流后来
断掉，收尾也按默认 ``success`` 落定，卡片变绿。这里锁住「帧一定进队列」这一
半，前端落定语义由 ``frontend/src/utils/agentscopeSseHandlers.ts`` 与契约测试守住。
"""

from __future__ import annotations

import asyncio

import pytest

pytestmark = pytest.mark.no_infrastructure


@pytest.mark.asyncio
async def test_watchdog_timeout_enqueues_terminal_error_frame():
    from app.api.v1.endpoints.chat import _emit_producer_watchdog_timeout_frame

    queue: asyncio.Queue = asyncio.Queue()

    await _emit_producer_watchdog_timeout_frame(
        queue,
        hard_timeout=600,
        conversation_id="conv-1",
    )

    tag, payload = queue.get_nowait()
    assert tag == "error"
    assert isinstance(payload, RuntimeError)
    text = str(payload)
    assert "600" in text
    assert "强制终止" in text
    # SSE 侧会用 sanitize_error_text 处理；这里确认它不是空串
    assert text.strip()


@pytest.mark.asyncio
async def test_watchdog_timeout_frame_is_single_and_queue_never_blocks():
    """看门狗只补一帧；无界队列上 put_nowait 不应抛 QueueFull。"""
    from app.api.v1.endpoints.chat import _emit_producer_watchdog_timeout_frame

    queue: asyncio.Queue = asyncio.Queue()
    await _emit_producer_watchdog_timeout_frame(
        queue,
        hard_timeout=60,
        conversation_id=None,
        label="resume",
    )

    assert queue.qsize() == 1
