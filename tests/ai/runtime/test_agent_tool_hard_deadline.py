"""工具流式 deadline 必须是「墙钟」约束，而不是「请求取消」。

背景（真实故障）：AgentScope 的 ``toolkit.call_tool`` 会 ``except
asyncio.CancelledError`` 后继续、正常结束；``asyncio.timeout`` 只有在取消真的
送到 ``__aexit__`` 时才转成 ``TimeoutError``。取消被吞掉时平台既不发错误片也不
落定 UI，用户看到工具卡在上限之后一直「仍在处理中」，直到容器内兜底超时或整轮
producer 看门狗（默认 600s）强杀。

这里锁住修复后的语义：无论上游是否配合取消，到点都必须产出超时错误片。
"""

from __future__ import annotations

import asyncio
import time

import pytest

pytestmark = pytest.mark.no_infrastructure


class _SwallowingNativeTool:
    """模拟吞掉取消后继续跑的工具（AgentScope toolkit 的真实行为）。"""

    name = "Bash"
    description = "fake sandbox bash"
    is_read_only = False
    is_concurrency_safe = False
    input_schema = {
        "type": "object",
        "properties": {"command": {"type": "string"}},
        "required": ["command"],
    }

    def __init__(self) -> None:
        self.released = asyncio.Event()

    def __call__(self, **kwargs):
        async def stream():
            try:
                await asyncio.sleep(30)
                yield {"type": "final"}
            except asyncio.CancelledError:
                # 关键：吞掉取消，继续等待（真实链路上是 mcp/anyio 的清理）
                try:
                    await asyncio.sleep(30)
                finally:
                    self.released.set()
                yield {"type": "interrupted"}

        return stream()


@pytest.mark.asyncio
async def test_deadline_holds_even_when_upstream_swallows_cancellation():
    from app.services.ai.runtime.agentscope.tools import (
        AgentScopeNativeApprovalTool,
    )

    native = _SwallowingNativeTool()
    tool = AgentScopeNativeApprovalTool(
        native,
        approval_mode="allow",
        timeout_seconds=0.2,
    )

    started = time.perf_counter()
    result = tool(command="sleep 30")
    if asyncio.iscoroutine(result):
        result = await result
    chunks = [chunk async for chunk in result]
    elapsed = time.perf_counter() - started

    # 修复前：取消被吞 -> asyncio.timeout 不抛 TimeoutError -> 这里会等满 30s
    assert elapsed < 5, f"deadline 没有生效，耗时 {elapsed:.1f}s"
    assert chunks, "超时必须产出一片错误结果，否则前端无法落定"
    assert chunks[-1].state.value == "error"
    text = chunks[-1].content[0].text
    assert "超时" in text or "timed out" in text


@pytest.mark.asyncio
async def test_streamed_chunks_are_still_forwarded_in_order():
    from agentscope.message import TextBlock, ToolResultState
    from agentscope.tool import ToolChunk

    from app.services.ai.runtime.agentscope.tools import (
        AgentScopeNativeApprovalTool,
    )

    class StreamingNativeTool:
        name = "probe_stream"
        description = "stream"
        is_read_only = True
        input_schema = {"type": "object", "properties": {}}

        def __call__(self, **kwargs):
            async def stream():
                for index in range(3):
                    await asyncio.sleep(0)
                    yield ToolChunk(
                        content=[TextBlock(text=f"chunk-{index}")],
                        state=ToolResultState.RUNNING,
                    )

            return stream()

    tool = AgentScopeNativeApprovalTool(
        StreamingNativeTool(),
        approval_mode="allow",
        timeout_seconds=10,
    )
    result = tool()
    if asyncio.iscoroutine(result):
        result = await result
    chunks = [chunk async for chunk in result]

    assert [chunk.content[0].text for chunk in chunks] == [
        "chunk-0",
        "chunk-1",
        "chunk-2",
    ]


@pytest.mark.asyncio
async def test_tool_exception_surfaces_as_error_chunk():
    from app.services.ai.runtime.agentscope.tools import (
        AgentScopeNativeApprovalTool,
    )

    class ExplodingNativeTool:
        name = "probe_raise"
        description = "raise"
        is_read_only = False
        input_schema = {"type": "object", "properties": {}}

        def __call__(self, **kwargs):
            async def stream():
                yield {"type": "progress"}
                raise RuntimeError("boom")

            return stream()

    tool = AgentScopeNativeApprovalTool(
        ExplodingNativeTool(),
        approval_mode="allow",
        timeout_seconds=10,
    )
    result = tool()
    if asyncio.iscoroutine(result):
        result = await result
    chunks = [chunk async for chunk in result]

    assert chunks[-1].state.value == "error"
    assert "boom" in chunks[-1].content[0].text
