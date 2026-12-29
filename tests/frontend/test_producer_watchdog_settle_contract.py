"""看门狗终态帧的前端落定契约。

后端在 producer 硬超时后补 ``{"type":"error"}`` 帧；前端必须：
1. 收到 error 帧时记下 ``status = "error"``；
2. 收尾时据此把仍挂起的工具行按 ``error`` 落定——默认 ``finalizeAllPendingStreamLogs``
   用的是 ``success``，不传就会把被强杀的工具标成绿色「成功」。
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

EMBED = Path("frontend/src/views/EmbedChat.vue")
EMBED_INTERACTIVE = Path("frontend/src/composables/embed/useEmbedInteractiveActions.ts")
EMBED_SEND = Path("frontend/src/composables/embed/useEmbedSendMessage.ts")
AGENT_DEBUG = Path("frontend/src/views/AgentDebug.vue")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_error_frame_marks_message_status():
    embed = _read(EMBED)
    interactive = _read(EMBED_INTERACTIVE)
    debug = _read(AGENT_DEBUG)

    assert "useEmbedInteractiveActions(" in embed
    assert '(msg as any).status = "error";' in interactive
    assert '(agentMsg.value as any).status = "error";' in debug


def test_stream_finalize_uses_error_settle_status():
    embed = _read(EMBED)
    interactive = _read(EMBED_INTERACTIVE)
    send = _read(EMBED_SEND)
    debug = _read(AGENT_DEBUG)

    assert "useEmbedInteractiveActions(" in embed
    assert "useEmbedSendMessage(" in embed
    # 两处恢复流（外部执行 / 权限确认）
    assert interactive.count('(msg as any).status === "error" ? "error" : "success"') == 2
    # 主流收尾
    assert (
        send.count('(agentMsg.value as any).status === "error" ? "error" : "success"')
        == 1
    )
    # 调试台收尾
    assert (
        debug.count('(agentMsg.value as any).status === "error" ? "error" : "success"')
        == 1
    )


def test_recovery_stream_error_frame_actually_hits_the_fallback_branch():
    """``dispatchAgentscopeStreamEvent`` 不认识 error（返回 false）。

    因此仅给 dispatch 分支加 status 不够——恢复流真正的 error 处理在后面的
    ``else if (data.type === "error")`` 里；漏掉它，看门狗补的帧仍然落定不了。
    """
    interactive = _read(EMBED_INTERACTIVE)
    debug = _read(AGENT_DEBUG)

    assert '} else if (data.type === "error") {\n      (msg as any).status = "error";' in interactive
    assert 'if (data.type === "error" || data.status === "error") {' in debug


def test_run_status_error_also_settles_as_error():
    """恢复流末尾的 run_status 报错时，流本身是正常结束的，也要按错误落定。"""
    for source in (_read(EMBED_INTERACTIVE), _read(EMBED_SEND), _read(AGENT_DEBUG)):
        assert 'data.status === "error" || data.status === "failed"' in source
