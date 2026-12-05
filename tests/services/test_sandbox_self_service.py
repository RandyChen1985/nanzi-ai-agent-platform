"""用户侧「我的沙箱」自助服务的归属过滤与动作边界单测。

这里钉住的都是**安全边界**：列表只能出现本人实例、动作目标必须重新核对归属、
失败一律不泄露目标是否存在。投影/排序/counts 属于展示口径，容错但要有回归。
"""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from app.services.ai.runtime.agentscope import sandbox_self_service as svc

pytestmark = pytest.mark.no_infrastructure

USER_KEY = "chenxiaolong"
OTHER_KEY = "lisi"


def _item(**overrides):
    """构造一条管理端实例记录（字段与 sandbox_admin 列表条目对齐）。"""
    base = {
        "backend": "docker",
        "id": "cae4d9109387aaaa",
        "short_id": "cae4d9109387",
        "name": "as_ws_chenxiaolong-9f3ac21d08b7",
        "workspace_id": "chenxiaolong-9f3ac21d08b7",
        "user_key": USER_KEY,
        "skill_token": "9f3ac21d08b7",
        "runtime_state": "running",
        "category": "managed",
        "in_cache": True,
        "skill_count": 12,
        "skills_enumerable": True,
        "idle_seconds_left": 1680,
        "created_at": "2026-12-05T04:19:00Z",
        "started_at": "2026-12-05T04:19:05Z",
        "age_seconds": 2760,
        "node_or_host": "Docker Daemon",
    }
    base.update(overrides)
    return base


def _patch_listing(monkeypatch, items, *, available=True, error=None, backend="docker"):
    listing = {
        "backend": backend,
        "available": available,
        "error": error,
        "items": items,
    }
    monkeypatch.setattr(svc, "list_admin_sandboxes", AsyncMock(return_value=listing))
    return listing


# ---------------------------------------------------------------------------
# 列表：归属过滤与投影
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_list_only_returns_own_sandboxes(monkeypatch):
    _patch_listing(
        monkeypatch,
        [
            _item(),
            _item(id="bbbb2222", name="as_ws_lisi-4c81e07fa2b9", user_key=OTHER_KEY),
        ],
    )
    data = await svc.list_my_sandboxes(user_key=USER_KEY)
    assert data["available"] is True
    assert len(data["items"]) == 1
    assert data["items"][0]["name"] == "as_ws_chenxiaolong-9f3ac21d08b7"
    assert data["counts"]["total"] == 1


@pytest.mark.asyncio
async def test_current_instance_marked_by_id_or_name(monkeypatch):
    _patch_listing(
        monkeypatch,
        [
            _item(),
            _item(id="dddd4444", name="as_ws_chenxiaolong-noskills", idle_seconds_left=600),
        ],
    )
    by_id = await svc.list_my_sandboxes(user_key=USER_KEY, current_instance_id="dddd4444")
    assert [it["is_current"] for it in by_id["items"] if it["id"] == "dddd4444"] == [True]
    # 按 Pod/容器名也能认（K8s 侧实例 ID 就是 Pod 名）
    by_name = await svc.list_my_sandboxes(
        user_key=USER_KEY, current_instance_id="as_ws_chenxiaolong-noskills"
    )
    assert [it["is_current"] for it in by_name["items"] if it["id"] == "dddd4444"] == [True]
    # 当前会话那台永远排第一
    assert by_name["items"][0]["id"] == "dddd4444"


@pytest.mark.asyncio
async def test_state_projection_and_actionable_flags(monkeypatch):
    _patch_listing(
        monkeypatch,
        [
            _item(),
            _item(
                id="eeee5555",
                name="as_ws_chenxiaolong-77b0c4de55a1",
                runtime_state="exited",
                in_cache=False,
                idle_seconds_left=None,
            ),
            _item(
                id="ffff6666",
                name="as_ws_chenxiaolong-aaaa",
                runtime_state="created",
                idle_seconds_left=None,
            ),
        ],
    )
    data = await svc.list_my_sandboxes(user_key=USER_KEY)
    by_id = {it["id"]: it for it in data["items"]}
    assert by_id["cae4d9109387aaaa"]["state"] == "running"
    assert by_id["eeee5555"]["state"] == "stopped"
    # 不在进程登记表 → 未受管（用户能理解成「没人管但还占着」）
    assert by_id["eeee5555"]["unmanaged"] is True
    # 建好没起网关 → 启动中
    assert by_id["ffff6666"]["state"] == "pending"
    assert data["counts"]["running"] == 1
    assert data["counts"]["stopped"] == 1
    assert data["counts"]["pending"] == 1


@pytest.mark.asyncio
async def test_idle_overdue_and_needs_cleanup(monkeypatch):
    _patch_listing(
        monkeypatch,
        [
            _item(),
            _item(id="stale1", name="as_ws_chenxiaolong-noskills", idle_seconds_left=-120),
            _item(
                id="gone1",
                name="as_ws_chenxiaolong-old",
                runtime_state="exited",
                idle_seconds_left=None,
            ),
        ],
    )
    data = await svc.list_my_sandboxes(user_key=USER_KEY)
    by_id = {it["id"]: it for it in data["items"]}
    assert by_id["stale1"]["idle_overdue"] is True
    assert by_id["cae4d9109387aaaa"]["idle_overdue"] is False
    # 待清理 = 超时空闲的 + 已停止残留
    assert data["counts"]["needs_cleanup"] == 2


@pytest.mark.asyncio
async def test_k8s_terminating_counts_as_pending(monkeypatch):
    # sandbox_admin 对带 deletionTimestamp 的 Pod 会把 runtime_state 写成 Terminating
    # （phase 仍是 Running），所以这里按真实形态构造，而不是另加一个标记字段
    _patch_listing(
        monkeypatch,
        [
            _item(
                backend="k8s",
                id="as-ws-chenxiaolong-9f3ac21d08b7",
                name="as-ws-chenxiaolong-9f3ac21d08b7",
                runtime_state="Terminating",
                idle_seconds_left=None,
            )
        ],
        backend="k8s",
    )
    data = await svc.list_my_sandboxes(user_key=USER_KEY, backend="k8s")
    assert data["items"][0]["state"] == "pending"
    assert data["backend"] == "k8s"


@pytest.mark.asyncio
async def test_backend_unavailable_is_reported_not_raised(monkeypatch):
    _patch_listing(monkeypatch, [], available=False, error="无法连接 Docker Daemon：x")
    data = await svc.list_my_sandboxes(user_key=USER_KEY)
    assert data["available"] is False
    assert "Docker" in data["error"]
    assert data["items"] == []
    assert data["counts"]["total"] == 0


# ---------------------------------------------------------------------------
# 动作：归属核对（安全边界）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_stop_rejects_foreign_target_without_touching_backend(monkeypatch):
    _patch_listing(
        monkeypatch,
        [
            _item(),
            _item(id="bbbb2222", name="as_ws_lisi-4c81e07fa2b9", user_key=OTHER_KEY),
        ],
    )
    kill = AsyncMock()
    monkeypatch.setattr(svc, "kill_admin_sandboxes", kill)

    with pytest.raises(svc.MySandboxError) as err:
        await svc.stop_my_sandboxes(user_key=USER_KEY, target_ids=["bbbb2222"])
    assert err.value.status_code == 403
    assert err.value.reason_code == "sandbox_target_not_owned"
    kill.assert_not_awaited()


@pytest.mark.asyncio
async def test_stop_rejects_mixed_batch_when_one_target_is_foreign(monkeypatch):
    _patch_listing(
        monkeypatch,
        [
            _item(),
            _item(id="bbbb2222", name="as_ws_lisi-4c81e07fa2b9", user_key=OTHER_KEY),
        ],
    )
    kill = AsyncMock()
    monkeypatch.setattr(svc, "kill_admin_sandboxes", kill)
    with pytest.raises(svc.MySandboxError):
        await svc.stop_my_sandboxes(
            user_key=USER_KEY, target_ids=["cae4d9109387aaaa", "bbbb2222"]
        )
    # 混批里只要有一台不是自己的，整批都不执行（避免「部分成功」让用户以为清干净了）
    kill.assert_not_awaited()


@pytest.mark.asyncio
async def test_stop_accepts_name_alias_and_forwards_canonical_ids(monkeypatch):
    _patch_listing(monkeypatch, [_item()])
    kill = AsyncMock(return_value={"backend": "docker", "succeeded": 1, "failed": 0, "results": []})
    monkeypatch.setattr(svc, "kill_admin_sandboxes", kill)

    data = await svc.stop_my_sandboxes(
        user_key=USER_KEY, target_ids=["as_ws_chenxiaolong-9f3ac21d08b7"]
    )
    kill.assert_awaited_once()
    assert kill.await_args.kwargs["target_ids"] == ["cae4d9109387aaaa"]
    assert data["action"] == "stop"
    assert data["succeeded"] == 1


@pytest.mark.asyncio
async def test_restart_forwards_to_restart_backend(monkeypatch):
    _patch_listing(monkeypatch, [_item()])
    restart = AsyncMock(return_value={"backend": "docker", "succeeded": 1, "failed": 0, "results": []})
    monkeypatch.setattr(svc, "restart_admin_sandboxes", restart)
    data = await svc.restart_my_sandboxes(user_key=USER_KEY, target_ids=["cae4d9109387aaaa"])
    restart.assert_awaited_once()
    assert data["action"] == "restart"


@pytest.mark.asyncio
async def test_empty_and_oversized_targets_rejected(monkeypatch):
    _patch_listing(monkeypatch, [_item()])
    with pytest.raises(svc.MySandboxError) as empty:
        await svc.stop_my_sandboxes(user_key=USER_KEY, target_ids=["", "   "])
    assert empty.value.status_code == 400
    assert empty.value.reason_code == "sandbox_target_required"

    too_many = [f"id{i}" for i in range(svc.MY_SANDBOX_BATCH_MAX_TARGETS + 1)]
    with pytest.raises(svc.MySandboxError) as oversized:
        await svc.stop_my_sandboxes(user_key=USER_KEY, target_ids=too_many)
    assert oversized.value.status_code == 400
    assert oversized.value.reason_code == "sandbox_target_too_many"


@pytest.mark.asyncio
async def test_action_requires_available_backend(monkeypatch):
    _patch_listing(monkeypatch, [], available=False, error="k8s 命名空间不可读")
    with pytest.raises(svc.MySandboxError) as err:
        await svc.stop_my_sandboxes(user_key=USER_KEY, target_ids=["cae4d9109387aaaa"])
    assert err.value.status_code == 503
    assert err.value.reason_code == "sandbox_backend_unavailable"


# ---------------------------------------------------------------------------
# 短 ID 别名与容错匹配（UI 上展示的是短 ID）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_stop_accepts_short_id_alias(monkeypatch):
    _patch_listing(monkeypatch, [_item()])
    kill = AsyncMock(return_value={"backend": "docker", "succeeded": 1, "failed": 0, "results": []})
    monkeypatch.setattr(svc, "kill_admin_sandboxes", kill)
    await svc.stop_my_sandboxes(user_key=USER_KEY, target_ids=["cae4d9109387"])
    assert kill.await_args.kwargs["target_ids"] == ["cae4d9109387aaaa"]


@pytest.mark.asyncio
async def test_short_id_alias_never_authorizes_foreign_instance(monkeypatch):
    _patch_listing(
        monkeypatch,
        [
            _item(),
            _item(
                id="bbbb2222cccc",
                short_id="bbbb2222cccc",
                name="as_ws_lisi-4c81e07fa2b9",
                user_key=OTHER_KEY,
            ),
        ],
    )
    kill = AsyncMock()
    monkeypatch.setattr(svc, "kill_admin_sandboxes", kill)
    with pytest.raises(svc.MySandboxError) as err:
        await svc.stop_my_sandboxes(user_key=USER_KEY, target_ids=["bbbb2222cccc"])
    assert err.value.status_code == 403
    kill.assert_not_awaited()


@pytest.mark.asyncio
async def test_current_instance_matched_by_short_id(monkeypatch):
    _patch_listing(monkeypatch, [_item()])
    data = await svc.list_my_sandboxes(user_key=USER_KEY, current_instance_id="cae4d9109387")
    assert data["items"][0]["is_current"] is True
    # 太短的值不参与前缀匹配，避免误标
    too_short = await svc.list_my_sandboxes(user_key=USER_KEY, current_instance_id="cae4d9")
    assert too_short["items"][0]["is_current"] is False


@pytest.mark.asyncio
async def test_non_sandbox_policy_reported_as_unavailable(monkeypatch):
    """local/e2b/ssh 策略下 sandbox_admin 抛的可预期异常必须收成 available=False。"""
    from app.services.ai.runtime.agentscope.sandbox_admin import SandboxAdminTargetError

    monkeypatch.setattr(
        svc,
        "list_admin_sandboxes",
        AsyncMock(
            side_effect=SandboxAdminTargetError(
                "当前沙箱策略为 local，仅 docker 或 k8s 策略支持管理沙箱实例。",
                status_code=409,
            )
        ),
    )
    data = await svc.list_my_sandboxes(user_key=USER_KEY)
    assert data["available"] is False
    assert "local" in data["error"]
    assert data["items"] == []


@pytest.mark.asyncio
async def test_non_sandbox_policy_raises_business_error_on_action(monkeypatch):
    from app.services.ai.runtime.agentscope.sandbox_admin import SandboxAdminTargetError

    monkeypatch.setattr(
        svc,
        "list_admin_sandboxes",
        AsyncMock(
            side_effect=SandboxAdminTargetError(
                "当前沙箱策略为 local，仅 docker 或 k8s 策略支持管理沙箱实例。",
                status_code=409,
            )
        ),
    )
    with pytest.raises(svc.MySandboxError) as err:
        await svc.stop_my_sandboxes(user_key=USER_KEY, target_ids=["cae4d9109387aaaa"])
    assert err.value.status_code == 409
    assert err.value.reason_code == "sandbox_backend_unavailable"


# ---------------------------------------------------------------------------
# Review 补强：孤儿纳入待清理、Unknown 归 pending、UID 别名、当前实例兜底
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_unmanaged_running_counts_as_needing_cleanup(monkeypatch):
    """主服务重启遗留的孤儿容器（in_cache=False，没有空闲剩余）也算待清理。"""
    _patch_listing(
        monkeypatch,
        [
            _item(),
            _item(
                id="orphan01",
                name="as_ws_chenxiaolong-noskills",
                in_cache=False,
                idle_seconds_left=None,
            ),
        ],
    )
    data = await svc.list_my_sandboxes(user_key=USER_KEY)
    assert data["items"][1]["unmanaged"] is True
    assert data["items"][1]["idle_overdue"] is False
    assert data["counts"]["needs_cleanup"] == 1


@pytest.mark.asyncio
async def test_k8s_unknown_phase_is_not_reported_as_stopped(monkeypatch):
    _patch_listing(
        monkeypatch,
        [
            _item(
                backend="k8s",
                id="as-ws-chenxiaolong-9f3ac21d08b7",
                name="as-ws-chenxiaolong-9f3ac21d08b7",
                runtime_state="Unknown",
                idle_seconds_left=None,
            )
        ],
        backend="k8s",
    )
    data = await svc.list_my_sandboxes(user_key=USER_KEY, backend="k8s")
    # 节点失联时 Pod 可能仍在跑，不能报「已停止」让人以为资源已释放
    assert data["items"][0]["state"] == "pending"
    assert data["counts"]["stopped"] == 0


@pytest.mark.asyncio
async def test_stop_accepts_k8s_pod_uid_alias(monkeypatch):
    _patch_listing(
        monkeypatch,
        [
            _item(
                backend="k8s",
                id="as-ws-chenxiaolong-9f3ac21d08b7",
                short_id="0123456789ab",
                uid="0123456789abcdef0123456789abcdef",
                name="as-ws-chenxiaolong-9f3ac21d08b7",
            )
        ],
        backend="k8s",
    )
    kill = AsyncMock(return_value={"backend": "k8s", "succeeded": 1, "failed": 0, "results": []})
    monkeypatch.setattr(svc, "kill_admin_sandboxes", kill)
    await svc.stop_my_sandboxes(
        user_key=USER_KEY, backend="k8s", target_ids=["0123456789abcdef0123456789abcdef"]
    )
    assert kill.await_args.kwargs["target_ids"] == ["as-ws-chenxiaolong-9f3ac21d08b7"]


@pytest.mark.asyncio
async def test_current_instance_cannot_be_stopped_when_declared(monkeypatch):
    """调用方声明了当前会话那台时，服务端必须拒绝，不能只靠前端禁用按钮。"""
    _patch_listing(monkeypatch, [_item()])
    kill = AsyncMock(return_value={"backend": "docker", "succeeded": 1, "failed": 0, "results": []})
    monkeypatch.setattr(svc, "kill_admin_sandboxes", kill)
    with pytest.raises(svc.MySandboxError) as err:
        await svc.stop_my_sandboxes(
            user_key=USER_KEY,
            target_ids=["cae4d9109387aaaa"],
            current_instance_id="cae4d9109387aaaa",
        )
    assert err.value.status_code == 409
    assert err.value.reason_code == "sandbox_target_in_use"
    kill.assert_not_awaited()

    # 停其它沙箱不受影响
    _patch_listing(
        monkeypatch,
        [_item(), _item(id="other001", name="as_ws_chenxiaolong-noskills")],
    )
    await svc.stop_my_sandboxes(
        user_key=USER_KEY,
        target_ids=["other001"],
        current_instance_id="cae4d9109387aaaa",
    )
    assert kill.await_args.kwargs["target_ids"] == ["other001"]


@pytest.mark.asyncio
async def test_duplicate_id_and_name_targets_dedup_to_one(monkeypatch):
    _patch_listing(monkeypatch, [_item()])
    kill = AsyncMock(return_value={"backend": "docker", "succeeded": 1, "failed": 0, "results": []})
    monkeypatch.setattr(svc, "kill_admin_sandboxes", kill)
    await svc.stop_my_sandboxes(
        user_key=USER_KEY,
        target_ids=["cae4d9109387aaaa", "as_ws_chenxiaolong-9f3ac21d08b7", "cae4d9109387"],
    )
    assert kill.await_args.kwargs["target_ids"] == ["cae4d9109387aaaa"]
