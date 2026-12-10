"""含 ``{user.xxx}`` 的出站 Header 必须按「展开值」分池会话，不能跨用户复用连接。

SSE / streamable HTTP 的 Header 在建连那一刻就冻结了，而 ``get_session`` 命中缓存时
直接忽略新传入的 headers。如果这类服务沿用服务级 session key，第一个用户的
``X-Tenant`` / ``nanzi-user`` 会被后面所有用户用着——回收只在空闲 300 秒后触发，
调用不断的话串号根本没有时间上限。

这一组钉住 ``call_remote_tool`` 与 ``list_remote_tools`` 的分池行为。
"""
from __future__ import annotations

import json

import pytest

import app.services.ai.tools.mcp_client as mcp_client_module
from app.services.ai.tools.mcp_client import McpClientService

pytestmark = pytest.mark.no_infrastructure


class _StopHere(RuntimeError):
    """在 get_session 里打断调用：只关心它收到的 session_key 与 headers。"""


def _server_stub(**overrides):
    values = {
        "id": "srv-1",
        "server_name": "企微通讯录",
        "auth_headers": json.dumps({"X-Tenant": "{user.dept_code}", "X-Env": "prod"}),
        "credential_mode": "static",
        "enabled_status": 1,
        "scope": "global",
        "user_assertion_enabled": False,
        "user_assertion_header": "X-Nanzi-User-Assertion",
        "user_assertion_audience": None,
        "user_assertion_key_id": None,
        "fixed_token_encrypted": None,
    }
    values.update(overrides)
    return type("McpServerStub", (), values)()


def _user(user_id: int, dept: str) -> dict:
    return {"user_id": user_id, "user_name": f"u{user_id}", "dept_code": dept}


def _install(monkeypatch, server):
    """桩掉网络与凭据中心，记录每次 get_session 的入参。"""
    calls: list[dict] = []

    async def _load_server(server_id):
        return server

    async def _no_bindings(_server, headers, **kwargs):
        # 没有凭据绑定：不影响分池逻辑
        used = kwargs.get("used")
        if isinstance(used, dict):
            used.clear()
        return dict(headers)

    async def _get_session(_cls_or_self, server_id, **kwargs):
        calls.append({"server_id": server_id, **kwargs})
        raise _StopHere("captured")

    monkeypatch.setattr(McpClientService, "_load_server", classmethod(lambda cls, sid: _load_server(sid)))
    monkeypatch.setattr(mcp_client_module, "apply_mcp_bindings", _no_bindings)
    monkeypatch.setattr(McpClientService, "get_session", classmethod(_get_session))
    return calls


async def _capture_user(monkeypatch, user_info):
    server = _server_stub()
    calls = _install(monkeypatch, server)
    with pytest.raises(_StopHere):
        await McpClientService.call_remote_tool(
            "srv-1", "crm:query", {"id": 1}, user_info=user_info
        )
    assert len(calls) == 1
    return calls[0]


async def test_different_users_get_different_session_keys_and_headers(monkeypatch):
    alice = await _capture_user(monkeypatch, _user(1, "D001"))
    bob = await _capture_user(monkeypatch, _user(2, "D002"))

    # 展开值逐用户不同 → 必须分池，否则 Bob 会复用 Alice 的连接（远端看到 D001）
    assert alice["auth_headers"]["X-Tenant"] == "D001"
    assert bob["auth_headers"]["X-Tenant"] == "D002"
    assert alice["session_key"] != bob["session_key"]
    assert alice["session_key"].startswith("srv-1:ctxhdr:")
    assert bob["session_key"].startswith("srv-1:ctxhdr:")


async def test_same_user_reuses_the_same_pool(monkeypatch):
    """同一用户属性没变就该复用连接，否则每次工具调用都重建一次 SSE 握手。"""
    first = await _capture_user(monkeypatch, _user(1, "D001"))
    second = await _capture_user(monkeypatch, _user(1, "D001"))

    assert first["session_key"] == second["session_key"]


async def test_changed_attribute_moves_to_a_new_pool(monkeypatch):
    """换部门后属性值变了，指纹必须跟着变——旧连接不能再顶着他的新身份发请求。"""
    before = await _capture_user(monkeypatch, _user(1, "D001"))
    after = await _capture_user(monkeypatch, _user(1, "D009"))

    assert before["session_key"] != after["session_key"]


async def test_server_without_context_headers_keeps_shared_pool(monkeypatch):
    """没配上下文属性的服务保持原来的服务级共享连接池，不受本次改动影响。"""
    server = _server_stub(auth_headers=json.dumps({"X-Env": "prod"}))
    calls = _install(monkeypatch, server)

    with pytest.raises(_StopHere):
        await McpClientService.call_remote_tool(
            "srv-1", "crm:query", {"id": 1}, user_info=_user(1, "D001")
        )

    assert calls[0]["session_key"] == "srv-1"


async def test_missing_attribute_shares_pool_but_drops_the_header(monkeypatch):
    """两人都缺同一个属性时都跳过该头，指纹相同、共享连接也安全（都不带这个头）。"""
    server = _server_stub()
    calls = _install(monkeypatch, server)

    for user_id in (1, 2):
        calls.clear()
        with pytest.raises(_StopHere):
            await McpClientService.call_remote_tool(
                "srv-1",
                "crm:query",
                {"id": 1},
                user_info={"user_id": user_id},
            )
        assert "X-Tenant" not in calls[0]["auth_headers"]
        assert calls[0]["session_key"].startswith("srv-1:ctxhdr:")


async def test_context_scoped_sessions_expire_sooner_than_shared_ones(monkeypatch):
    """按用户分池的连接要有更短的空闲阈值。

    普通服务级会话只有一条，300 秒无所谓；而 `:ctxhdr:` 的数量随
    「在线用户 × 服务数」增长，同一个阈值会让几百条 SSE 连接常驻。
    """
    import time as _time

    from app.services.ai.tools.mcp_client import (
        CONTEXT_SESSION_IDLE_SECONDS,
        McpClientService,
    )

    class _Session:
        def __init__(self, idle_seconds):
            self.last_used_at = _time.time() - idle_seconds
            self._active_requests = 0
            self.closed = False

        async def close(self):
            self.closed = True

    ctx_session = _Session(CONTEXT_SESSION_IDLE_SECONDS + 30)   # 180s 空闲
    shared_session = _Session(CONTEXT_SESSION_IDLE_SECONDS + 30)

    McpClientService._sessions.clear()
    McpClientService._sessions["srv-1:ctxhdr:abcd"] = ctx_session
    McpClientService._sessions["srv-1"] = shared_session
    try:
        await McpClientService._sweep_idle_sessions(idle_seconds=300.0)
        # 分池连接被回收；服务级共享连接还在（未到 300 秒）
        assert ctx_session.closed is True
        assert shared_session.closed is False
        assert "srv-1:ctxhdr:abcd" not in McpClientService._sessions
        assert "srv-1" in McpClientService._sessions
    finally:
        McpClientService._sessions.clear()
