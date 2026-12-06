"""沙箱管理（运维/管理）端点。

当前提供 docker 策略沙箱镜像的预构建（预热）以及 E2B/SSH 连接测试能力：

- ``GET  /admin/sandbox/docker/prebuild-status``：查询 docker 沙箱镜像是否已预构建
  以及当前后端是否具备自动构建能力（仅本地 inspect，不触发构建）。
- ``POST /admin/sandbox/docker/prebuild``：执行一次镜像预构建，使运行时
  docker 沙箱首次创建时不需现场构建（分钟级）而直接命中缓存（秒级）。
- ``POST /sandbox/docker/workspace/ensure``：当前登录用户手动启动或复用自己的
  Docker 工作区容器，不执行用户命令。
- ``GET  /sandbox/docker/workspace/status``：只读查询当前登录用户的 Docker
  工作区容器状态，不触发初始化。
- ``POST /admin/sandbox/{e2b|ssh}/test-connection``：按管理页面当前填写的配置
  初始化一次真实沙箱，完成连通性/初始化检查后立即释放资源。

这些端点都挂在 ``v1_secured`` 下（继承 ``require_api_key`` +
``verify_v1_api_access``）。镜像预构建、E2B/SSH 连通性测试与 K8s RBAC 校验属于
沙箱管理动作，与「保存系统配置」同权：admin 直通，其余账号需要
``element:system:config_save``；用户工作区 ensure 接口只使用当前登录用户身份。
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import time
from typing import Any, AsyncGenerator, Dict, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.core.dependencies import require_api_key, require_permission
from app.schemas.response import StandardResponse
from app.services.ai.runtime.agentscope.k8s_workspace import K8sSandboxUnavailableError
from app.services.ai.runtime.agentscope.docker_prebuild import (
    docker_workspace_prebuild_status,
    prebuild_docker_workspace_image,
)
from app.services.ai.runtime.command_policy import enforce_command_policy_for_http
from app.services.ai.runtime.agentscope.sandbox_self_service import (
    MySandboxError,
    list_my_sandboxes as list_my_sandboxes_service,
    restart_my_sandboxes as restart_my_sandboxes_service,
    stop_my_sandboxes as stop_my_sandboxes_service,
)
from app.services.ai.runtime.agentscope.workspace import (
    DockerSandboxUnavailableError,
    SANDBOX_POLICY_DOCKER,
    SANDBOX_POLICY_K8S,
    resolve_sandbox_user_key,
    sandbox_idle_snapshot_for_user,
    touch_sandbox_idle_for_user,
    build_sandbox_workspace_for_test,
    docker_workspace_status as docker_workspace_status_runtime,
    docker_workspace_runtime_metadata,
    ensure_docker_workspace as ensure_docker_workspace_runtime,
    stop_docker_workspace as stop_docker_workspace_runtime,
    restart_docker_workspace as restart_docker_workspace_runtime,
    exec_docker_workspace_command as exec_docker_workspace_command_runtime,
    ensure_k8s_workspace as ensure_k8s_workspace_runtime,
    exec_k8s_workspace_command as exec_k8s_workspace_command_runtime,
    k8s_workspace_status as k8s_workspace_status_runtime,
    restart_k8s_workspace as restart_k8s_workspace_runtime,
    stop_k8s_workspace as stop_k8s_workspace_runtime,
)

router = APIRouter()
logger = logging.getLogger(__name__)

#: Upper bound for the sanitized error text written to the sandbox test log.
_SANDBOX_TEST_LOG_DETAIL_LIMIT = 500


def _safe_test_detail(text: Any) -> str:
    """脱敏并截断异常文本，供连接测试日志记录使用。

    连接测试的日志刻意不落请求体（避免 API Key/密码/私钥进日志），但异常文本
    本身正是排障依据（例如 ``sshpass`` 缺失、host key 校验失败、认证被拒），
    因此这里在写入日志前统一做凭据脱敏与长度截断。
    """
    from app.utils.masking import mask_sensitive_data

    masked = " ".join(str(mask_sensitive_data(str(text)) or "").split())
    if len(masked) > _SANDBOX_TEST_LOG_DETAIL_LIMIT:
        masked = masked[:_SANDBOX_TEST_LOG_DETAIL_LIMIT] + "…"
    return masked


#: 沙箱管理动作（镜像预构建 / E2B、SSH 连通性测试 / K8s RBAC 探测）与保存系统配置同权。
#: 这些动作会改变或探测全局沙箱运行环境，因此与系统配置页其它写入口使用同一个功能点；
#: admin 由 require_permission 直通，无需单独判角色。
SANDBOX_MANAGE_PERMISSION = require_permission("element", "element:system:config_save")


async def _resolve_sandbox_auto_warm_enabled() -> bool:
    """读取系统配置 sandbox_auto_warm（默认开）。"""
    from app.services.config_service import (
        ConfigService,
        SANDBOX_AUTO_WARM_DEFAULT,
        SANDBOX_AUTO_WARM_KEY,
    )

    try:
        raw = await ConfigService.get(SANDBOX_AUTO_WARM_KEY, SANDBOX_AUTO_WARM_DEFAULT)
    except Exception:
        raw = SANDBOX_AUTO_WARM_DEFAULT
    return str(raw).strip().lower() in ("true", "1", "yes", "on")


async def _auto_warm_request_skipped(body: Any) -> bool:
    """仅在“自动预热”请求且 sandbox_auto_warm 关闭时跳过创建；手动启动不受影响。"""
    if not getattr(body, "auto_warm", False):
        return False
    return not await _resolve_sandbox_auto_warm_enabled()


def _auto_warm_skipped_response(backend: str) -> dict[str, Any]:
    """自动预热被关闭时的占位响应，避免前端误以为创建失败而轮询。"""
    return {
        "status": "skipped",
        "auto_warm_disabled": True,
        "execution_backend": backend,
        "workspace_id": None,
        "pod_name": None,
        "container_id": None,
        "started_at": None,
        "uptime_seconds": None,
    }


#: 「保持活跃」的最小间隔（秒）。一次续期等于把空闲计时重置一整个阈值（默认 30 分钟），
#: 连点没有意义，只会让容器长期不释放——距上次续期不足这个间隔时直接拒绝。
SANDBOX_TOUCH_MIN_INTERVAL_SECONDS = 60

#: 进程内的续期时间戳（键 = ``policy:user_key``）。多副本各自计数，只为挡住手抖连点，
#: 不承担跨副本的强约束。
_sandbox_touch_last_at: dict[str, float] = {}


async def _touch_sandbox_idle(policy: str, user_info: Dict[str, Any]) -> dict[str, Any]:
    """刷新空闲计时（保持活跃），带最小间隔保护。"""
    user_key = resolve_sandbox_user_key(
        user_id=user_info.get("user_id") or user_info.get("id"),
        user_name=user_info.get("user_name") or user_info.get("username"),
        user_info=user_info,
    ) or ""
    throttle_key = f"{policy}:{user_key}"
    now = time.monotonic()
    last = _sandbox_touch_last_at.get(throttle_key)
    if last is not None:
        wait = SANDBOX_TOUCH_MIN_INTERVAL_SECONDS - (now - last)
        if wait > 0:
            raise HTTPException(
                status_code=429,
                detail={
                    "reason_code": "sandbox_touch_rate_limited",
                    "message": f"续期太频繁，{int(wait) + 1} 秒后可再试。",
                    "retry_after_seconds": int(wait) + 1,
                },
            )
    result = await touch_sandbox_idle_for_user(
        user_id=user_info.get("user_id") or user_info.get("id"),
        user_name=user_info.get("user_name") or user_info.get("username"),
        user_info=user_info,
        policy=policy,
    )
    if result.get("touched"):
        _sandbox_touch_last_at[throttle_key] = now
    return result


async def _with_sandbox_idle(status: dict[str, Any], *, policy: str, user_info: Dict[str, Any], conversation_id: str) -> dict[str, Any]:
    """把空闲快照叠加到状态响应上。

    为什么不塞进运行时状态函数：那一层只回答「容器/Pod 现在是什么状态」，
    空闲计时是「用户可见投影」，放端点层只需要一处改动，也方便后续换后端实现。
    """
    try:
        snapshot = await sandbox_idle_snapshot_for_user(
            user_id=user_info.get("user_id") or user_info.get("id"),
            user_name=user_info.get("user_name") or user_info.get("username"),
            user_info=user_info,
            policy=policy,
            conversation_id=conversation_id,
        )
    except Exception:  # noqa: BLE001 - 空闲计时拿不到不能拖垮状态查询
        logger.warning("sandbox idle snapshot unavailable (policy=%s)", policy, exc_info=True)
        return status
    merged = dict(status)
    merged.update(snapshot)
    return merged


def _sse_event(name: str, data: dict[str, Any]) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.get(
    "/admin/sandbox/docker/prebuild-status",
    response_model=StandardResponse[Dict[str, Any]],
    summary="查询 Docker 沙箱镜像是否已预构建",
)
async def get_docker_prebuild_status(
    base_image: str | None = Query(None, description="临时指定的 Docker 基础镜像，为空则使用系统配置"),
    user_info: Dict[str, Any] = Depends(SANDBOX_MANAGE_PERMISSION),
):
    """查询 Docker 镜像缓存和自动构建能力，离线时返回手动下载信息。"""
    status = await docker_workspace_prebuild_status(base_image=base_image)
    return StandardResponse(
        data=status,
        message=status.get("message") or "success",
    )


@router.post(
    "/admin/sandbox/docker/prebuild",
    response_model=StandardResponse[Dict[str, Any]],
    summary="预构建 Docker 沙箱镜像（预热）",
)
async def trigger_docker_prebuild(
    base_image: str | None = Query(None, description="临时指定的 Docker 基础镜像，为空则使用系统配置"),
    user_info: Dict[str, Any] = Depends(SANDBOX_MANAGE_PERMISSION),
):
    """强制构建（或复用已存在）Docker 沙箱基础镜像。

    流程与运行时 ``DockerWorkspace._build_or_reuse_image`` 完全一致，tag 也完全
    一致；幂等：镜像已存在则直接返回 ``reused=True`` 不重复构建。构建成功后写入
    配置标记 ``sandbox_docker_prebuild_done``。

    注意：这是一个**同步**长耗时操作（首次构建分钟级），会阻塞当前请求直到完成。
    如果后端无法访问 Docker daemon，则返回 ``action=manual_download`` 和镜像导入
    信息，不会把环境不支持误报成构建失败。
    """
    try:
        result = await prebuild_docker_workspace_image(
            base_image=base_image,
            force=False,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return StandardResponse(
        data=result,
        message=result.get("message")
        if result.get("action") == "manual_download"
        else "success",
    )


@router.post(
    "/admin/sandbox/docker/prebuild/stream",
    summary="实时预构建 Docker 沙箱镜像（管理员）",
)
async def stream_docker_prebuild(
    request: Request,
    base_image: str | None = Query(None, description="临时指定的 Docker 基础镜像，为空则使用系统配置"),
    user_info: Dict[str, Any] = Depends(SANDBOX_MANAGE_PERMISSION),
):
    """以 SSE 转发管理员 Docker 预构建的阶段、原始日志和最终结果。"""
    events: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    async def publish(event: dict[str, Any]) -> None:
        event_type = str(event.get("type") or "log")
        payload = {key: value for key, value in event.items() if key != "type"}
        await events.put({"event": event_type, "data": payload})

    async def run_prebuild() -> None:
        try:
            result = await prebuild_docker_workspace_image(
                base_image=base_image,
                force=False,
                on_event=publish,
            )
            await events.put({"event": "result", "data": result})
        except asyncio.CancelledError:
            raise
        except RuntimeError as exc:
            await events.put(
                {
                    "event": "error",
                    "data": {
                        "reason_code": "docker_build_failed",
                        "message": str(exc),
                    },
                }
            )
        except Exception as exc:  # pragma: no cover - defensive endpoint boundary
            logger.exception("Docker 预构建 SSE 任务异常")
            await events.put(
                {
                    "event": "error",
                    "data": {
                        "reason_code": "docker_prebuild_stream_failed",
                        "message": str(exc),
                    },
                }
            )
        finally:
            await events.put({"event": "done", "data": {}})

    task = asyncio.create_task(run_prebuild())

    async def event_generator() -> AsyncGenerator[str, None]:
        try:
            while True:
                if await request.is_disconnected():
                    task.cancel()
                    return
                try:
                    event = await asyncio.wait_for(events.get(), timeout=0.5)
                except asyncio.TimeoutError:
                    continue
                yield _sse_event(event["event"], event["data"])
                if event["event"] == "done":
                    await task
                    break
        finally:
            if not task.done():
                task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


async def _resolve_session_skills_scope(
    conversation_id: str,
    user_info: Dict[str, Any],
) -> tuple[bool, list[str]]:
    """解析该会话当前使用的智能体的技能范围（``skills_custom`` / ``skills``）。

    **为什么预热必须用它**：沙箱身份 = 用户 + 技能集合令牌（缓存键、容器名、技能目录
    都由令牌派生）。预热请求体里只有 ``conversation_id``，拿不到智能体的技能白名单；
    若按默认的全量技能建一台，等真正构建时用白名单算出另一个令牌，就会再建一台——用户
    看到的现象正是「沙箱已经 warm 起来了，工作区准备还是花了十几秒」，而预热那台空占
    资源到空闲回收。

    会话用的智能体按「该会话最近一次执行的 ``agent_id``」取；新会话还没有执行记录时
    回落到构建侧的默认主智能体（``DEFAULT_MAIN_AGENT_ID``），与
    :meth:`AgentContextManager.resolve_agent_config` 的兜底口径一致。任何一步失败都
    回落到「全量技能」，绝不因为解析不了就让预热失败。
    """
    conversation = str(conversation_id or "").strip()
    if not conversation:
        return False, []
    try:
        from sqlalchemy import desc, select

        from app.core.orm import AsyncSessionLocal
        from app.models.audit import AgentExecutionHistory
        from app.services.ai.agent_manager import AgentManagerService
        from app.services.ai.context_manager import DEFAULT_MAIN_AGENT_ID

        async with AsyncSessionLocal() as session:
            agent_id = (
                await session.execute(
                    select(AgentExecutionHistory.agent_id)
                    .where(AgentExecutionHistory.conversation_id == conversation)
                    .order_by(
                        desc(AgentExecutionHistory.created_at),
                        desc(AgentExecutionHistory.id),
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            config = await AgentManagerService.get_active_agent_config(
                session,
                agent_id=agent_id or DEFAULT_MAIN_AGENT_ID,
            )
            if config is None:
                return False, []
            return (
                bool(getattr(config, "skills_custom", False)),
                [str(item) for item in (getattr(config, "skills", None) or []) if str(item).strip()],
            )
    except Exception as exc:  # noqa: BLE001 - 预热不能因为解析技能范围而失败
        logger.warning(
            "Failed to resolve skills scope for sandbox warm-up (conversation=%s): %s",
            conversation,
            exc,
        )
        return False, []


def _skills_scope_from_agent_config(config: Any) -> tuple[bool, list[str]]:
    """把智能体配置压成 ``(skills_custom, allowed_global_skills)``，与构建侧同口径。"""
    return (
        bool(getattr(config, "skills_custom", False)),
        [str(item) for item in (getattr(config, "skills", None) or []) if str(item).strip()],
    )


async def _resolve_explicit_agent_skills_scope(
    *,
    agent_id: Optional[str],
    version_id: Optional[str],
    user_info: Dict[str, Any],
) -> Optional[tuple[bool, list[str]]]:
    """按请求显式携带的智能体解析技能范围；不可用 / 查不到时返回 ``None``。

    **为什么让前端传**：预热请求体里只有 ``conversation_id`` 时，服务端只能反查「该
    会话最近一次执行的智能体」，新会话还会回落到默认主智能体；而本轮实际可能走的是
    另一个智能体（会话选的专家、URL 深链锁定的智能体、调试页的草稿版本）。两者的技能
    白名单不同 → 技能集合令牌不同 → 预热建的那台和本轮要用的那台不是同一台容器，预热
    白建还白占资源到空闲回收。

    **为什么只能当提示**：前端传的 id 与执行侧最终解析结果仍可能不同（例如快捷结果追问
    会在执行时改选数据查询专家）。因此解析失败一律静默回落到会话反查，绝不 400——
    预热失败比多用一台容器更糟。

    **权限边界不变**：这里只决定「按哪个智能体的白名单算技能集合」。真正的越权拦截仍在
    :func:`discover_platform_skill_paths`（禁用技能过滤 + 当前登录用户的个人技能），
    并且显式 ``agent_id`` 先经 ``resolve_embed_agent_access`` 校验「这个智能体对该用户
    可用」，``version_id`` 走 ``get_version_config(user=...)`` 自带的草稿作者校验，
    所以预热不会变成"拿别人的智能体配置来探技能范围"的探针。
    """
    resolved_version = str(version_id or "").strip()
    resolved_agent = str(agent_id or "").strip()
    if not resolved_version and not resolved_agent:
        return None
    try:
        from app.core.orm import AsyncSessionLocal
        from app.services.ai.agent_manager import AgentManagerService

        async with AsyncSessionLocal() as session:
            if resolved_version:
                # get_version_config 自带「草稿仅作者/管理员可跑」的校验（传入 user）。
                config = await AgentManagerService.get_version_config(
                    session, resolved_version, user=user_info
                )
                if config is not None:
                    return _skills_scope_from_agent_config(config)
                logger.debug(
                    "Sandbox warm-up: version_id=%s 不可用，回落到会话反查", resolved_version
                )
            if resolved_agent:
                try:
                    await AgentManagerService.resolve_embed_agent_access(
                        session, resolved_agent, user_info
                    )
                except Exception as exc:  # noqa: BLE001 - 无权限/已停用/不存在都回落
                    logger.debug(
                        "Sandbox warm-up: agent_id=%s 对当前用户不可用（%s），回落到会话反查",
                        resolved_agent,
                        type(exc).__name__,
                    )
                    return None
                config = await AgentManagerService.get_active_agent_config(
                    session, agent_id=resolved_agent
                )
                if config is not None:
                    return _skills_scope_from_agent_config(config)
    except Exception as exc:  # noqa: BLE001 - 预热不能因为解析技能范围而失败
        logger.warning(
            "Failed to resolve explicit agent skills scope for sandbox warm-up "
            "(agent_id=%s, version_id=%s): %s",
            resolved_agent or None,
            resolved_version or None,
            exc,
        )
    return None


async def _resolve_warmup_skills_scope(
    conversation_id: str,
    user_info: Dict[str, Any],
    *,
    agent_id: Optional[str] = None,
    version_id: Optional[str] = None,
) -> tuple[bool, list[str]]:
    """解析「本会话智能体的技能白名单」（``skills_custom`` / ``skills``）。

    ⚠️ **不再参与沙箱身份**。沙箱身份已收敛成「用户 + 用户权限」
    （见 :func:`app.services.ai.runtime.agentscope.workspace.resolve_sandbox_skill_paths`）：
    ``get_local_workspace`` 会忽略这里传下去的白名单，同一个用户固定一台沙箱。历史上
    这一层是为了让预热与构建「算同一个令牌」——那时白名单参与令牌，四个入口各反查一次，
    谁反查结果不同就是另一台容器（用户看到「面板刚启动的沙箱，聊天说不存在又建一台」）。

    白名单现在只决定**应用层可见性**（技能清单 / 工具注册），仍由 agent 配置驱动，
    所以这里保留解析：签名与调用方不变，也不影响任何身份计算。
    """
    explicit = await _resolve_explicit_agent_skills_scope(
        agent_id=agent_id,
        version_id=version_id,
        user_info=user_info,
    )
    if explicit is not None:
        logger.debug(
            "Sandbox warm-up skills scope from explicit agent (conversation=%s, agent_id=%s, "
            "version_id=%s, skills_custom=%s, skills=%d)",
            conversation_id,
            str(agent_id or "").strip() or None,
            str(version_id or "").strip() or None,
            explicit[0],
            len(explicit[1]),
        )
        return explicit
    return await _resolve_session_skills_scope(conversation_id, user_info)


class DockerWorkspaceEnsureRequest(BaseModel):
    """当前用户手动启动 Docker 工作区所需的会话标识。"""

    conversation_id: str
    #: 仅用于 embed 打开/新建会话时的静默自动预热调用；
    #: 关闭 sandbox_auto_warm 时，携带此标记的 ensure 将跳过创建（手动启动不带此标记）。
    auto_warm: bool = False
    #: 本轮将要使用的智能体（与聊天请求体的 ``agent_id`` 同名同源）。给了就按它的技能
    #: 范围建沙箱；不给才回落「会话最近一次执行历史 → 默认主智能体」的旧口径。
    #: 这两个字段只是**提示**：不可用/查不到时一律静默回落，预热永不因此失败。
    agent_id: Optional[str] = None
    #: 调试页可能跑未发布版本（``AgentDebug`` 的 ``version_id``）。优先于 ``agent_id``，
    #: 与 :meth:`AgentContextManager.resolve_agent_config` 的解析顺序一致。
    version_id: Optional[str] = None


class DockerWorkspaceExecRequest(BaseModel):
    """当前用户在 Docker 容器内执行命令请求。"""

    conversation_id: str
    command: str
    workdir: str | None = None


@router.post(
    "/sandbox/docker/workspace/ensure",
    response_model=StandardResponse[Dict[str, Any]],
    summary="启动或复用当前用户的 Docker 沙箱容器",
)
async def ensure_docker_workspace_endpoint(
    body: DockerWorkspaceEnsureRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    """只确保当前用户容器运行，不在容器内执行用户命令。"""
    conversation_id = body.conversation_id.strip()
    if not conversation_id:
        raise HTTPException(status_code=400, detail="conversation_id 不能为空")

    if await _auto_warm_request_skipped(body):
        logger.info(
            "sandbox_auto_warm=false, skip docker auto-warm ensure (conversation=%s)",
            conversation_id,
        )
        return StandardResponse(
            data=_auto_warm_skipped_response("docker"),
            message="自动预热已关闭（sandbox_auto_warm=false），未启动沙箱，可手动启动。",
        )

    skills_custom, allowed_global_skills = await _resolve_warmup_skills_scope(
        conversation_id,
        user_info,
        agent_id=body.agent_id,
        version_id=body.version_id,
    )
    try:
        workspace = await ensure_docker_workspace_runtime(
            user_id=user_info.get("user_id") or user_info.get("id"),
            user_name=user_info.get("user_name") or user_info.get("username"),
            user_info=user_info,
            conversation_id=conversation_id,
            # 与会话构建同一个技能集合令牌，预热出来的才是这台会话要的那台沙箱
            skills_custom=skills_custom,
            allowed_global_skills=allowed_global_skills,
        )
    except DockerSandboxUnavailableError as exc:
        status_code = (
            409
            if exc.reason_code == "docker_policy_not_effective"
            else 503
        )
        raise HTTPException(
            status_code=status_code,
            detail={
                "reason_code": exc.reason_code,
                "message": exc.user_message,
            },
        ) from exc

    return StandardResponse(
        data=docker_workspace_runtime_metadata(workspace),
        message="Docker 沙箱容器已运行。",
    )


@router.post(
    "/sandbox/docker/workspace/stop",
    response_model=StandardResponse[Dict[str, Any]],
    summary="停止当前用户的 Docker 沙箱容器",
)
async def stop_docker_workspace_endpoint(
    body: DockerWorkspaceEnsureRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    """停止当前用户的 Docker 沙箱容器并清理缓存。"""
    conversation_id = body.conversation_id.strip()
    if not conversation_id:
        raise HTTPException(status_code=400, detail="conversation_id 不能为空")

    try:
        result = await stop_docker_workspace_runtime(
            user_id=user_info.get("user_id") or user_info.get("id"),
            user_name=user_info.get("user_name") or user_info.get("username"),
            user_info=user_info,
            conversation_id=conversation_id,
        )
    except DockerSandboxUnavailableError as exc:
        status_code = 409 if exc.reason_code == "docker_policy_not_effective" else 503
        raise HTTPException(
            status_code=status_code,
            detail={
                "reason_code": exc.reason_code,
                "message": exc.user_message,
            },
        ) from exc

    return StandardResponse(
        data=result,
        message="Docker 沙箱容器已停止。",
    )


@router.post(
    "/sandbox/docker/workspace/restart",
    response_model=StandardResponse[Dict[str, Any]],
    summary="重启当前用户的 Docker 沙箱容器（删除旧容器并拉起新容器）",
)
async def restart_docker_workspace_endpoint(
    body: DockerWorkspaceEnsureRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    """删除旧 Docker 容器并重新拉起全新的容器。"""
    conversation_id = body.conversation_id.strip()
    if not conversation_id:
        raise HTTPException(status_code=400, detail="conversation_id 不能为空")

    skills_custom, allowed_global_skills = await _resolve_warmup_skills_scope(
        conversation_id,
        user_info,
        agent_id=body.agent_id,
        version_id=body.version_id,
    )
    try:
        result = await restart_docker_workspace_runtime(
            user_id=user_info.get("user_id") or user_info.get("id"),
            user_name=user_info.get("user_name") or user_info.get("username"),
            user_info=user_info,
            conversation_id=conversation_id,
            skills_custom=skills_custom,
            allowed_global_skills=allowed_global_skills,
        )
    except DockerSandboxUnavailableError as exc:
        status_code = 409 if exc.reason_code == "docker_policy_not_effective" else 503
        raise HTTPException(
            status_code=status_code,
            detail={
                "reason_code": exc.reason_code,
                "message": exc.user_message,
            },
        ) from exc

    return StandardResponse(
        data=result,
        message="Docker 沙箱容器已重启完成。",
    )


@router.post(
    "/sandbox/docker/workspace/exec",
    response_model=StandardResponse[Dict[str, Any]],
    summary="在当前用户的 Docker 沙箱容器中执行终端命令",
)
async def exec_docker_workspace_endpoint(
    body: DockerWorkspaceExecRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    """执行交互终端命令并返回输出。"""
    conversation_id = body.conversation_id.strip()
    if not conversation_id:
        raise HTTPException(status_code=400, detail="conversation_id 不能为空")

    # 终端面板执行命令同样受 forbidden_commands 约束：这个入口以前完全不校验，
    # 于是「禁了某命令」的用户换到终端面板就能跑（与 code_execution_service 口径不一致）。
    await enforce_command_policy_for_http(
        user_id=user_info.get("user_id") or user_info.get("id"),
        commands=[body.command],
    )

    try:
        result = await exec_docker_workspace_command_runtime(
            user_id=user_info.get("user_id") or user_info.get("id"),
            user_name=user_info.get("user_name") or user_info.get("username"),
            user_info=user_info,
            conversation_id=conversation_id,
            command=body.command,
            workdir=body.workdir,
        )
    except DockerSandboxUnavailableError as exc:
        status_code = 409 if exc.reason_code in ("docker_policy_not_effective", "docker_container_not_running") else 503
        raise HTTPException(
            status_code=status_code,
            detail={
                "reason_code": exc.reason_code,
                "message": exc.user_message,
            },
        ) from exc

    return StandardResponse(
        data=result,
        message="命令执行完成。",
    )


@router.get(
    "/sandbox/docker/workspace/status",
    response_model=StandardResponse[Dict[str, Any]],
    summary="查询当前用户的 Docker 沙箱容器状态",
)
async def get_docker_workspace_status_endpoint(
    conversation_id: str = Query(..., min_length=1),
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    """只查询当前用户容器，不触发 DockerWorkspace 初始化。"""
    conversation_id = conversation_id.strip()
    if not conversation_id:
        raise HTTPException(status_code=400, detail="conversation_id 不能为空")

    try:
        status = await docker_workspace_status_runtime(
            user_id=user_info.get("user_id") or user_info.get("id"),
            user_name=user_info.get("user_name") or user_info.get("username"),
            user_info=user_info,
            conversation_id=conversation_id,
        )
    except DockerSandboxUnavailableError as exc:
        status_code = 409 if exc.reason_code == "docker_policy_not_effective" else 503
        raise HTTPException(
            status_code=status_code,
            detail={
                "reason_code": exc.reason_code,
                "message": exc.user_message,
            },
        ) from exc

    status = await _with_sandbox_idle(
        status, policy=SANDBOX_POLICY_DOCKER, user_info=user_info, conversation_id=conversation_id
    )
    return StandardResponse(
        data=status,
        message="Docker 沙箱状态查询完成。",
    )


@router.post(
    "/sandbox/k8s/workspace/ensure",
    response_model=StandardResponse[Dict[str, Any]],
    summary="启动或复用当前用户的 Kubernetes 沙箱 Pod",
)
async def ensure_k8s_workspace_endpoint(
    body: DockerWorkspaceEnsureRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    """只确保当前用户 Pod 运行，不在 Pod 内执行用户命令。"""
    conversation_id = body.conversation_id.strip()
    if not conversation_id:
        raise HTTPException(status_code=400, detail="conversation_id 不能为空")

    if await _auto_warm_request_skipped(body):
        logger.info(
            "sandbox_auto_warm=false, skip k8s auto-warm ensure (conversation=%s)",
            conversation_id,
        )
        return StandardResponse(
            data=_auto_warm_skipped_response("k8s"),
            message="自动预热已关闭（sandbox_auto_warm=false），未启动沙箱，可手动启动。",
        )

    skills_custom, allowed_global_skills = await _resolve_warmup_skills_scope(
        conversation_id,
        user_info,
        agent_id=body.agent_id,
        version_id=body.version_id,
    )
    try:
        result = await ensure_k8s_workspace_runtime(
            user_id=user_info.get("user_id") or user_info.get("id"),
            user_name=user_info.get("user_name") or user_info.get("username"),
            user_info=user_info,
            conversation_id=conversation_id,
            # 同 docker 侧：Pod 身份也含技能集合令牌
            skills_custom=skills_custom,
            allowed_global_skills=allowed_global_skills,
        )
    except K8sSandboxUnavailableError as exc:
        status_code = 409 if exc.reason_code == "k8s_policy_not_effective" else 503
        raise HTTPException(
            status_code=status_code,
            detail={
                "reason_code": exc.reason_code,
                "message": exc.user_message,
            },
        ) from exc

    return StandardResponse(
        data=result,
        message="Kubernetes 沙箱 Pod 已运行。",
    )


@router.post(
    "/sandbox/k8s/workspace/stop",
    response_model=StandardResponse[Dict[str, Any]],
    summary="停止当前用户的 Kubernetes 沙箱 Pod",
)
async def stop_k8s_workspace_endpoint(
    body: DockerWorkspaceEnsureRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    """停止当前用户的 Kubernetes 沙箱 Pod 并清理缓存。"""
    conversation_id = body.conversation_id.strip()
    if not conversation_id:
        raise HTTPException(status_code=400, detail="conversation_id 不能为空")

    try:
        result = await stop_k8s_workspace_runtime(
            user_id=user_info.get("user_id") or user_info.get("id"),
            user_name=user_info.get("user_name") or user_info.get("username"),
            user_info=user_info,
            conversation_id=conversation_id,
        )
    except K8sSandboxUnavailableError as exc:
        status_code = 409 if exc.reason_code == "k8s_policy_not_effective" else 503
        raise HTTPException(
            status_code=status_code,
            detail={
                "reason_code": exc.reason_code,
                "message": exc.user_message,
            },
        ) from exc

    return StandardResponse(
        data=result,
        message="Kubernetes 沙箱 Pod 已停止。",
    )


@router.post(
    "/sandbox/k8s/workspace/restart",
    response_model=StandardResponse[Dict[str, Any]],
    summary="重启当前用户的 Kubernetes 沙箱 Pod（销毁旧 Pod 并拉起新 Pod）",
)
async def restart_k8s_workspace_endpoint(
    body: DockerWorkspaceEnsureRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    """销毁旧 Kubernetes 沙箱 Pod 并重新拉起全新的 Pod。"""
    conversation_id = body.conversation_id.strip()
    if not conversation_id:
        raise HTTPException(status_code=400, detail="conversation_id 不能为空")

    skills_custom, allowed_global_skills = await _resolve_warmup_skills_scope(
        conversation_id,
        user_info,
        agent_id=body.agent_id,
        version_id=body.version_id,
    )
    try:
        result = await restart_k8s_workspace_runtime(
            user_id=user_info.get("user_id") or user_info.get("id"),
            user_name=user_info.get("user_name") or user_info.get("username"),
            user_info=user_info,
            conversation_id=conversation_id,
            skills_custom=skills_custom,
            allowed_global_skills=allowed_global_skills,
        )
    except K8sSandboxUnavailableError as exc:
        status_code = 409 if exc.reason_code == "k8s_policy_not_effective" else 503
        raise HTTPException(
            status_code=status_code,
            detail={
                "reason_code": exc.reason_code,
                "message": exc.user_message,
            },
        ) from exc

    return StandardResponse(
        data=result,
        message="Kubernetes 沙箱 Pod 已重启完成。",
    )


@router.get(
    "/sandbox/k8s/workspace/status",
    response_model=StandardResponse[Dict[str, Any]],
    summary="查询当前用户的 Kubernetes 沙箱 Pod 状态",
)
async def get_k8s_workspace_status_endpoint(
    conversation_id: str = Query(..., min_length=1),
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    """只查询当前用户 Pod，不触发 K8s 沙箱初始化。"""
    conversation_id = conversation_id.strip()
    if not conversation_id:
        raise HTTPException(status_code=400, detail="conversation_id 不能为空")

    try:
        status = await k8s_workspace_status_runtime(
            user_id=user_info.get("user_id") or user_info.get("id"),
            user_name=user_info.get("user_name") or user_info.get("username"),
            user_info=user_info,
            conversation_id=conversation_id,
        )
    except K8sSandboxUnavailableError as exc:
        status_code = 409 if exc.reason_code == "k8s_policy_not_effective" else 503
        raise HTTPException(
            status_code=status_code,
            detail={
                "reason_code": exc.reason_code,
                "message": exc.user_message,
            },
        ) from exc

    status = await _with_sandbox_idle(
        status, policy=SANDBOX_POLICY_K8S, user_info=user_info, conversation_id=conversation_id
    )
    return StandardResponse(
        data=status,
        message="Kubernetes 沙箱状态查询完成。",
    )


@router.post(
    "/sandbox/docker/workspace/touch",
    response_model=StandardResponse[Dict[str, Any]],
    summary="保持当前用户的 Docker 沙箱活跃（刷新空闲计时）",
)
async def touch_docker_workspace_endpoint(
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    """只刷新空闲计时，不建容器、不执行命令。

    「空闲 X 分钟后回收」对长任务用户是个不确定项，这个端点让他们能主动续期一次；
    有最小间隔保护（见 ``SANDBOX_TOUCH_MIN_INTERVAL_SECONDS``），避免连点把容器
    一直留在宿主机上。
    """
    data = await _touch_sandbox_idle(SANDBOX_POLICY_DOCKER, user_info)
    return StandardResponse(
        data=data,
        message="已刷新沙箱空闲计时。" if data.get("touched") else "当前没有运行中的沙箱，无需续期。",
    )


@router.post(
    "/sandbox/k8s/workspace/touch",
    response_model=StandardResponse[Dict[str, Any]],
    summary="保持当前用户的 Kubernetes 沙箱活跃（刷新空闲计时）",
)
async def touch_k8s_workspace_endpoint(
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    """同 Docker 版：只刷新空闲计时，不创建/修改 Pod。"""
    data = await _touch_sandbox_idle(SANDBOX_POLICY_K8S, user_info)
    return StandardResponse(
        data=data,
        message="已刷新沙箱空闲计时。" if data.get("touched") else "当前没有运行中的沙箱，无需续期。",
    )


@router.post(
    "/sandbox/k8s/workspace/exec",
    response_model=StandardResponse[Dict[str, Any]],
    summary="在当前用户的 Kubernetes 沙箱 Pod 中执行终端命令",
)
async def exec_k8s_workspace_endpoint(
    body: DockerWorkspaceExecRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    """执行交互终端命令并返回输出（等价 kubectl exec，逐条命令）。"""
    conversation_id = body.conversation_id.strip()
    if not conversation_id:
        raise HTTPException(status_code=400, detail="conversation_id 不能为空")

    # 同 docker 端点：k8s 交互终端也必须过同一套命令禁用策略
    await enforce_command_policy_for_http(
        user_id=user_info.get("user_id") or user_info.get("id"),
        commands=[body.command],
    )

    try:
        result = await exec_k8s_workspace_command_runtime(
            user_id=user_info.get("user_id") or user_info.get("id"),
            user_name=user_info.get("user_name") or user_info.get("username"),
            user_info=user_info,
            conversation_id=conversation_id,
            command=body.command,
            workdir=body.workdir,
        )
    except K8sSandboxUnavailableError as exc:
        status_code = 409 if exc.reason_code in ("k8s_policy_not_effective", "k8s_pod_not_found") else 503
        raise HTTPException(
            status_code=status_code,
            detail={
                "reason_code": exc.reason_code,
                "message": exc.user_message,
            },
        ) from exc

    return StandardResponse(
        data=result,
        message="命令执行完成。",
    )


class MySandboxActionRequest(BaseModel):
    """用户侧「我的沙箱」批量停止/重启请求。

    ``target_ids`` 可以是容器全 ID、12 位短 ID、容器/Pod 名或 K8s Pod UID——服务端一律
    按「当前时刻属于本用户的实时实例集合」做归属核对后归一成规范 ID；传什么形态都不
    影响权限判定，认不出的形态一律按「不是你的」拒绝。

    ``current_instance_id``（可选）是调用方声明「当前会话正在用哪台」，带上它就等于
    要求服务端保证不停这台（409 兜底），防止前端状态滞后时把正在用的沙箱顺手停掉。
    """

    backend: Literal["docker", "k8s", "auto"] = "auto"
    target_ids: list[str]
    current_instance_id: str | None = None


def _resolve_user_key_or_400(user_info: Dict[str, Any]) -> str:
    """把登录身份解析成沙箱用户键；解析不出说明拿不到可信身份，直接 401。"""
    user_key = resolve_sandbox_user_key(
        user_id=user_info.get("user_id") or user_info.get("id"),
        user_name=user_info.get("user_name") or user_info.get("username"),
        user_info=user_info,
    )
    if not user_key:
        raise HTTPException(status_code=401, detail="无法识别当前登录用户，不能操作沙箱")
    return str(user_key)


def _raise_my_sandbox_error(exc: MySandboxError) -> None:
    """把服务层的可预期失败翻译成带 reason_code 的 HTTP 错误。"""
    raise HTTPException(
        status_code=exc.status_code,
        detail={"reason_code": exc.reason_code, "message": exc.user_message},
    ) from exc


@router.get(
    "/sandbox/instances/mine",
    response_model=StandardResponse[Dict[str, Any]],
    summary="列出当前用户自己的全部沙箱（含已停止残留）",
)
async def list_my_sandbox_instances_endpoint(
    backend: Literal["docker", "k8s", "auto"] = Query("auto"),
    current_instance_id: Optional[str] = Query(
        None,
        description="当前会话正在使用的沙箱实例标识（容器 ID / Pod 名），用于标记「当前会话」",
    ),
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    """用户视角的沙箱清单：只含本人实例，用于在对话里治理「一个用户多台沙箱」。

    与管理端 ``/admin/sandbox/instances`` 的区别：不要求管理权限、只返回本人实例、
    不暴露僵尸/孤儿等运维术语，也不返回日志与挂载细节。
    """
    user_key = _resolve_user_key_or_400(user_info)
    data = await list_my_sandboxes_service(
        user_key=user_key,
        backend=backend,
        current_instance_id=(current_instance_id or "").strip() or None,
    )
    return StandardResponse(data=data, message="success")


@router.post(
    "/sandbox/instances/mine/stop",
    response_model=StandardResponse[Dict[str, Any]],
    summary="停止（销毁运行壳）当前用户指定的沙箱",
)
async def stop_my_sandbox_instances_endpoint(
    body: MySandboxActionRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    """销毁运行壳并逐出进程缓存；工作区文件保留，下次调用工具时自动重建。"""
    user_key = _resolve_user_key_or_400(user_info)
    try:
        data = await stop_my_sandboxes_service(
            user_key=user_key,
            backend=body.backend,
            target_ids=body.target_ids,
            current_instance_id=body.current_instance_id,
        )
    except MySandboxError as exc:
        _raise_my_sandbox_error(exc)
        raise  # pragma: no cover - _raise_my_sandbox_error 必然抛出
    return StandardResponse(data=data, message="success")


@router.post(
    "/sandbox/instances/mine/restart",
    response_model=StandardResponse[Dict[str, Any]],
    summary="重启当前用户指定的沙箱（销毁后按需重建）",
)
async def restart_my_sandbox_instances_endpoint(
    body: MySandboxActionRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    """销毁运行壳并清缓存，下次使用自动拉起带健康网关的新沙箱。"""
    user_key = _resolve_user_key_or_400(user_info)
    try:
        data = await restart_my_sandboxes_service(
            user_key=user_key,
            backend=body.backend,
            target_ids=body.target_ids,
            current_instance_id=body.current_instance_id,
        )
    except MySandboxError as exc:
        _raise_my_sandbox_error(exc)
        raise  # pragma: no cover - _raise_my_sandbox_error 必然抛出
    return StandardResponse(data=data, message="success")


class SandboxConnectionTestRequest(BaseModel):
    """E2B/SSH 连接测试所需的临时配置覆盖值。

    密钥字段允许接收管理页面的脱敏值；运行时会识别 ``****`` 并回退到服务端
    已保存的真实配置，避免页面在未修改密钥时把脱敏文本当成凭据。
    """

    sandbox_e2b_api_key: str = ""
    sandbox_e2b_template: str = ""
    sandbox_e2b_timeout_seconds: str = "300"
    sandbox_ssh_host: str = ""
    sandbox_ssh_port: str = "22"
    sandbox_ssh_user: str = ""
    sandbox_ssh_auth_type: str = "password"
    sandbox_ssh_password: str = ""
    sandbox_ssh_private_key: str = ""
    sandbox_ssh_remote_workdir: str = "/workspace"


@router.post(
    "/admin/sandbox/{policy}/test-connection",
    response_model=StandardResponse[Dict[str, Any]],
    summary="测试 E2B/SSH 沙箱连接",
)
async def test_sandbox_connection(
    policy: Literal["e2b", "ssh"],
    body: SandboxConnectionTestRequest,
    user_info: Dict[str, Any] = Depends(SANDBOX_MANAGE_PERMISSION),
):
    """使用当前页面配置做一次真实初始化测试，并在结束后释放沙箱。"""
    workspace = None
    try:
        workspace = await build_sandbox_workspace_for_test(
            policy,
            body.model_dump(),
        )
        return StandardResponse(
            data={"policy": policy, "connected": True},
            message=f"{policy.upper()} 沙箱连接测试成功",
        )
    except Exception as exc:
        # 不记录请求体，避免 API Key、密码或私钥进入日志；异常文本经脱敏截断后
        # 作为 detail 记录，供管理员直接定位（sshpass 缺失 / host key 校验失败 /
        # 认证被拒 等），否则日志里只剩 error_type=RuntimeError 无法排障。
        detail = str(exc).strip() or "远端返回未知错误"
        logger.warning(
            "沙箱连接测试失败 policy=%s error_type=%s detail=%s",
            policy,
            type(exc).__name__,
            _safe_test_detail(detail) or "未知错误",
        )
        raise HTTPException(
            status_code=502,
            detail=f"{policy.upper()} 沙箱连接测试失败：{detail}",
        ) from exc
    finally:
        if workspace is not None:
            close = getattr(workspace, "close", None)
            if callable(close):
                try:
                    result = close()
                    if inspect.isawaitable(result):
                        await result
                except Exception as exc:
                    logger.warning(
                        "沙箱连接测试资源释放失败 policy=%s error_type=%s",
                        policy,
                        type(exc).__name__,
                    )


@router.post(
    "/admin/sandbox/k8s/check-rbac",
    response_model=StandardResponse[Dict[str, Any]],
    summary="校验 Kubernetes 集群连接与沙箱命名空间 RBAC 权限",
)
async def check_k8s_rbac_endpoint(
    namespace: str | None = Query(None, description="可选指定待探测的沙箱命名空间，留空则读取系统配置"),
    user_info: Dict[str, Any] = Depends(SANDBOX_MANAGE_PERMISSION),
):
    """校验当前平台 Pod 是否具备连接 Kubernetes API Server 并创建/管理沙箱 Pod 的权限。"""
    from app.services.ai.runtime.agentscope.k8s_workspace import check_k8s_rbac_status

    result = await check_k8s_rbac_status(namespace=namespace)
    if "details" not in result and "can_create_pods" in result:
        result["details"] = {
            "pods_create": result.get("can_create_pods", False),
            "pvc_create": result.get("can_create_pvcs", False),
        }
    if "suggestion" not in result and "remedy" in result:
        result["suggestion"] = result.get("remedy")
    return StandardResponse(
        data=result,
        message=result.get("message") or "success",
    )


class AdminSandboxBatchRequest(BaseModel):
    """管理员批量 Kill / 重启沙箱实例请求。"""

    backend: Literal["docker", "k8s", "auto"] = "auto"
    target_ids: list[str]


class AdminSandboxCleanupStaleRequest(BaseModel):
    """管理员一键清理孤儿/僵死沙箱请求。"""

    backend: Literal["docker", "k8s", "auto"] = "auto"
    include_running_orphans: bool = True


@router.get(
    "/admin/sandbox/instances",
    response_model=StandardResponse[Dict[str, Any]],
    summary="管理员查看全部 Docker/K8s 沙箱实例与状态汇总",
)
async def list_admin_sandbox_instances_endpoint(
    backend: Literal["docker", "k8s", "auto"] = Query("auto"),
    include_stats: bool = Query(False, description="是否并发拉取实时 CPU/内存/PIDs 资源占用"),
    user_info: Dict[str, Any] = Depends(SANDBOX_MANAGE_PERMISSION),
):
    from app.services.ai.runtime.agentscope.sandbox_admin import (
        SandboxAdminTargetError,
        list_admin_sandboxes,
    )

    try:
        data = await list_admin_sandboxes(
            backend=backend,
            include_stats=include_stats,
        )
    except SandboxAdminTargetError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return StandardResponse(data=data, message="success")


@router.get(
    "/admin/sandbox/instances/{target_id}/detail",
    response_model=StandardResponse[Dict[str, Any]],
    summary="管理员查看单个沙箱实例详情与最近日志",
)
async def get_admin_sandbox_instance_detail_endpoint(
    target_id: str,
    backend: Literal["docker", "k8s", "auto"] = Query("auto"),
    tail: int = Query(100, ge=1, le=500),
    user_info: Dict[str, Any] = Depends(SANDBOX_MANAGE_PERMISSION),
):
    from app.services.ai.runtime.agentscope.sandbox_admin import (
        SandboxAdminTargetError,
        get_admin_sandbox_detail,
    )

    try:
        data = await get_admin_sandbox_detail(
            backend=backend,
            target_id=target_id,
            tail=tail,
        )
    except SandboxAdminTargetError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return StandardResponse(data=data, message="success")


@router.post(
    "/admin/sandbox/instances/kill",
    response_model=StandardResponse[Dict[str, Any]],
    summary="管理员强制 Kill 并销毁指定沙箱实例",
)
async def kill_admin_sandbox_instances_endpoint(
    body: AdminSandboxBatchRequest,
    user_info: Dict[str, Any] = Depends(SANDBOX_MANAGE_PERMISSION),
):
    from app.services.ai.runtime.agentscope.sandbox_admin import (
        SandboxAdminTargetError,
        kill_admin_sandboxes,
    )

    if not body.target_ids:
        raise HTTPException(status_code=400, detail="请至少选择一个沙箱实例")
    if len(body.target_ids) > 200:
        raise HTTPException(status_code=400, detail="单次批量操作最多支持 200 台沙箱实例")
    try:
        data = await kill_admin_sandboxes(
            backend=body.backend,
            target_ids=body.target_ids,
        )
    except SandboxAdminTargetError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return StandardResponse(
        data=data,
        message=f"销毁完成：成功 {data['succeeded']} 台，失败 {data['failed']} 台",
    )


@router.post(
    "/admin/sandbox/instances/restart",
    response_model=StandardResponse[Dict[str, Any]],
    summary="管理员重置指定沙箱实例（销毁旧容器/Pod 并清理缓存，下次自动重建）",
)
async def restart_admin_sandbox_instances_endpoint(
    body: AdminSandboxBatchRequest,
    user_info: Dict[str, Any] = Depends(SANDBOX_MANAGE_PERMISSION),
):
    from app.services.ai.runtime.agentscope.sandbox_admin import (
        SandboxAdminTargetError,
        restart_admin_sandboxes,
    )

    if not body.target_ids:
        raise HTTPException(status_code=400, detail="请至少选择一个沙箱实例")
    if len(body.target_ids) > 200:
        raise HTTPException(status_code=400, detail="单次批量操作最多支持 200 台沙箱实例")
    try:
        data = await restart_admin_sandboxes(
            backend=body.backend,
            target_ids=body.target_ids,
        )
    except SandboxAdminTargetError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return StandardResponse(
        data=data,
        message=f"重置完成：成功 {data['succeeded']} 台，失败 {data['failed']} 台",
    )


@router.post(
    "/admin/sandbox/instances/cleanup-stale",
    response_model=StandardResponse[Dict[str, Any]],
    summary="管理员一键清理孤儿与僵死沙箱实例",
)
async def cleanup_stale_admin_sandbox_instances_endpoint(
    body: AdminSandboxCleanupStaleRequest,
    user_info: Dict[str, Any] = Depends(SANDBOX_MANAGE_PERMISSION),
):
    from app.services.ai.runtime.agentscope.sandbox_admin import (
        SandboxAdminTargetError,
        cleanup_stale_admin_sandboxes,
    )

    try:
        data = await cleanup_stale_admin_sandboxes(
            backend=body.backend,
            include_running_orphans=body.include_running_orphans,
        )
    except SandboxAdminTargetError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return StandardResponse(
        data=data,
        message=f"一键清理完成：成功回收 {data['succeeded']} 台，失败 {data['failed']} 台",
    )

