"""用户视角的「我的沙箱」列表与自助治理服务。

与管理端 :mod:`sandbox_admin` 共用同一套实时采集（Docker 标签扫描 / K8s 命名空间
列举），差异只在于**视角**与**可做的动作**：

1. **归属硬过滤**：只返回 ``user_key`` 与当前登录用户一致的项目。任何停止/重启目标
   在动真格之前都会重新做一次归属核对，请求里混进他人的实例 ID 一律 403，且错误文案
   不透露目标是否存在（避免拿这个接口探测别人的沙箱名）。
2. **不暴露运维术语**：``zombie`` / ``orphan`` / ``managed`` 是给管理员排查用的，用户
   侧统一转成 ``running`` / ``stopped`` / ``pending``，再补两个用户能理解且可行动的
   标记：``idle_overdue``（空闲已超阈值仍在跑，回收可能没命中）与 ``unmanaged``
   （不在进程登记表里，通常是主服务重启或别的副本留下的）。
3. **动作收敛**：只允许「停止（销毁运行壳，工作区文件保留）」与「重启（销毁后下次
   按需重建）」。批量清理僵死、日志查看等运维动作仍归管理端。

为什么不直接给用户开放 ``/admin/sandbox/instances``：那个接口按 ``element:system:config_save``
授权且返回全平台实例，普通用户既不该看到别人的沙箱，也不该有 Kill 任意容器的能力。
"""
from __future__ import annotations

import logging
from typing import Any

from app.services.ai.runtime.agentscope.sandbox_admin import (
    SandboxAdminTargetError,
    kill_admin_sandboxes,
    list_admin_sandboxes,
    restart_admin_sandboxes,
)

logger = logging.getLogger(__name__)

#: 单次批量停止/重启允许的最大目标数（与用户侧 UI 的量级对齐，防止误传全量）。
MY_SANDBOX_BATCH_MAX_TARGETS = 50

#: Docker 容器状态 → 用户侧状态。``created`` 是「已建好但还没起网关」，对用户就是启动中。
_DOCKER_STATE_MAP = {
    "running": "running",
    "created": "pending",
    "restarting": "pending",
    "paused": "stopped",
    "exited": "stopped",
    "dead": "stopped",
    "removing": "pending",
}

#: K8s Pod phase → 用户侧状态。
_K8S_STATE_MAP = {
    "running": "running",
    "pending": "pending",
    "terminating": "pending",
    "succeeded": "stopped",
    "failed": "stopped",
    # Unknown 通常是节点失联 / kubelet 心跳中断：Pod 可能仍在跑，算 stopped 会让
    # 用户以为资源已释放，归到 pending（前端按 runtime_state 显示「状态未知」）
    "unknown": "pending",
}


class MySandboxError(Exception):
    """用户侧沙箱操作的可预期失败（鉴权、归属、参数、后端不可用）。"""

    def __init__(self, message: str, *, reason_code: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.user_message = message
        self.status_code = status_code


def _user_state(backend: str, runtime_state: str) -> str:
    """把后端运行时状态折成用户侧三态。

    K8s 侧 ``sandbox_admin`` 会把带 deletionTimestamp 的 Pod 的 ``runtime_state``
    写成 ``Terminating``（phase 仍是 Running），所以这里按 runtime_state 判定即可，
    不需要额外的 deleting 标记。
    """
    raw = str(runtime_state or "").strip().lower()
    table = _K8S_STATE_MAP if backend == "k8s" else _DOCKER_STATE_MAP
    return table.get(raw, "stopped")


#: 12 位短 ID 的可匹配下限：Docker 短 ID 与 Pod UID 前 12 位，碰撞概率可忽略。
_SHORT_ID_MIN_LEN = 12


def _is_current_instance(
    current: str | None, *, item_id: str, item_name: str, short_id: str
) -> bool:
    """判断「当前会话用的就是这一台」。

    这里只在**展示层**用，容错优先：状态接口历史上既出现过完整容器 ID、也出现过 Pod 名，
    前端两个都可能传上来，再加上 UI 上显眼展示的是 12 位短 ID，所以除了精确匹配，
    还接受「传入值是短 ID 前缀」这一种形态。归属鉴权不走这里（见 ``_owned_targets``）。
    """
    value = str(current or "").strip()
    if not value:
        return False
    if value in {item_id, item_name, short_id}:
        return True
    if len(value) < _SHORT_ID_MIN_LEN:
        return False
    return item_id.startswith(value) or short_id.startswith(value)


def _project_item(item: dict[str, Any], *, current_instance_id: str | None) -> dict[str, Any]:
    """把一条管理端实例记录投影成用户侧条目（丢弃运维字段，补可行动标记）。"""
    backend = str(item.get("backend") or "docker")
    runtime_state = str(item.get("runtime_state") or "")
    state = _user_state(backend, runtime_state)
    instance_id = str(item.get("id") or "")
    name = str(item.get("name") or "")
    idle_left = item.get("idle_seconds_left")
    idle_left_value = int(idle_left) if isinstance(idle_left, (int, float)) else None
    short_id = str(item.get("short_id") or instance_id[:12])
    current = _is_current_instance(
        current_instance_id, item_id=instance_id, item_name=name, short_id=short_id
    )
    return {
        "id": instance_id,
        "name": name,
        "short_id": short_id,
        "backend": backend,
        "state": state,
        "runtime_state": runtime_state,
        "workspace_id": item.get("workspace_id") or "",
        "skill_token": item.get("skill_token") or "",
        "skills_count": int(item.get("skill_count") or 0),
        "skills_enumerable": bool(item.get("skills_enumerable", True)),
        "is_current": current,
        # 空闲剩余秒数：只有仍被进程登记表管着的实例才有（未受管实例无处可算）
        "idle_seconds_left": idle_left_value,
        # 运行中 + 剩余 <= 0：回收器本该收走却没动它，是「需要人看一眼」的强信号
        "idle_overdue": state == "running" and idle_left_value is not None and idle_left_value <= 0,
        # 不在进程登记表里：主服务重启或别的副本留下，仍占资源但当前没人管
        "unmanaged": not bool(item.get("in_cache")),
        "created_at": item.get("created_at"),
        "started_at": item.get("started_at"),
        "age_seconds": item.get("age_seconds"),
        "node_or_host": item.get("node_or_host") or "",
    }


def _sort_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """当前会话那台永远第一；其余运行中在前、已停止在后，同组内新的在前。"""

    def rank(item: dict[str, Any]) -> tuple[int, int, float]:
        state_order = {"running": 0, "pending": 1, "stopped": 2}.get(str(item.get("state")), 3)
        age = item.get("age_seconds")
        age_value = float(age) if isinstance(age, (int, float)) else 0.0
        return (0 if item.get("is_current") else 1, state_order, age_value)

    return sorted(items, key=rank)


def _build_counts(items: list[dict[str, Any]]) -> dict[str, int]:
    running = sum(1 for it in items if it.get("state") == "running")
    stopped = sum(1 for it in items if it.get("state") == "stopped")
    pending = sum(1 for it in items if it.get("state") == "pending")
    # 「待清理」= 用户点一下就能释放资源的三类：
    #   ① 已停止的残留；
    #   ② 空闲超阈值仍在跑的（回收没命中）；
    #   ③ 运行中但不在进程登记表的孤儿——主服务重启 / 多副本后最常见，若不纳入，
    #      用户手里几台孤儿容器跑着，KPI 却显示「待清理 0 台」，与治理目标相悖。
    needs_cleanup = stopped + sum(
        1
        for it in items
        if it.get("state") == "running"
        and (it.get("idle_overdue") or it.get("unmanaged"))
    )
    return {
        "total": len(items),
        "running": running,
        "pending": pending,
        "stopped": stopped,
        "needs_cleanup": needs_cleanup,
    }


async def list_my_sandboxes(
    *,
    user_key: str,
    backend: str | None = None,
    current_instance_id: str | None = None,
) -> dict[str, Any]:
    """列出当前用户自己的全部沙箱；后端不可用时返回 ``available=False`` 而不是抛错。

    列表页要能自己渲染「后端连不上」的提示，所以这里把管理端 ``available/error``
    原样透出，不升级成异常。
    """
    try:
        listing = await list_admin_sandboxes(backend=backend, include_stats=False)
    except SandboxAdminTargetError as exc:
        # 非 docker/k8s 策略（local/e2b/ssh）或非法 backend 参数：这是可预期的
        # 「当前环境没有可管理的沙箱」，列表就该显示成不可用，而不是 500
        return {
            "backend": "",
            "available": False,
            "error": str(exc),
            "current_instance_id": current_instance_id or None,
            "items": [],
            "counts": {"total": 0, "running": 0, "pending": 0, "stopped": 0, "needs_cleanup": 0},
        }
    resolved = str(listing.get("backend") or "")
    payload: dict[str, Any] = {
        "backend": resolved,
        "available": bool(listing.get("available")),
        "error": listing.get("error"),
        "current_instance_id": current_instance_id or None,
        "items": [],
        "counts": {"total": 0, "running": 0, "pending": 0, "stopped": 0, "needs_cleanup": 0},
    }
    if not listing.get("available"):
        return payload

    items = [
        _project_item(item, current_instance_id=current_instance_id)
        for item in listing.get("items") or []
        if isinstance(item, dict) and str(item.get("user_key") or "") == user_key
    ]
    items = _sort_items(items)
    payload["items"] = items
    payload["counts"] = _build_counts(items)
    return payload


async def _owned_targets(
    *,
    user_key: str,
    backend: str | None,
    target_ids: list[str],
) -> tuple[str, list[str], list[dict[str, Any]]]:
    """校验目标全部属于当前用户。

    返回 ``(resolved_backend, 规范目标 ID 列表, 这些目标的原始实例记录)``——把实例记录
    一并带出来，动作路径就不必为了「当前会话那台」的兜底再扫一次容器/Pod 列表。
    

    归属核对走与列表同一份实时采集：**不信任前端传来的任何东西**，只认「此刻确实存在
    且 user_key 匹配」的实例。任何不在集合里的目标直接 403，且不区分「不存在」与
    「是别人的」。
    """
    requested = [str(t or "").strip() for t in target_ids]
    requested = [t for t in dict.fromkeys(requested) if t]
    if not requested:
        raise MySandboxError(
            "请先选择要操作的沙箱", reason_code="sandbox_target_required", status_code=400
        )
    if len(requested) > MY_SANDBOX_BATCH_MAX_TARGETS:
        raise MySandboxError(
            f"单次最多操作 {MY_SANDBOX_BATCH_MAX_TARGETS} 台沙箱",
            reason_code="sandbox_target_too_many",
            status_code=400,
        )

    try:
        listing = await list_admin_sandboxes(backend=backend, include_stats=False)
    except SandboxAdminTargetError as exc:
        raise MySandboxError(
            str(exc),
            reason_code="sandbox_backend_unavailable",
            status_code=exc.status_code,
        ) from exc
    if not listing.get("available"):
        raise MySandboxError(
            listing.get("error") or "沙箱后端当前不可用，请稍后重试",
            reason_code="sandbox_backend_unavailable",
            status_code=503,
        )
    resolved = str(listing.get("backend") or "")
    owned: dict[str, str] = {}
    owned_items: dict[str, dict[str, Any]] = {}
    for item in listing.get("items") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("user_key") or "") != user_key:
            continue
        canonical = str(item.get("id") or "")
        if not canonical:
            continue
        owned[canonical] = canonical
        owned_items.setdefault(canonical, item)
        name = str(item.get("name") or "")
        if name:
            owned[name] = canonical
        short_id = str(item.get("short_id") or "") or canonical[:12]
        # 短 ID 只是别名，指向同一台；UI 卡片上显示的就是它
        if short_id and short_id not in owned:
            owned[short_id] = canonical
        uid = str(item.get("uid") or "")
        if uid and uid not in owned:
            owned[uid] = canonical

    rejected = [t for t in requested if t not in owned]
    if rejected:
        # 不把请求里的原始字符串写进日志：它由调用方完全控制（可能很长或含换行），
        # 只记数量足够定位问题，也避免日志注入
        logger.warning(
            "[sandbox-self-service] 拒绝非本人沙箱操作 user_key=%s rejected_count=%d",
            user_key,
            len(rejected),
        )
        raise MySandboxError(
            "只能操作自己的沙箱",
            reason_code="sandbox_target_not_owned",
            status_code=403,
        )
    allowed = list(dict.fromkeys(owned[t] for t in requested))
    return resolved, allowed, [owned_items[cid] for cid in allowed if cid in owned_items]


def _guard_current_instance(
    *,
    current_instance_id: str | None,
    owned_items: list[dict[str, Any]],
) -> None:
    """调用方声明了「当前会话正在用哪台」时，不允许顺手把它停/重启掉。

    这只是一道**事故兜底**，不是权限：目标本来就属于自己，越权面为零。前端已经把
    当前那台的勾选与停止按钮禁掉了，这里防的是前端状态滞后（``is_current`` 没标上）
    或脚本误传——真要停当前沙箱，应走浮标里的「停止关机」，那条路径会同步会话状态机。

    刻意不用 ``refcount > 0`` 判定：那只是「有会话持有引用」，会话开着就一直 > 0，
    拿它拦会把用户最需要清理的那批沙箱也挡掉。
    """
    value = str(current_instance_id or "").strip()
    if not value:
        return
    for item in owned_items:
        if _is_current_instance(
            value,
            item_id=str(item.get("id") or ""),
            item_name=str(item.get("name") or ""),
            short_id=str(item.get("short_id") or ""),
        ):
            raise MySandboxError(
                "当前会话正在使用这台沙箱，请先在会话里用「操作 → 停止关机」再清理其他沙箱",
                reason_code="sandbox_target_in_use",
                status_code=409,
            )


async def stop_my_sandboxes(
    *,
    user_key: str,
    target_ids: list[str],
    backend: str | None = None,
    current_instance_id: str | None = None,
) -> dict[str, Any]:
    """停止（销毁运行壳）当前用户指定的沙箱；工作区文件保留，下次使用自动重建。"""
    resolved, allowed, owned_items = await _owned_targets(
        user_key=user_key, backend=backend, target_ids=target_ids
    )
    _guard_current_instance(current_instance_id=current_instance_id, owned_items=owned_items)
    try:
        result = await kill_admin_sandboxes(backend=resolved, target_ids=allowed)
    except SandboxAdminTargetError as exc:
        raise MySandboxError(
            str(exc), reason_code="sandbox_stop_failed", status_code=exc.status_code
        ) from exc
    return {**result, "action": "stop", "backend": resolved}


async def restart_my_sandboxes(
    *,
    user_key: str,
    target_ids: list[str],
    backend: str | None = None,
    current_instance_id: str | None = None,
) -> dict[str, Any]:
    """重启当前用户指定的沙箱：销毁运行壳并清掉进程缓存，下次使用按需重建。"""
    resolved, allowed, owned_items = await _owned_targets(
        user_key=user_key, backend=backend, target_ids=target_ids
    )
    _guard_current_instance(current_instance_id=current_instance_id, owned_items=owned_items)
    try:
        result = await restart_admin_sandboxes(backend=resolved, target_ids=allowed)
    except SandboxAdminTargetError as exc:
        raise MySandboxError(
            str(exc), reason_code="sandbox_restart_failed", status_code=exc.status_code
        ) from exc
    return {**result, "action": "restart", "backend": resolved}


__all__ = [
    "MY_SANDBOX_BATCH_MAX_TARGETS",
    "MySandboxError",
    "list_my_sandboxes",
    "restart_my_sandboxes",
    "stop_my_sandboxes",
]
