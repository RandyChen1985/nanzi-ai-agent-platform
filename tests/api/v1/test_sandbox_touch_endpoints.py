"""沙箱状态端点叠加空闲快照 + 「保持活跃」端点契约。

用户需求（截图反馈）：浮标看不出「已经空闲多久、还剩多久」，也希望能主动续期一次。
这里锁四件事：

1. 两个 status 端点都要把空闲快照叠进响应（运行时那一层只管容器事实，投影放端点层）；
2. 快照查询失败不能让状态查询一起挂掉（拿不到计时照样要能看到「容器已运行」）；
3. 「保持活跃」只按登录身份鉴权，不挂管理权限，且只刷新计时（不建容器、不执行命令）；
4. 续期有最小间隔，连点返回 429 并给出还会等多久。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException

from app.api.v1.endpoints import sandbox as sandbox_endpoints
from app.api.v1.endpoints.sandbox import (
    get_docker_workspace_status_endpoint,
    get_k8s_workspace_status_endpoint,
    touch_docker_workspace_endpoint,
    touch_k8s_workspace_endpoint,
)

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[3]
USER_INFO = {"id": 7, "user_name": "chenxiaolong", "role": "user"}

SNAPSHOT: dict[str, Any] = {
    "idle_seconds": 192,
    "idle_seconds_left": 1608,
    "effective_idle_seconds": 1800,
    "idle_multiplier": 1.0,
    "refcount": 0,
    "busy": False,
    "last_used_at": "2026-12-06T12:00:00+00:00",
}


@pytest.fixture(autouse=True)
def _reset_touch_throttle():
    """限频表是模块级的：每个用例都从干净状态开始。"""
    sandbox_endpoints._sandbox_touch_last_at.clear()
    yield
    sandbox_endpoints._sandbox_touch_last_at.clear()


@pytest.mark.asyncio
async def test_docker_status_endpoint_merges_idle_snapshot(monkeypatch):
    seen: dict[str, Any] = {}

    async def fake_status(**kwargs):
        seen.update(kwargs)
        return {
            "status": "running",
            "running": True,
            "execution_backend": "docker",
            "workspace_id": "chenxiaolong__7",
            "container_id": "7ca8d2cbebcb",
            "started_at": "2026-12-06T11:00:00+00:00",
            "uptime_seconds": 7,
        }

    async def fake_snapshot(**kwargs):
        seen["snapshot"] = kwargs
        return dict(SNAPSHOT)

    monkeypatch.setattr(sandbox_endpoints, "docker_workspace_status_runtime", fake_status)
    monkeypatch.setattr(sandbox_endpoints, "sandbox_idle_snapshot_for_user", fake_snapshot)

    resp = await get_docker_workspace_status_endpoint(
        conversation_id="conv-1", user_info=USER_INFO
    )

    assert resp.data["status"] == "running"
    # 容器事实与空闲投影同时在：前者给「容器已运行」，后者给「还剩 26 分钟」
    assert resp.data["uptime_seconds"] == 7
    assert resp.data["idle_seconds_left"] == 1608
    assert resp.data["effective_idle_seconds"] == 1800
    assert resp.data["last_used_at"].endswith("+00:00")
    # 会话 ID 要透传给快照计算（定位「本会话那台」）
    assert seen["snapshot"]["conversation_id"] == "conv-1"
    assert seen["snapshot"]["policy"] == "docker"


@pytest.mark.asyncio
async def test_k8s_status_endpoint_merges_idle_snapshot(monkeypatch):
    async def fake_status(**kwargs):
        return {
            "status": "running",
            "running": True,
            "execution_backend": "k8s",
            "workspace_id": "chenxiaolong__7",
            "pod_name": "as-ws-chenxiaolong",
            "started_at": "2026-12-06T11:00:00+00:00",
            "uptime_seconds": 30,
        }

    async def fake_snapshot(**kwargs):
        return {**SNAPSHOT, "refcount": 1, "idle_multiplier": 2.0, "effective_idle_seconds": 3600}

    monkeypatch.setattr(sandbox_endpoints, "k8s_workspace_status_runtime", fake_status)
    monkeypatch.setattr(sandbox_endpoints, "sandbox_idle_snapshot_for_user", fake_snapshot)

    resp = await get_k8s_workspace_status_endpoint(
        conversation_id="conv-1", user_info=USER_INFO
    )

    assert resp.data["pod_name"] == "as-ws-chenxiaolong"
    assert resp.data["idle_multiplier"] == 2.0
    assert resp.data["effective_idle_seconds"] == 3600


@pytest.mark.asyncio
async def test_status_survives_when_idle_snapshot_fails(monkeypatch):
    """空闲计时拿不到（多副本 / 查询异常）时，状态查询仍要成功返回。"""

    async def fake_status(**kwargs):
        return {"status": "running", "running": True, "uptime_seconds": 5}

    async def boom(**kwargs):
        raise RuntimeError("redis down")

    monkeypatch.setattr(sandbox_endpoints, "docker_workspace_status_runtime", fake_status)
    monkeypatch.setattr(sandbox_endpoints, "sandbox_idle_snapshot_for_user", boom)

    resp = await get_docker_workspace_status_endpoint(
        conversation_id="conv-1", user_info=USER_INFO
    )
    assert resp.data["status"] == "running"
    assert "idle_seconds_left" not in resp.data


def test_touch_endpoints_use_login_identity_only():
    source = (ROOT / "app/api/v1/endpoints/sandbox.py").read_text(encoding="utf-8")
    for handler in ("touch_docker_workspace_endpoint", "touch_k8s_workspace_endpoint"):
        start = source.index(f"async def {handler}(")
        signature = source[start : source.index("):", start)]
        assert "Depends(require_api_key)" in signature
        assert "SANDBOX_MANAGE_PERMISSION" not in signature


@pytest.mark.asyncio
async def test_touch_refreshes_idle_timer(monkeypatch):
    seen: dict[str, Any] = {}

    async def fake_touch(**kwargs):
        seen.update(kwargs)
        return {
            "touched": True,
            "reason": "refreshed",
            "idle_seconds": 0,
            "idle_seconds_left": 1800,
            "effective_idle_seconds": 1800,
            "idle_multiplier": 1.0,
            "refcount": 0,
            "busy": False,
            "last_used_at": "2026-12-06T12:05:00+00:00",
        }

    monkeypatch.setattr(sandbox_endpoints, "touch_sandbox_idle_for_user", fake_touch)

    resp = await touch_docker_workspace_endpoint(user_info=USER_INFO)

    assert resp.data["touched"] is True
    assert resp.data["idle_seconds_left"] == 1800
    assert "已刷新" in resp.message
    # 只刷新计时：不建容器、不执行命令 → 运行时不接受这些参数
    assert set(seen) == {"user_id", "user_name", "user_info", "policy"}
    assert seen["policy"] == "docker"


@pytest.mark.asyncio
async def test_touch_without_running_sandbox_is_not_an_error(monkeypatch):
    """没有运行中的沙箱不是错误：文案说清楚「无需续期」即可。"""

    async def fake_touch(**kwargs):
        return {"touched": False, "reason": "no_running_sandbox", "idle_seconds": None}

    monkeypatch.setattr(sandbox_endpoints, "touch_sandbox_idle_for_user", fake_touch)

    resp = await touch_k8s_workspace_endpoint(user_info=USER_INFO)
    assert resp.data["touched"] is False
    assert "无需续期" in resp.message


@pytest.mark.asyncio
async def test_touch_is_rate_limited(monkeypatch):
    calls = {"n": 0}

    async def fake_touch(**kwargs):
        calls["n"] += 1
        return {"touched": True, "reason": "refreshed", "idle_seconds_left": 1800}

    monkeypatch.setattr(sandbox_endpoints, "touch_sandbox_idle_for_user", fake_touch)

    await touch_docker_workspace_endpoint(user_info=USER_INFO)
    with pytest.raises(HTTPException) as excinfo:
        await touch_docker_workspace_endpoint(user_info=USER_INFO)

    assert excinfo.value.status_code == 429
    detail = excinfo.value.detail
    assert detail["reason_code"] == "sandbox_touch_rate_limited"
    assert 1 <= detail["retry_after_seconds"] <= sandbox_endpoints.SANDBOX_TOUCH_MIN_INTERVAL_SECONDS
    # 被限频的那次不能真的去刷新计时
    assert calls["n"] == 1


@pytest.mark.asyncio
async def test_failed_touch_does_not_start_throttle_window(monkeypatch):
    """没刷成功（沙箱没跑）不该占用限频窗口，否则用户刚启动沙箱就点不了续期。"""

    async def fake_touch(**kwargs):
        return {"touched": False, "reason": "no_running_sandbox"}

    monkeypatch.setattr(sandbox_endpoints, "touch_sandbox_idle_for_user", fake_touch)

    await touch_docker_workspace_endpoint(user_info=USER_INFO)
    # 第二次仍然放行到运行时（没有 429）
    await touch_docker_workspace_endpoint(user_info=USER_INFO)
    assert sandbox_endpoints._sandbox_touch_last_at.get("docker:chenxiaolong__7") is None
