"""后台巡检（无操作者）遇到「上下文属性 Header」时的口径。

MCP 服务的出站 Header 可以写 ``{user.xxx}``。后台巡检没有当前用户，这些头发不出去；
但工具定义仍然值得比对，所以**不**像用户身份签名那样整体收手（``PROBE_NEEDS_USER``），
而是照常探测并在结果里如实标注「跳过了哪些头、结果仅供参考」——否则管理员只会看到
远端 401 和一句「服务连不上」，以为是服务坏了。
"""
from __future__ import annotations

import json

import pytest

import app.services.mcp.definition_probe as probe_module


def _snapshot(auth_headers: str | None) -> dict:
    return {
        "server": {
            "id": "srv-1",
            "server_name": "企微通讯录",
            "enabled_status": 1,
            "user_assertion_enabled": False,
            "auth_headers": auth_headers,
        },
        "tools": [],
    }


async def _noop_record(server_id, *, status, error=None, count_failure=False):  # noqa: ANN001
    return None


async def test_probe_reports_skipped_context_headers_without_operator(monkeypatch):
    """无操作者时跳过依赖上下文的 Header，但仍完成探测并标注。"""
    from app.services.ai.tools.mcp_client import McpClientService

    monkeypatch.setattr(
        probe_module,
        "_load_server_snapshot",
        lambda server_id: _async(_snapshot(json.dumps({"X-Tenant": "{user.dept_code}"}))),
    )
    monkeypatch.setattr(probe_module, "_record_probe_state", _noop_record)
    monkeypatch.setattr(
        McpClientService,
        "list_remote_tools",
        staticmethod(lambda *args, **kwargs: _async({})),
    )

    result = await probe_module.probe_server("srv-1")

    assert result["context_headers_skipped"] == ["X-Tenant"]
    # 探测本身照常进行（远端返回 0 工具 + 本地无工具 → 正常结束）
    assert result["status"] == probe_module.PROBE_OK


async def test_probe_failure_message_explains_skipped_context_headers(monkeypatch):
    """失败文案要带归因，避免把「缺了个头导致 401」当成服务挂了。"""
    from app.services.ai.tools.mcp_client import McpClientService

    monkeypatch.setattr(
        probe_module,
        "_load_server_snapshot",
        lambda server_id: _async(_snapshot(json.dumps({"X-Tenant": "{user.dept_code}"}))),
    )
    monkeypatch.setattr(probe_module, "_record_probe_state", _noop_record)

    async def _boom(*args, **kwargs):  # noqa: ANN002, ANN003
        raise RuntimeError("401 Unauthorized")

    monkeypatch.setattr(McpClientService, "list_remote_tools", staticmethod(_boom))

    result = await probe_module.probe_server("srv-1")

    assert result["status"] == probe_module.PROBE_UNREACHABLE
    assert "X-Tenant" in result["error"]
    assert "结果仅供参考" in result["error"]


async def test_probe_with_operator_does_not_mark_skipped(monkeypatch):
    """有操作者（页面内「立即探测」）时按他本人的属性展开，不该标成跳过。"""
    from app.services.ai.tools.mcp_client import McpClientService

    monkeypatch.setattr(
        probe_module,
        "_load_server_snapshot",
        lambda server_id: _async(_snapshot(json.dumps({"X-Tenant": "{user.dept_code}"}))),
    )
    monkeypatch.setattr(probe_module, "_record_probe_state", _noop_record)
    monkeypatch.setattr(
        McpClientService,
        "list_remote_tools",
        staticmethod(lambda *args, **kwargs: _async({})),
    )

    result = await probe_module.probe_server(
        "srv-1", user_info={"user_id": 7, "dept_code": "D001"}
    )

    assert result["context_headers_skipped"] == []


async def test_probe_without_context_headers_keeps_result_shape(monkeypatch):
    from app.services.ai.tools.mcp_client import McpClientService

    monkeypatch.setattr(
        probe_module,
        "_load_server_snapshot",
        lambda server_id: _async(_snapshot(json.dumps({"X-Env": "prod"}))),
    )
    monkeypatch.setattr(probe_module, "_record_probe_state", _noop_record)
    monkeypatch.setattr(
        McpClientService,
        "list_remote_tools",
        staticmethod(lambda *args, **kwargs: _async({})),
    )

    result = await probe_module.probe_server("srv-1")

    assert result["context_headers_skipped"] == []


def _async(value):  # noqa: ANN001, ANN202
    """把一个普通值包成协程，省掉为每个 stub 写 async def。"""
    import asyncio

    async def _runner():  # noqa: ANN202
        return value

    return _runner()


async def test_skipped_context_headers_suppress_definition_diff(monkeypatch):
    """缺头探测算出来的「远端删了工具」是假告警，一律不许落差异。

    管理员看到「远端删除了 X 个工具」会去点应用，工具就真的下线了——
    而真实原因只是巡检没有操作者身份、那个 Header 没发出去。
    """
    from app.services.ai.tools.mcp_client import McpClientService

    snapshot = _snapshot(json.dumps({"X-Tenant": "{user.dept_code}"}))
    # 本地有工具、远端（缺头后）返回 0 个 —— 正是会误判成「全被删了」的形态
    snapshot["tools"] = [
        {
            "tool_name": "srv:crm",
            "tool_description": "客户查询",
            "parameter_schema": "{}",
            "is_available": True,
            "definition_hash": "hash-1",
        }
    ]

    persisted: list = []

    async def _persist(server_id, changes, **kwargs):  # noqa: ANN001
        persisted.append(changes)
        return len(changes)

    monkeypatch.setattr(probe_module, "_load_server_snapshot", lambda sid: _async(snapshot))
    monkeypatch.setattr(probe_module, "_record_probe_state", _noop_record)
    monkeypatch.setattr(probe_module, "_persist_changes", _persist)
    class _RemoteTool:
        name = "crm"
        description = "客户查询"
        input_schema = {"type": "object", "properties": {}}
        annotations = None

    monkeypatch.setattr(
        McpClientService,
        "list_remote_tools",
        staticmethod(lambda *args, **kwargs: _async([_RemoteTool()])),
    )

    result = await probe_module.probe_server("srv-1")

    assert result["context_headers_skipped"] == ["X-Tenant"]
    assert persisted == []
    assert result["changes"] == []
    assert "跳过定义差异比对" in result["note"]


async def test_operator_missing_an_extension_field_also_suppresses_the_diff(monkeypatch):
    """有操作者但缺扩展字段时同样不许做差异比对。

    管理员自己的 extra_data 里通常没有业务用户才有的字段（如 cost_center），
    这时探测拿到的仍是工具子集；照常 diff 会算出「远端删除了这些工具」，
    管理员一点应用就真的把工具下线了。
    """
    from app.services.ai.tools.mcp_client import McpClientService

    snapshot = _snapshot(json.dumps({"X-Cost": "{user.cost_center}"}))
    snapshot["tools"] = [
        {
            "tool_name": "srv:crm",
            "tool_description": "客户查询",
            "parameter_schema": "{}",
            "is_available": True,
            "definition_hash": "hash-1",
        }
    ]
    persisted: list = []

    async def _persist(server_id, changes, **kwargs):  # noqa: ANN001
        persisted.append(changes)
        return len(changes)

    class _RemoteTool:
        name = "crm"
        description = "客户查询"
        input_schema = {"type": "object", "properties": {}}
        annotations = None

    monkeypatch.setattr(probe_module, "_load_server_snapshot", lambda sid: _async(snapshot))
    monkeypatch.setattr(probe_module, "_record_probe_state", _noop_record)
    monkeypatch.setattr(probe_module, "_persist_changes", _persist)
    monkeypatch.setattr(
        McpClientService,
        "list_remote_tools",
        staticmethod(lambda *args, **kwargs: _async([_RemoteTool()])),
    )

    # 有 user_id，但没有 cost_center
    result = await probe_module.probe_server("srv-1", user_info={"user_id": 7})

    assert result["context_headers_skipped"] == ["X-Cost"]
    assert persisted == []
    assert "跳过定义差异比对" in result["note"]
