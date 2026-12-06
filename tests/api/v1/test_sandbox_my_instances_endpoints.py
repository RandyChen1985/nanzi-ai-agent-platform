"""用户侧「我的沙箱」HTTP 端点契约：身份解析、归属失败映射与权限口径。"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.api.v1.endpoints import sandbox as sandbox_endpoints
from app.api.v1.endpoints.sandbox import (
    MySandboxActionRequest,
    list_my_sandbox_instances_endpoint,
    restart_my_sandbox_instances_endpoint,
    stop_my_sandbox_instances_endpoint,
)
from app.services.ai.runtime.agentscope.sandbox_self_service import MySandboxError

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[3]
USER_INFO = {"id": 7, "user_name": "chenxiaolong", "role": "user"}


def test_my_sandbox_endpoints_use_login_identity_not_admin_permission():
    """三个用户侧端点必须只依赖 require_api_key，绝不能挂管理权限。"""
    source = (ROOT / "app/api/v1/endpoints/sandbox.py").read_text(encoding="utf-8")
    for handler in (
        "list_my_sandbox_instances_endpoint",
        "stop_my_sandbox_instances_endpoint",
        "restart_my_sandbox_instances_endpoint",
    ):
        start = source.index(f"async def {handler}(")
        sig_end = source.index("):", start)
        signature = source[start:sig_end]
        assert "Depends(require_api_key)" in signature, f"{handler} 必须按登录身份鉴权"
        assert "SANDBOX_MANAGE_PERMISSION" not in signature, f"{handler} 不能要求管理权限"


@pytest.mark.asyncio
async def test_list_endpoint_derives_user_key_and_forwards_args(monkeypatch):
    seen: dict = {}

    async def fake_list(**kwargs):
        seen.update(kwargs)
        return {"backend": "docker", "available": True, "items": [], "counts": {"total": 0}}

    monkeypatch.setattr(sandbox_endpoints, "list_my_sandboxes_service", fake_list)
    resp = await list_my_sandbox_instances_endpoint(
        backend="auto", current_instance_id="  cae4d9109387  ", user_info=USER_INFO
    )
    assert resp.data["available"] is True
    # user_key 由登录身份解析（user_name__user_id），不接受前端传参
    assert seen["user_key"] == "chenxiaolong__7"
    assert seen["current_instance_id"] == "cae4d9109387"
    assert seen["backend"] == "auto"


@pytest.mark.asyncio
async def test_endpoints_reject_unknown_identity(monkeypatch):
    monkeypatch.setattr(sandbox_endpoints, "resolve_sandbox_user_key", lambda **_: None)
    with pytest.raises(HTTPException) as err:
        await list_my_sandbox_instances_endpoint(
            backend="auto", current_instance_id=None, user_info={}
        )
    assert err.value.status_code == 401


@pytest.mark.asyncio
async def test_stop_and_restart_map_service_errors(monkeypatch):
    async def boom(**kwargs):
        raise MySandboxError(
            "只能操作自己的沙箱",
            reason_code="sandbox_target_not_owned",
            status_code=403,
        )

    monkeypatch.setattr(sandbox_endpoints, "stop_my_sandboxes_service", boom)
    monkeypatch.setattr(sandbox_endpoints, "restart_my_sandboxes_service", boom)

    with pytest.raises(HTTPException) as stop_err:
        await stop_my_sandbox_instances_endpoint(
            body=MySandboxActionRequest(target_ids=["bbbb2222"]), user_info=USER_INFO
        )
    assert stop_err.value.status_code == 403
    assert stop_err.value.detail["reason_code"] == "sandbox_target_not_owned"
    assert "message" in stop_err.value.detail

    with pytest.raises(HTTPException) as restart_err:
        await restart_my_sandbox_instances_endpoint(
            body=MySandboxActionRequest(target_ids=["bbbb2222"]), user_info=USER_INFO
        )
    assert restart_err.value.status_code == 403


@pytest.mark.asyncio
async def test_stop_endpoint_forwards_targets_and_returns_result(monkeypatch):
    captured: dict = {}

    async def fake_stop(**kwargs):
        captured.update(kwargs)
        return {"action": "stop", "backend": "docker", "succeeded": 1, "failed": 0, "results": []}

    monkeypatch.setattr(sandbox_endpoints, "stop_my_sandboxes_service", fake_stop)
    resp = await stop_my_sandbox_instances_endpoint(
        body=MySandboxActionRequest(backend="docker", target_ids=["cae4d9109387"]),
        user_info=USER_INFO,
    )
    assert captured["user_key"] == "chenxiaolong__7"
    assert captured["target_ids"] == ["cae4d9109387"]
    assert captured["backend"] == "docker"
    assert resp.data["succeeded"] == 1


def test_action_request_defaults_to_auto_backend():
    assert MySandboxActionRequest(target_ids=["x"]).backend == "auto"
