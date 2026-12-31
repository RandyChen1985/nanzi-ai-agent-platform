import json
import os
import time
import asyncio
from datetime import datetime, timezone, timedelta
from typing import List, Optional, AsyncGenerator, Awaitable, Callable, Dict, Any, Union, Literal, Tuple
from fastapi import APIRouter, HTTPException, Depends, Query, Request, UploadFile, File
from fastapi.responses import FileResponse, StreamingResponse, Response
from pydantic import AliasChoices, BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.orm import get_db_session
from app.services.ai.agent_service import agent_service
from app.services.ai.agent_manager import AgentManagerService
from app.services.ai.context_compaction_log_service import context_compaction_log_service
from app.services.ai.context_usage import estimate_context_usage
from app.services.ai.export_service import ExportService
from app.services.config_service import ConfigService
from app.core.context import set_execution_options_context
from app.core.dependencies import require_admin, require_api_key
from app.core.upload_limits import MAX_FILES_PER_DIRECTORY, count_files_under
from app.schemas.response import StandardResponse, ListResponse
from app.schemas.agent import (
    TraceLogResponse,
    AgentExecutionHistoryListResponse,
    ChatUserSummaryListResponse,
)
from app.utils.fs_access import get_user_uploads_dir, open_upload_storage_file
from app.utils.skill_metadata import normalize_skill_scope
from app.services.permission_service import PermissionService
from app.services.conversation_resource_service import ConversationResourceService
from app.services.conversation_routing_service import ConversationRoutingService
from app.services.resource_scope_normalizer import normalize_resource_scope_for_user
from app.services.ai.business_context import sanitize_injected_context
from app.services.ai.conversation_identity import MissingUserIdentityError, require_user_id
from app.services.ai.memory_service import memory_service
from app.services.ai.history_query import build_history_query
from app.services.ai.reusable_result import (
    build_reusable_result_client_summary,
    normalize_legacy_data_result,
)
from app.services.ai.runtime.agentscope.tool_timeout import load_agent_max_toolcall_timeout
from app.services.ai.runtime.producer_watchdog import load_producer_hard_timeout
from app.services.ai.error_response_service import sanitize_error_text
from app.utils.env import get_env
from app.core.rate_limit import hit_rate_limit
import logging


logger = logging.getLogger(__name__)

router = APIRouter()

# 对话请求频率上限（次/分钟/用户）。这是唯一会触发模型调用的用户面接口，
# 对人工对话极宽松，但对脚本刷额度是硬闸门。
CHAT_COMPLETION_RATE_LIMIT_PER_MINUTE = 120
# 「优化表达」是用户手动触发的短调用，阈值比对话更紧但足够宽松。
CHAT_INPUT_POLISH_RATE_LIMIT_PER_MINUTE = 30

# 持有后台 task 的强引用，防止看门狗等在事件循环中只被弱引用而提前回收。
_BACKGROUND_TASKS: set[asyncio.Task] = set()

SSE_RESPONSE_HEADERS = {
    # Prevent browser/proxy transformations from coalescing small narration deltas.
    "Cache-Control": "no-cache, no-transform",
    # Nginx otherwise buffers text/event-stream responses until its buffer fills.
    "X-Accel-Buffering": "no",
}
public_router = APIRouter()


def _duplicate_chat_request_response(claim: Any) -> StreamingResponse:
    """以 SSE 事件告知前端请求已被幂等键接收，避免重复创建 producer。"""
    payload = {
        "type": "duplicate_request",
        "status": "duplicate_request",
        "trace_id": getattr(claim, "trace_id", None),
        "content": "相同发送请求已提交，正在等待原任务完成，请勿重复操作。",
    }

    async def sse_generator() -> AsyncGenerator[str, None]:
        yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        sse_generator(),
        media_type="text/event-stream",
        headers=SSE_RESPONSE_HEADERS,
    )


def _require_chat_user_id(user_info: Optional[Dict[str, Any]]) -> str:
    """聊天会话相关接口统一使用稳定用户 ID，缺失时返回 401。"""
    try:
        return require_user_id(user_info)
    except MissingUserIdentityError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


def _require_numeric_chat_user_id(user_info: Optional[Dict[str, Any]]) -> int:
    """需要整型主键的聊天接口也必须先通过稳定身份校验。"""
    stable_user_id = _require_chat_user_id(user_info)
    try:
        return int(stable_user_id)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=401, detail="当前用户身份格式无效") from exc


async def _conversation_has_own_content(
    db: AsyncSession,
    user_id: str,
    conversation_id: Optional[str],
) -> bool:
    """该会话里是否有**我自己**的轮次或记忆。

    刻意**不**把「该会话正是我的活跃会话」算进来：活跃指针只是一条字符串记录，打补丁前
    换用户后残留的会话 ID 正是从「设置活跃会话」写进新身份的；若把指针当成归属证据，
    就会把别人的会话判成我的，恰好绕过写侧守卫。指针只用于 `_conversation_belongs_to_user`
    的「空会话尚未落库」回退。
    """
    from sqlalchemy import select
    from app.models.audit import AgentExecutionHistory

    normalized = str(conversation_id or "").strip()
    if not normalized or not user_id:
        return False

    statement = (
        select(AgentExecutionHistory.id)
        .where(
            AgentExecutionHistory.conversation_id == normalized,
            AgentExecutionHistory.user_id == user_id,
        )
        .limit(1)
    )
    result = await db.execute(statement)
    if result.scalar_one_or_none() is not None:
        return True

    try:
        return bool(await memory_service.history_exists(user_id, normalized))
    except Exception:
        # Redis 不可用时按「没有我的内容」处理：fail-closed，宁可拦住也不越界写。
        return False


async def _conversation_belongs_to_user(
    db: AsyncSession,
    user_id: str,
    conversation_id: str,
    *,
    instance_id: Optional[str] = None,
) -> bool:
    """判断会话是否归属当前用户，用于避免读取他人会话结果。

    新创建的空会话尚无执行历史，但仍可能已被该用户通过「设置活跃会话」声明归属；
    同时该用户在该会话下也可能已有 Redis 消息历史。因此只要三者任一成立即视为归属，
    避免空会话被误判为不存在而返回 404。读取侧本身按“用户+会话”Redis 前缀隔离，
    因此该判定不会造成跨用户数据泄露。

    ``instance_id`` 必须与「设置活跃会话」时用的实例一致：活跃会话按实例分桶存储，
    丢掉它就会退回默认桶，把多实例嵌入下的自己会话误判为不归属。
    """
    if await _conversation_has_own_content(db, user_id, conversation_id):
        return True

    # 空会话回退：该会话正是该用户的活跃会话（尚未落库、也还没有 Redis 历史）。
    try:
        active = await memory_service.get_active_conversation(user_id, instance_id=instance_id)
        if active and str(active) == conversation_id:
            return True
    except Exception:
        # Redis 不可用时不做额外判定，保持原有 DB 判定结果（即未命中则拒绝）。
        pass
    return False


async def _conversation_blocked_for_user(
    db: AsyncSession,
    user_id: str,
    conversation_id: Optional[str],
) -> bool:
    """写侧归属守卫的**唯一**判定：是否「只有别人的轮次、而我一轮都没有」。

    不能直接用 `_conversation_owned_by_other_user`：那只是「这里有别人的轮次」，对
    「一个 cid、多个归属人」的会话（打补丁前共享键的产物、宿主下发的共享 resume id）
    同样为真。而读侧本来就按用户过滤，拦下这类会话不会多挡住任何跨用户内容，只会让用户
    **打不开、也接手不了自己参与过的会话**（前端还会因此清掉续接指针）。真正要防的是
    「我正在往一个自己从未参与过的他人会话里写」。
    """
    if not await _conversation_owned_by_other_user(db, user_id, conversation_id):
        return False
    return not await _conversation_has_own_content(db, user_id, conversation_id)


async def _conversation_owned_by_other_user(
    db: AsyncSession,
    user_id: str,
    conversation_id: Optional[str],
) -> bool:
    """该会话里是否**存在他人的轮次**。

    注意这只是一条**事实**，不是「能否使用」的结论：同一个 ``conversation_id`` 下可能既有
    别人的轮次、也有我自己的（打补丁前「会话 ID 与登录身份无关」的共享键产物，宿主下发的
    共享 resume id 也会这样）。是否该拦由 `_conversation_blocked_for_user` 决定。

    只认数据库里已存在的他人轮次：全新会话（尚无任何行）与历史遗留的
    ``user_id IS NULL`` 行都不算他人所有，避免把正常新建会话误判为越权。
    """
    from sqlalchemy import select
    from app.models.audit import AgentExecutionHistory

    normalized = str(conversation_id or "").strip()
    if not normalized or not user_id:
        return False

    statement = (
        select(AgentExecutionHistory.id)
        .where(
            AgentExecutionHistory.conversation_id == normalized,
            AgentExecutionHistory.user_id.is_not(None),
            AgentExecutionHistory.user_id != str(user_id),
        )
        .limit(1)
    )
    result = await db.execute(statement)
    return result.scalar_one_or_none() is not None


@public_router.get("/generated-files/{artifact_id}")
async def download_generated_file(
    artifact_id: str,
    token: str,
    download: bool = False,
    disposition: Optional[str] = None,
):
    from app.services.ai.tools.generated_file_service import resolve_for_download, resolve_workspace_artifact

    # DB 优先：工作区产物先经 ai_artifacts 校验归属（storage_path 在工作区内 + token 匹配）
    artifact = await resolve_workspace_artifact(artifact_id, token)
    # manifest 回退：兼容旧版 publish() 生成的文件链接
    if artifact is None:
        artifact = resolve_for_download(artifact_id, token)
    if artifact is None:
        raise HTTPException(status_code=404, detail="文件不存在或已过期")

    # 确定 Content-Disposition 类型：
    # 1. 显式传参 disposition 优先
    # 2. 若传参 download=True，强制 attachment
    # 3. 对适合浏览器直接在线预览的媒体类型（html, htm, svg, pdf, txt, 图片），默认 inline，避免弹窗下载
    inline_mime_types = {
        "text/html",
        "text/plain",
        "image/svg+xml",
        "image/png",
        "image/jpeg",
        "image/webp",
        "image/gif",
        "application/pdf",
    }
    is_html_ext = artifact.filename.lower().endswith((".html", ".htm"))
    if disposition:
        content_disposition_type = disposition
    elif download:
        content_disposition_type = "attachment"
    elif is_html_ext or (artifact.mime_type and artifact.mime_type.lower() in inline_mime_types):
        content_disposition_type = "inline"
    else:
        content_disposition_type = "attachment"

    return FileResponse(
        artifact.path,
        media_type=artifact.mime_type,
        filename=artifact.filename,
        content_disposition_type=content_disposition_type,
    )


class RelocateGeneratedFilePayload(BaseModel):
    """把产物挪到工作区目录：``parent_path`` 支持空 / 相对本人目录 / 相对工作区根。"""

    parent_path: str = Field(default="", max_length=1024)
    name: Optional[str] = Field(default=None, max_length=255)
    #: 仅在用户确认覆盖后由前端传 true；默认不静默替换已有文件
    overwrite: bool = False


@router.post(
    "/generated-files/{artifact_id}/relocate",
    response_model=StandardResponse[Dict[str, Any]],
    summary="把生成产物移动到工作区目录",
    description=(
        "画布「保存到目录」用：产物已在 <user_key>/generated/ 下，直接移动比"
        "「下载再上传」省一份磁盘和一次浏览器内存往返，并同步更新 storage_path，"
        "旧 download_url 继续可用。"
    ),
)
async def relocate_generated_file(
    artifact_id: str,
    payload: RelocateGeneratedFilePayload,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    from app.services.ai.tools.generated_file_service import (
        ArtifactRelocateConflict,
        ArtifactRelocateError,
        relocate_artifact,
    )

    owner_id = _require_numeric_chat_user_id(user_info)
    try:
        saved_path = await relocate_artifact(
            db,
            artifact_id=artifact_id,
            owner_user_id=owner_id,
            user_name=str(user_info.get("username") or user_info.get("user_name") or "") or None,
            target_dir=payload.parent_path,
            filename=payload.name,
            overwrite=payload.overwrite,
        )
    except ArtifactRelocateConflict as exc:
        # 前端已有 409 → 「确认覆盖」的既有流程，这里保持同一语义
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ArtifactRelocateError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return StandardResponse(data={"path": saved_path})


class ArtifactListItem(BaseModel):
    id: str
    filename: str
    artifact_type: str
    mime_type: Optional[str] = None
    size: int
    conversation_id: Optional[str] = None
    parent_conversation_id: Optional[str] = None
    trace_id: Optional[str] = None
    parent_trace_id: Optional[str] = None
    created_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None
    download_url: str


@router.get(
    "/artifacts",
    response_model=StandardResponse[ListResponse[ArtifactListItem]],
    summary="我的 AI 产物列表",
    description="列出当前用户在 ai_artifacts 中登记的 AI 生成/导出产物（Word/Excel/导出等）。"
    "下载地址按 (artifact_id, 过期时间) 重算确定性签名 token，**不改写已登记的 token_hash**，"
    "避免吊销已经分发到消息正文里的旧链接（历史随机 token 只要哈希未被覆盖就继续有效）。",
)
async def list_artifacts(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    artifact_type: Optional[str] = Query(None, description="按产物类型过滤：word / excel / export"),
    conversation_id: Optional[str] = Query(None, description="按会话过滤产物"),
    trace_id: Optional[str] = Query(None, description="按 trace_id 过滤（用于查看某条 AI 消息产生的产物）"),
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    from app.models.artifact import AiArtifact
    from app.services.ai.tools.generated_file_service import (
        DEFAULT_TTL,
        build_artifact_token,
        build_download_url,
    )
    from app.services.app_public_url_service import get_app_public_url
    from sqlalchemy import func, or_, select

    user_id = _require_numeric_chat_user_id(user_info)

    filters = [AiArtifact.owner_user_id == user_id]
    if artifact_type:
        filters.append(AiArtifact.artifact_type == artifact_type)
    if conversation_id:
        # 子代理委派产物：conversation_id 仍是实际产生的子会话（审计口径），
        # parent_conversation_id 指向父会话，主会话的产物面板据此直接聚合。
        filters.append(
            or_(
                AiArtifact.conversation_id == conversation_id,
                AiArtifact.parent_conversation_id == conversation_id,
            )
        )
    if trace_id:
        filters.append(
            or_(
                AiArtifact.trace_id == trace_id,
                AiArtifact.parent_trace_id == trace_id,
            )
        )
    total = await db.scalar(
        select(func.count())
        .select_from(AiArtifact)
        .where(*filters)
    )
    total = int(total or 0)

    stmt = (
        select(AiArtifact)
        .where(*filters)
        .order_by(AiArtifact.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    rows = (await db.scalars(stmt)).all()

    public_base_url = await get_app_public_url()
    items: List[ArtifactListItem] = []
    # 确定性签名：同一产物重算出的 token 与登记时一致，因此这里**不再改写 token_hash**。
    # 旧实现「每列出一次就新签发并覆盖哈希」会把已经发到消息正文里的链接全部吊销
    # （正文用的是登记时那个 token），本接口必须保持只读语义。
    for row in rows:
        expires_at = row.expires_at
        if expires_at is None:
            # 历史记录缺过期时间：补一次（仅此一次写库），否则无法派生 token。
            # 兜底必须用 **UTC**：expires_at 这一列的语义是 UTC（登记时用
            # datetime.now(timezone.utc) 写入），而 datetime.now() 是本地 naive 时间 ——
            # 在 TZ 不是 UTC 的部署上，补出来的过期时间会整体偏移，由它派生的下载 token
            # 也会跟着错。同样规整到整秒，保证「入库值」与「token 派生值」严格一致。
            expires_at = ((row.created_at or datetime.now(timezone.utc)) + DEFAULT_TTL).replace(microsecond=0)
            row.expires_at = expires_at
        items.append(
            ArtifactListItem(
                id=row.id,
                filename=row.filename,
                artifact_type=row.artifact_type,
                mime_type=row.mime_type,
                size=int(row.size or 0),
                conversation_id=row.conversation_id,
                parent_conversation_id=row.parent_conversation_id,
                trace_id=row.trace_id,
                parent_trace_id=row.parent_trace_id,
                created_at=row.created_at,
                expires_at=expires_at,
                download_url=build_download_url(
                    row.id,
                    build_artifact_token(row.id, expires_at),
                    public_base_url=public_base_url,
                ),
            )
        )
    await db.commit()

    return StandardResponse(
        data=ListResponse(
            items=items,
            total=total,
            page=page,
            page_size=page_size,
        )
    )


class ArtifactCountsByTrace(BaseModel):
    """某会话内各 AI 消息 trace_id → 产物数量 的轻量映射（用于按钮显示与角标）。"""
    counts: Dict[str, int]


@router.get(
    "/artifacts/counts",
    response_model=StandardResponse[ArtifactCountsByTrace],
    summary="会话内产物数量统计",
    description="按 conversation_id 一次返回当前用户该会话内各 trace_id 的产物数量，"
    "子代理委派产物按父 trace 归并到对应 AI 消息；仅统计有效 trace_id 非空的产物；"
    "不含文件元信息、不签发下载 token，供前端判断某条 AI 消息是否真有产物及显示数量角标。",
)
async def count_artifacts_by_trace(
    conversation_id: str = Query(..., description="会话 id"),
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    from app.models.artifact import AiArtifact
    from sqlalchemy import func, or_, select

    user_id = _require_numeric_chat_user_id(user_info)

    # 子代理产物把 parent_trace_id 归到父消息；没有父归属时退回产物自身 trace。
    effective_trace_id = func.coalesce(AiArtifact.parent_trace_id, AiArtifact.trace_id)
    rows = (
        await db.execute(
            select(effective_trace_id, func.count())
            .where(
                AiArtifact.owner_user_id == user_id,
                or_(
                    AiArtifact.conversation_id == conversation_id,
                    AiArtifact.parent_conversation_id == conversation_id,
                ),
                effective_trace_id.isnot(None),
            )
            .group_by(effective_trace_id)
        )
    ).all()

    counts: Dict[str, int] = {}
    for trace_id, cnt in rows:
        if trace_id:
            counts[trace_id] = int(cnt)
    return StandardResponse(data=ArtifactCountsByTrace(counts=counts))


class ReusableResultListItem(BaseModel):
    result_id: str
    trace_id: Optional[str] = None
    result_type: str
    origin_type: str
    origin_name: str
    source_type: str
    status: str
    text_excerpt: str
    structured_preview: Optional[Dict[str, Any]] = None
    created_at: Optional[Any] = None
    expires_at: Optional[Any] = None
    is_current: bool = False


def _should_enrich_history_reusable_metadata(user_info: Dict[str, Any]) -> bool:
    """历史接口是否用 Redis 富化可复用结果元数据。

    历史查询已严格自隔离（任何角色都只返回自己的轮次），Redis 读取用的就是
    当前用户自己的键，因此不再需要「管理员跳过富化」的特例——那个特例只会让
    管理员在 EmbedChat 里看不到自己会话的数据徽标。
    """
    return True


def _history_reusable_metadata_window(page: int, page_size: int) -> Dict[str, int]:
    """按 DB 历史页换算 Redis 的 user/assistant 双消息读取窗口。"""
    safe_page = max(1, int(page or 1))
    safe_page_size = max(1, int(page_size or 20))
    window = safe_page_size * 2
    return {"limit": window, "offset": (safe_page - 1) * window}


@router.get(
    "/reusable-results",
    response_model=StandardResponse[ListResponse[ReusableResultListItem]],
    summary="当前会话可复用结果列表",
    description="列出当前用户当前会话中仍可复用的结果摘要，不返回完整 payload、工具参数或凭证。",
)
async def list_reusable_results(
    conversation_id: str = Query(..., min_length=1, description="会话 id"),
    instance_id: Optional[str] = Query(default=None, max_length=128, description="嵌入实例 id"),
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    user_id = _require_chat_user_id(user_info)
    # 活跃会话按实例分桶存储，归属判定必须带上实例，否则多实例嵌入下会误判为不存在。
    if not await _conversation_belongs_to_user(
        db, user_id, conversation_id, instance_id=instance_id
    ):
        raise HTTPException(status_code=404, detail="会话不存在")
    try:
        current, stack, legacy = await asyncio.gather(
            memory_service.get_reusable_result(user_id, conversation_id),
            memory_service.get_reusable_result_stack(user_id, conversation_id),
            memory_service.get_last_data_result(user_id, conversation_id),
        )
    except Exception as exc:
        logger.warning("[ChatAPI] Failed to load reusable result list: %s", exc)
        return StandardResponse(
            data=ListResponse(items=[], total=0, page=1, page_size=10)
        )

    items: List[ReusableResultListItem] = []
    seen: set[str] = set()
    candidates = [(current, True)] + [
        (item, False) for item in reversed(stack or [])
    ]
    for payload, is_current in candidates:
        summary = build_reusable_result_client_summary(
            payload,
            is_current=is_current,
        )
        result_id = str(summary.get("result_id") or "") if summary else ""
        if not summary or not result_id or result_id in seen:
            continue
        seen.add(result_id)
        items.append(ReusableResultListItem(**summary))
        if len(items) >= 10:
            break
    if not items:
        summary = build_reusable_result_client_summary(
            normalize_legacy_data_result(legacy),
            is_current=True,
        )
        result_id = str(summary.get("result_id") or "") if summary else ""
        if summary and result_id:
            items.append(ReusableResultListItem(**summary))

    return StandardResponse(
        data=ListResponse(
            items=items,
            total=len(items),
            page=1,
            page_size=10,
        )
    )

class SkillMeta(BaseModel):
    id: Optional[str] = Field(default=None, description="技能 ID")
    name: Optional[str] = Field(default=None, description="SKILL.md Frontmatter name")
    description: Optional[str] = Field(default=None, description="SKILL.md Frontmatter description")
    # 技能来源口径：前端 handleSelectSkill 会同时写进附件与这里（global/public=公共，personal=个人）。
    # 必须显式声明：Pydantic 2 默认 extra='ignore'，未声明的字段会被**静默丢弃**，而历史消息是
    # 用 msg.model_dump() 还原的，一丢就再也拿不回来——个人技能会被当成公共技能去解析与判禁用。
    scope: Optional[str] = Field(
        default=None, description="技能来源口径：personal（个人库）或 global/public（公共库）"
    )

    @field_validator("scope", mode="before")
    @classmethod
    def _normalize_scope(cls, value: Any) -> Optional[str]:
        """归一化 scope；未知取值按"未指定"处理，**绝不因为客户端写了怪值而 500**。"""
        return normalize_skill_scope(value, source="SkillMeta.scope")


class ChatFile(BaseModel):
    type: Optional[str] = Field(default=None, description="附件类型，如 skill 表示技能工作流")
    url: str = Field(..., description="附件可访问静态 URL")
    filename: str = Field(..., description="附件原始文件名")
    size: int = Field(..., description="文件字节大小")
    ext: str = Field(..., description="文件后缀名")
    skillMeta: Optional[SkillMeta] = Field(default=None, description="技能 Frontmatter 元数据（type=skill 时）")
    skill_meta: Optional[SkillMeta] = Field(default=None, description="skillMeta 蛇形命名别名")
    # 与 SkillMeta.scope 同源，前端两处都发；下游（注入器的挂载解析、禁用过滤）先看顶层再看
    # skillMeta，因此两处都必须能带回来（见 app/utils/skill_metadata.is_personal_skill_attachment）。
    scope: Optional[str] = Field(
        default=None, description="技能来源口径：personal（个人库）或 global/public（公共库）"
    )

    @field_validator("scope", mode="before")
    @classmethod
    def _normalize_scope(cls, value: Any) -> Optional[str]:
        """归一化 scope；未知取值按"未指定"处理，**绝不因为客户端写了怪值而 500**。"""
        return normalize_skill_scope(value, source="ChatFile.scope")

class ChatMessage(BaseModel):
    role: str = Field(..., pattern="^(user|assistant|system)$")
    content: str
    files: Optional[List[ChatFile]] = Field(default=None, description="单条消息挂载的附件")


class ChatBIQuickContext(BaseModel):
    """快捷按钮的内部路由提示；不进入用户消息和模型可见正文。"""

    source: Literal["chatbi_result"]
    result_id: Optional[str] = Field(default=None, max_length=128)
    requires_fresh_data: bool = True


class ChatCompletionRequest(BaseModel):
    messages: List[ChatMessage]
    stream: bool = False
    model: Optional[str] = None
    agent_id: Optional[str] = None
    version_id: Optional[str] = None
    conversation_id: Optional[str] = None  # 服务端对话记忆 ID
    enable_multi_agent: bool = True        # 是否启用多智能体协同
    knowledge_dataset_ids: Optional[List[str]] = Field(
        default=None,
        description="本轮结构化指定的 RAGFlow 知识库 dataset ID 列表（优先于消息内文本提示）",
    )
    metadata_dataset_ids: Optional[List[str]] = Field(
        default=None,
        description="本轮结构化指定的 MetaDataset ID 列表（优先于会话挂载；仍需通过权限校验）",
    )
    # 兼容旧字段名：历史客户端/集成仍可继续传 debug_options。
    execution_options: Optional[Dict[str, Any]] = Field(
        default=None,
        validation_alias=AliasChoices("execution_options", "debug_options"),
        description="本轮执行覆盖项（模型/思考/温度等）；旧字段名 debug_options 仍兼容",
    )
    permission_options: Optional[Dict[str, Any]] = None
    grounding_action: Optional[Dict[str, Any]] = Field(
        default=None,
        description="事实取证卡片触发的结构化动作，仅影响当前轮",
    )
    client_request_id: Optional[str] = Field(
        default=None,
        max_length=128,
        description="客户端一次发送意图的幂等 ID；网络重试应复用同一 ID",
    )
    reusable_result_id: Optional[str] = Field(
        default=None,
        max_length=128,
        description="用户明确选择用于下一轮分析的会话结果 ID",
    )
    quick_context: Optional[ChatBIQuickContext] = Field(
        default=None,
        description="快捷结果追问的内部路由元数据，不展示给用户",
    )


def validate_chat_completion_messages(
    messages: List[ChatMessage],
    conversation_id: Optional[str] = None,
) -> None:
    """校验完成请求的当前轮边界，避免把历史 assistant 消息当成本轮问题。"""
    if not messages:
        raise HTTPException(status_code=400, detail="Messages list cannot be empty")

    latest = messages[-1]
    if latest.role != "user":
        raise HTTPException(
            status_code=400,
            detail="最后一条消息必须是当前用户消息",
        )
    if not latest.content.strip():
        raise HTTPException(status_code=400, detail="当前用户消息不能为空")


class ConversationResourceScopeRequest(BaseModel):
    project_name: str = ""
    datasets: List[Dict[str, Any]] = Field(default_factory=list)
    knowledge_bases: List[Dict[str, Any]] = Field(default_factory=list)
    skills: List[Dict[str, Any]] = Field(default_factory=list)
    mcp_tools: List[Dict[str, Any]] = Field(default_factory=list)


async def _normalize_conversation_resource_scope(
    db: AsyncSession,
    user_info: Dict[str, Any],
    raw_scope: Dict[str, Any],
) -> Dict[str, Any]:
    """把客户端提交的资源 token 收敛为当前用户可见目录中的可信快照。"""
    return await normalize_resource_scope_for_user(db, user_info, raw_scope)


class ChatCompletionResponse(BaseModel):
    content: str
    intent: str
    confidence: Optional[float] = None
    reasoning: Optional[str] = None
    model: Optional[str] = None
    trace_id: Optional[str] = None


class ChatCancelRequest(BaseModel):
    conversation_id: str = Field(..., description="要取消本轮生成并释放运行锁的会话 ID")
    trace_id: Optional[str] = Field(default=None, description="可选，用于日志关联")


class ChatCancelResponse(BaseModel):
    success: bool
    lane_released: bool
    session_locks_released: int = 0
    run_cancelled: bool = False
    canvas_stopped: int = 0


class ToolPermissionConfirmRequest(BaseModel):
    confirmed: bool = Field(..., description="是否允许执行该工具调用")
    scope: Literal["once", "session"] = Field(
        default="once",
        description="授权范围：once 仅本次；session 本会话内该工具不再确认",
    )


class RuntimeApprovalModeUpdateRequest(BaseModel):
    approval_mode: str = Field(..., description="目标审批模式：ask / allow / deny / unattended")
    from_approval_mode: Optional[str] = Field(
        default=None,
        description="切换前的审批模式，用于校验是否放宽；缺省时用运行时覆盖的现值",
    )
    instance_id: Optional[str] = Field(
        default=None, max_length=128, description="嵌入实例 id"
    )


class ExternalExecutionResultItem(BaseModel):
    id: str = Field(..., description="tool_call id")
    name: str = Field(..., description="tool name")
    output: str = Field(..., description="tool execution output text")
    state: str = Field(default="success", description="tool result state")


class ExternalExecutionResumeRequest(BaseModel):
    results: list[ExternalExecutionResultItem] = Field(
        ...,
        description="外部执行工具返回结果列表",
    )


from app.schemas.response import StandardResponse

class GreetingResponse(BaseModel):
    greeting: str = Field(..., description="欢迎语内容")


class DatasetNavigationResponse(BaseModel):
    dataset_count: int = Field(..., description="当前用户可访问的数据集数量")
    dataset_menu_hash: str = Field(..., description="当前授权数据目录的内容指纹，用于判断导航是否变化")
    generated_at: str = Field(..., description="本次导航生成时间")
    groups: List[Dict[str, Any]] = Field(default_factory=list, description="按标签分组的数据集导航")
    markdown: str = Field(..., description="含 quick 按钮的 Markdown 导航内容")
    is_fallback: bool = Field(..., description="标记当前是否是降级到兜底模板的数据")
    has_datasets: bool = Field(default=True, description="当前用户是否有可用数据集")
    from_cache: bool = Field(default=False, description="本次结果是否来自缓存")
    llm_generation_failed: bool = Field(
        default=False,
        description="本次生成是否因 LLM 调用失败而降级到兜底模板",
    )
    llm_error_message: Optional[str] = Field(
        default=None,
        description="LLM 生成失败时的简要错误信息（供前端提示）",
    )


class DatasetMenuClickRequest(BaseModel):
    query: str = Field(..., description="用户点击的完整 quick 问题")
    label: Optional[str] = Field(default=None, description="按钮短标签")
    group_id: Optional[str] = Field(default=None, description="业务场景卡片 ID")
    dataset_menu_hash: Optional[str] = Field(
        default=None,
        description="已废弃，仅保留兼容；点击统计按 user_id 存储",
    )


class DatasetGroupRefreshRequest(BaseModel):
    group_title: str = Field(..., description="业务场景卡片标题")
    tables: List[str] = Field(..., description="关联的数据表术语列表")
    dataset_menu_hash: Optional[str] = Field(default=None, description="当前数据目录 hash，用于短期去重隔离")
    group_id: Optional[str] = Field(default=None, description="业务场景卡片 ID，用于短期去重隔离")
    exclude_questions: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="当前页面已展示的问题列表，后端刷新时应避免重复或相似",
    )
    purpose: str = Field(
        default="questions",
        description="刷新目标：questions=推荐问题，followups=继续追问",
    )


class DatasetTableColumnInfo(BaseModel):
    name: str = Field(..., description="物理字段名")
    term: str = Field(default="", description="业务字段名")
    type: str = Field(default="", description="字段类型")
    description: str = Field(default="", description="字段描述")


class DatasetTableRecommendRequest(BaseModel):
    table: str = Field(..., description="数据表业务术语名")
    physical_table_name: Optional[str] = Field(default=None, description="物理表名")
    dataset_name: Optional[str] = Field(default=None, description="所属数据集名称")
    columns: List[DatasetTableColumnInfo] = Field(default_factory=list, description="门户已下发的字段定义")


class DatasetGroupQuestion(BaseModel):
    label: str = Field(..., description="问题短标签")
    query: str = Field(..., description="点击触发的完整查询指令")
    type: str = Field(default="dynamic", description="类型，固定为 dynamic")


class DatasetGroupRefreshResponse(BaseModel):
    questions: List[DatasetGroupQuestion] = Field(..., description="重新生成的推荐问题列表")
    refresh_disabled_reason: Optional[str] = Field(
        default=None,
        description="未返回新问题时的可读原因，例如短期内已无更多不同问题",
    )



@router.get("/greeting", 
    response_model=StandardResponse[GreetingResponse],
    summary="获取欢迎语",
    description="获取系统动态生成的欢迎语配置。"
)
async def get_greeting():
    """
    Get a dynamically generated welcome message.
    """
    greeting = await agent_service.generate_greeting()
    # return {"greeting": greeting} -> Wrap
    return StandardResponse(data=GreetingResponse(greeting=greeting))


@router.get(
    "/dataset-menu",
    response_model=StandardResponse[DatasetNavigationResponse],
    summary="获取我的数据门户",
    description="基于当前用户授权的 {dataset_menu} 目录，由 LLM 生成我的数据门户与 quick 追问建议，供 /dataset_portal 系统指令使用。",
)
async def get_dataset_menu_navigation(
    refresh: bool = False,
    db: AsyncSession = Depends(get_db_session),
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    from app.services.dataset_navigation_service import DatasetNavigationService

    user_id = _require_numeric_chat_user_id(user_info)
    is_admin = user_info.get("role") == "admin"
    payload = await DatasetNavigationService.build_navigation_for_user(
        db,
        user_id=user_id,
        is_admin=is_admin,
        force_refresh=refresh,
    )
    return StandardResponse(data=DatasetNavigationResponse(**payload))


@router.post(
    "/cancel",
    response_model=StandardResponse[ChatCancelResponse],
    summary="取消当前会话运行并释放锁",
    description="用户在前端终止生成时调用：取消本轮生成任务、停止同会话代码画布进程，并释放会话运行锁。",
)
async def cancel_chat_completion(
    request: ChatCancelRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    from app.services.ai.runtime.conversation_run_cancel import cancel_conversation_run

    conversation_id = (request.conversation_id or "").strip()
    if not conversation_id:
        raise HTTPException(status_code=400, detail="conversation_id is required")

    lane_user_id = _require_chat_user_id(user_info)
    result = await cancel_conversation_run(
        user_id=lane_user_id,
        conversation_id=conversation_id,
        trace_id=request.trace_id,
    )
    return StandardResponse(data=ChatCancelResponse(**result))


@router.post(
    "/dataset-menu/click",
    response_model=StandardResponse[Dict[str, bool]],
    summary="记录我的数据门户点击偏好",
    description="记录用户在 /dataset_portal 中点击的 quick 问题，用于同一数据目录下的个性化排序。",
)
async def record_dataset_menu_question_click(
    request: DatasetMenuClickRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    from app.services.dataset_navigation_service import DatasetNavigationService

    user_id = _require_numeric_chat_user_id(user_info)
    is_admin = user_info.get("role") == "admin"
    await DatasetNavigationService.record_question_click(
        user_id=user_id,
        is_admin=is_admin,
        query=request.query,
        label=request.label,
        group_id=request.group_id,
    )
    return StandardResponse(data={"success": True})


@router.post(
    "/dataset-menu/click/clear",
    response_model=StandardResponse[Dict[str, bool]],
    summary="从我的常问中移除问题",
    description="清除用户在数据门户中对某条 quick 问题的点击记录，用于「我常问」个性化列表的删除清理。",
)
async def clear_dataset_menu_question_click(
    request: DatasetMenuClickRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    from app.services.dataset_navigation_service import DatasetNavigationService

    user_id = _require_numeric_chat_user_id(user_info)
    is_admin = user_info.get("role") == "admin"
    cleared = await DatasetNavigationService.clear_question_click(
        user_id=user_id,
        is_admin=is_admin,
        query=request.query,
    )
    return StandardResponse(data={"success": cleared})


@router.post(
    "/dataset-menu/refresh-group-questions",
    response_model=StandardResponse[DatasetGroupRefreshResponse],
    summary="局部刷新当前数据门户场景卡片下的推荐问题",
    description="针对单个数据门户场景卡片，调用大模型在线实时生成 3 个推荐问题并返回。",
)
async def refresh_group_questions(
    request: DatasetGroupRefreshRequest,
    db: AsyncSession = Depends(get_db_session),
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    from app.services.dataset_navigation_service import DatasetNavigationService

    purpose = str(request.purpose or "questions").strip().lower()
    user_id = _require_numeric_chat_user_id(user_info)
    is_admin = user_info.get("role") == "admin"
    if purpose == "followups":
        questions = await DatasetNavigationService.refresh_group_followups(
            db,
            group_title=request.group_title,
            tables=request.tables,
            user_id=user_id,
            is_admin=is_admin,
            group_id=request.group_id or "",
            exclude_questions=request.exclude_questions,
        )
    else:
        questions = await DatasetNavigationService.refresh_group_questions(
            db,
            group_title=request.group_title,
            tables=request.tables,
            user_id=user_id,
            is_admin=is_admin,
            group_id=request.group_id or "",
            exclude_questions=request.exclude_questions,
        )
    reason = None if questions else "暂无更多不同问题，稍后再试"
    return StandardResponse(
        data=DatasetGroupRefreshResponse(
            questions=questions,
            refresh_disabled_reason=reason,
        )
    )


@router.post(
    "/dataset-menu/recommend-table-questions",
    response_model=StandardResponse[DatasetGroupRefreshResponse],
    summary="基于单表字段定义生成推荐提问",
    description="数据门户表级「推荐提问」专用接口：仅依据字段元数据生成 quick 按钮，不触发 ChatBI 查数。",
)
async def recommend_table_questions(
    request: DatasetTableRecommendRequest,
    db: AsyncSession = Depends(get_db_session),
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    from app.services.dataset_navigation_service import DatasetNavigationService

    questions = await DatasetNavigationService.recommend_table_questions(
        db,
        table=request.table,
        physical_table_name=request.physical_table_name or "",
        dataset_name=request.dataset_name or "",
        columns=[col.model_dump() for col in request.columns],
    )
    return StandardResponse(data=DatasetGroupRefreshResponse(questions=questions))


class FileAttachment(BaseModel):
    """会话消息中的附件条目。字段与前端 `ChatFile` 保持一致，
    同时 `extra="allow"` 保留如 skillMeta/memoryMeta 等可选附带元数据。"""
    model_config = {"extra": "allow"}

    type: Optional[str] = None
    url: Optional[str] = None
    filename: Optional[str] = None
    size: Optional[int] = None
    ext: Optional[str] = None


class ProcessTimelineItem(BaseModel):
    """流程时间线条目。`process_timeline` 高度异构（log/text/todo 三种 kind），
    这里仅收敛最常见的跨 kind 字段，`extra="allow"` 保留各自专属字段
    （如 log 的 execution_time_ms/subagent、text 的 sourceId/sourceLabel 等）。"""
    model_config = {"extra": "allow"}

    kind: Optional[str] = None
    # log kind 的 id 可以是 string 或 number（前端契约 `string | number`）
    id: Optional[Union[str, int]] = None
    title: Optional[str] = None
    status: Optional[str] = None
    textKind: Optional[str] = None
    content: Optional[str] = None
    details: Optional[str] = None
    isExpanded: Optional[bool] = False
    pending: Optional[bool] = False
    children: Optional[List["ProcessTimelineItem"]] = None
    # todo kind 专属字段（content/status 二元的待办列表）+ 计数
    todos: Optional[List[Dict[str, Any]]] = None
    counts: Optional[Dict[str, Any]] = None
    # 终态标记：本轮清单已终结（成功/失败/取消），前端据此不再渲染「进行中」
    settled: Optional[bool] = None
    settledStatus: Optional[str] = None


def _agent_identity_fields(agent_id: Any, agent_map: Dict[str, tuple]) -> Dict[str, Any]:
    """取历史条目的智能体身份字段（dict 形态）。

    与 `_apply_agent_identity` 同源：元组顺序只在这里解包一次，避免多处下标各写各的。
    """
    identity = agent_map.get(str(agent_id)) if agent_id is not None else None
    if not identity:
        return {"agent_name": None, "agent_display_name": None, "agent_avatar_url": None}
    return {
        "agent_name": identity[0],
        "agent_display_name": identity[1],
        "agent_avatar_url": identity[2] if len(identity) > 2 else None,
    }


def _resolve_agent_identity(
    item: Any,
    agent_map: Dict[str, tuple],
    redis_identity_by_trace: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """按「行内快照 → Redis 快照 → ai_agents 直查」解析出身份字段。

    抽成独立函数是因为另有一条纯 dict 的调用路径（Redis 为空时从 DB 恢复会话），
    两边必须用同一套优先级，否则同一个会话在「正常打开」与「缓存失效后恢复」两种
    情况下会显示出不同的名字。
    """
    snapshot_name = getattr(item, "agent_name", None)
    snapshot_display = getattr(item, "agent_display_name", None)
    lookup = _agent_identity_fields(getattr(item, "agent_id", None), agent_map)

    # 1) 写入时刻固化的快照（V201/V101 之后的行）：名字直接用，头像仍要查
    if snapshot_name or snapshot_display:
        return {
            "agent_name": snapshot_name,
            "agent_display_name": snapshot_display,
            "agent_avatar_url": lookup["agent_avatar_url"],
        }

    # 2) Redis 里同一轮的快照：比「智能体当前叫什么」更接近当时
    trace_key = str(getattr(item, "trace_id", "") or "")
    redis_identity = (redis_identity_by_trace or {}).get(trace_key)
    if redis_identity:
        lookup["agent_name"] = redis_identity.get("agent_name") or lookup["agent_name"]
        lookup["agent_display_name"] = (
            redis_identity.get("agent_display_name") or lookup["agent_display_name"]
        )
    return lookup


def _apply_agent_identity(
    item: Any,
    agent_map: Dict[str, tuple],
    redis_identity_by_trace: Optional[Dict[str, Dict[str, Any]]] = None,
) -> None:
    """把智能体身份回填到历史条目。

    回填顺序（越接近「当时」的越优先）：

    1. **行内快照** —— V201/V101 之后写入的行自带 ``agent_name``/``agent_display_name``，
       这是最权威的，直接用，不再查任何表；
    2. **Redis 快照** —— 存量行没有快照，但同一轮在 Redis 历史里存了名字（写入时
       `memory_service.add_message` 带了 `agent_name`/`agent_display_name`）；
    3. **ai_agents 直查** —— 前两者都缺时，按 `agent_id` 查当前名字。

    第 3 步用的是 ``load_agent_identity_map``（不套可见性过滤）。旧实现走
    ``list_agents``，非管理员会被过滤成只剩自己创建的智能体，导致普通用户打开
    「主助手」的历史会话时查不到名字、界面上「谁回答的」变成空白。

    头像只在第 3 步能取到：Redis 历史没落头像字段。缺失时保持 None，前端继承全局
    AI 形象。
    """
    fields = _resolve_agent_identity(item, agent_map, redis_identity_by_trace)
    item.agent_name = fields["agent_name"]
    item.agent_display_name = fields["agent_display_name"]
    item.agent_avatar_url = fields["agent_avatar_url"]


class ConversationMessage(BaseModel):
    """结构化收敛的会话消息体。涵盖 user/assistant 各类已知字段，
    同时 `extra="allow"` 容忍历史遗留的未声明字段，避免解析失败。"""
    model_config = {"extra": "allow"}

    role: Optional[str] = None
    content: Optional[str] = None
    timestamp: Optional[datetime] = None
    trace_id: Optional[str] = None

    # token 用量 / 结构化输出标记
    prompt_tokens: Optional[int] = 0
    completion_tokens: Optional[int] = 0
    total_tokens: Optional[int] = 0
    has_data_output: Optional[bool] = False

    # assistant 消息专属元数据
    agent_name: Optional[str] = None
    agent_type: Optional[str] = None
    agent_display_name: Optional[str] = None
    # 智能体专属头像（短路径）；为空表示该智能体未单独设置，前端继承全局 AI 形象
    agent_avatar_url: Optional[str] = None
    reasoning_content: Optional[str] = None
    process_timeline: Optional[List[ProcessTimelineItem]] = None
    feedback: Optional[Any] = None
    files: Optional[List[FileAttachment]] = None


class ConversationHistoryResponse(BaseModel):

    conversation_id: str = Field(..., description="会话ID")
    messages: List[ConversationMessage] = Field(..., description="消息列表")


class ConversationRunStatusResponse(BaseModel):
    active: bool = False
    trace_id: Optional[str] = None
    ttl_seconds: Optional[int] = None
    # 后端是否给出了可信结论。Redis 异常 / 运行锁被关闭时为 False，前端应保留
    # 上次锁态并退避重试，而不是把「查不到」当成「已结束」。
    available: bool = True
    sandbox_degraded: bool = False
    sandbox_degraded_message: Optional[str] = None


class ActiveConversationRunItem(BaseModel):
    """一条仍在运行的会话记录。"""

    conversation_id: str
    trace_id: Optional[str] = None
    ttl_seconds: Optional[int] = None
    # active=续约正常；stale=续约已停（疑似僵死或孤儿锁）
    state: str = "active"


class ActiveConversationRunsResponse(BaseModel):
    """当前用户进行中的会话列表。"""

    ttl_seconds: int = 0
    # 剩余 TTL 低于该值即判为 stale，随锁 TTL 配置变化，前端不自行推算
    stale_before_ttl_seconds: int = 0
    items: List[ActiveConversationRunItem] = Field(default_factory=list)


@router.get(
    "/conversation/{conversation_id}/run-status",
    response_model=StandardResponse[ConversationRunStatusResponse],
    summary="获取会话当前运行状态",
    description="读取当前用户会话的 Redis 运行锁状态，用于断线恢复期间阻止重复发送。",
)
async def get_conversation_run_status(
    conversation_id: str,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    from app.services.ai.runtime.session_run_lane import conversation_run_lane

    user_id = _require_chat_user_id(user_info)
    status = await conversation_run_lane.get_status(
        user_id=user_id,
        conversation_id=conversation_id,
    )
    # 携带会话级沙箱降级提示（降级运行、Bash 不可用），供前端展示明确通知。
    try:
        from app.services.ai.runtime.sandbox_degradation import get_sandbox_degraded

        degraded_msg = await get_sandbox_degraded(user_id, conversation_id)
    except Exception:
        degraded_msg = None
    if degraded_msg:
        status["sandbox_degraded"] = True
        status["sandbox_degraded_message"] = degraded_msg
    else:
        status["sandbox_degraded"] = False
        status["sandbox_degraded_message"] = None
    return StandardResponse(data=ConversationRunStatusResponse(**status))


@router.get(
    "/active-runs",
    response_model=StandardResponse[ActiveConversationRunsResponse],
    summary="列出当前用户进行中的会话",
    description=(
        "读取当前身份在 Redis 中的会话运行锁，返回仍在运行的会话列表，"
        "并区分「续约正常」与「疑似僵死（续约已停的孤儿锁）」。"
        "供 EmbedChat 顶部「进行中的会话」面板展示与强制终止。纯只读，不修改任何锁。"
    ),
)
async def list_active_conversation_runs(
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    from app.services.ai.runtime.session_run_lane import conversation_run_lane

    # 注意路径必须是 /chat/active-runs：写成 /conversation/active-runs 会被
    # /conversation/{conversation_id} 抢先匹配。
    user_id = _require_chat_user_id(user_info)
    snapshot = await conversation_run_lane.list_active(user_id=user_id)
    return StandardResponse(data=ActiveConversationRunsResponse(**snapshot))


class ConversationStreamEventsResponse(BaseModel):
    events: List[Dict[str, Any]] = Field(default_factory=list)
    next_seq: int = 0
    run_active: bool = False
    # 与 run-status 的 available 同口径：false 表示 Redis/运行锁不可用，
    # 本轮「看起来结束了」并不可信，前端不得据此永久停掉事件续显。
    run_available: bool = True


@router.get(
    "/conversation/{conversation_id}/stream-events",
    response_model=StandardResponse[ConversationStreamEventsResponse],
    summary="增量拉取会话正在运行的过程事件",
    description=(
        "读取 Redis 中的会话流事件日志，返回 seq 大于 after_seq 的事件，"
        "供 EmbedChat 在切回页面后继续显示思考、工具时间线与正文推进。"
        "事件日志只用于过程可视化，本轮最终内容仍以历史接口为准。"
    ),
)
async def get_conversation_stream_events(
    conversation_id: str,
    after_seq: int = 0,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    from app.services.ai.runtime.conversation_stream_journal import conversation_stream_journal
    from app.services.ai.runtime.session_run_lane import conversation_run_lane

    user_id = _require_chat_user_id(user_info)
    batch = await conversation_stream_journal.read_after(
        user_id=user_id,
        conversation_id=conversation_id,
        after_seq=after_seq,
    )
    try:
        run_status = await conversation_run_lane.get_status(
            user_id=user_id,
            conversation_id=conversation_id,
        )
        run_active = bool(run_status.get("active"))
        run_available = bool(run_status.get("available", True))
    except Exception:
        run_active = False
        run_available = False
    payload = {
        "events": batch.get("events") or [],
        "next_seq": int(batch.get("next_seq") or 0),
        "run_active": run_active,
        "run_available": run_available,
    }
    return StandardResponse(data=ConversationStreamEventsResponse(**payload))


def _audit_query_candidates(content: str) -> list[str]:
    """生成 Redis 末尾消息与 DB 审计记录的匹配候选，兼容 @mention 前缀剥离。"""
    import re

    text = str(content or "")
    candidates = [text]
    mention_match = re.match(r"^[@＠]([^\s]+)\s+(.*)$", text, re.DOTALL)
    if mention_match:
        stripped = mention_match.group(2).strip()
        if stripped and stripped not in candidates:
            candidates.append(stripped)
    return candidates


def _merge_latest_audit_assistant(
    history: list[dict[str, Any]],
    audit_messages: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """仅补齐 Redis 尾部 user 对应的缺失 assistant，避免重复整段历史。"""
    if not history or history[-1].get("role") != "user":
        return history
    candidates = set(_audit_query_candidates(str(history[-1].get("content") or "")))
    existing_trace_ids = {
        str(message.get("trace_id"))
        for message in history
        if message.get("trace_id")
    }
    for item in audit_messages:
        assistant = item.get("assistant")
        if (
            str(item.get("query") or "") in candidates
            and isinstance(assistant, dict)
            and assistant.get("trace_id")
            and str(assistant["trace_id"]) not in existing_trace_ids
        ):
            return [*history, assistant]
    return history


@router.get("/conversation/{conversation_id}",
    response_model=StandardResponse[ConversationHistoryResponse],
    summary="获取会话历史",
    description="从服务端内存 (Redis) 获取指定会话的历史记录，若缓存失效则自动从数据库持久化记录中回退恢复。"
)
async def get_conversation_history(
    conversation_id: str,
    limit: Optional[int] = 50,
    offset: int = 0,
    request: Request = None,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Retrieve conversation history from server-side memory (Redis),
    with automatic database audit log recovery fallback.
    """
    user_id = _require_chat_user_id(user_info)
    
    from app.services.ai.memory_service import memory_service
    
    history = await memory_service.get_history(user_id, conversation_id, limit=limit, offset=offset)

    # Redis 可能已写入当前 user，但 assistant 仍在取消/收尾过程中；此时不能因为
    # history 非空就跳过数据库恢复，否则刷新会话会停在最后一条 user 消息。
    if history and history[-1].get("role") == "user":
        from app.models.audit import AgentExecutionHistory
        from sqlalchemy import select

        latest_user_content = str(history[-1].get("content") or "")
        query_candidates = _audit_query_candidates(latest_user_content)
        stmt = (
            select(AgentExecutionHistory)
            .where(
                AgentExecutionHistory.conversation_id == conversation_id,
                AgentExecutionHistory.user_id == user_id,
                AgentExecutionHistory.query.in_(query_candidates),
            )
            .order_by(AgentExecutionHistory.created_at.desc())
            .limit(5)
        )
        db_res = await db.execute(stmt)
        audit_messages = []
        for record in db_res.scalars().all():
            if not (record.summary or record.process_timeline or record.reasoning_content):
                continue
            audit_messages.append({
                "query": record.query,
                "assistant": {
                    "role": "assistant",
                    "content": record.summary or "",
                    "reasoning_content": record.reasoning_content,
                    "process_timeline": record.process_timeline,
                    "timestamp": record.created_at.isoformat() if record.created_at else None,
                    "trace_id": record.trace_id,
                    "status": record.status,
                    "has_data_output": bool(getattr(record, "has_data_output", 0) or False),
                },
            })
        history = _merge_latest_audit_assistant(history, audit_messages)

    # Enrich Redis-backed assistant messages so the frontend can keep the same
    # message actions available after a page reload. agent_type / agent_display_name
    # are now persisted at write time; we only fall back to a full agent lookup
    # for legacy entries that lack them.
    agent_type_by_name: Dict[str, str] = {}
    needs_agent_lookup = False
    for message in history[:50]:
        if message.get("role") == "assistant" and message.get("agent_name") and not message.get("agent_type"):
            needs_agent_lookup = True
            break
    if needs_agent_lookup:
        try:
            from app.services.ai.agent_manager import AgentManagerService
            all_agents = await AgentManagerService.list_agents(db, user=user_info)
            for agent in all_agents:
                agent_type = getattr(agent, "agent_type", None) or "GENERAL"
                agent_type = getattr(agent_type, "value", agent_type)
                agent_type_by_name[str(agent.name)] = str(agent_type)
        except Exception:
            pass

    for message in history:
        if message.get("role") == "assistant" and message.get("agent_name") and not message.get("agent_type"):
            agent_type = agent_type_by_name.get(str(message["agent_name"]))
            if agent_type:
                message["agent_type"] = agent_type
    
    # Fallback to DB audit logs if Redis cache is empty/expired
    if not history:
        from app.models.audit import AgentExecutionHistory
        from sqlalchemy import select
        
        stmt = select(AgentExecutionHistory).where(
            AgentExecutionHistory.conversation_id == conversation_id,
            AgentExecutionHistory.user_id == user_id,
        )
            
        stmt = stmt.order_by(AgentExecutionHistory.created_at.asc())
        
        db_res = await db.execute(stmt)
        records = db_res.scalars().all()
        
        # 身份与类型都按本批 agent_id 精确查：走 list_agents 会被可见性过滤，
        # 普通用户恢复自己的会话时同样会丢掉智能体名。
        agent_map = {}
        agent_type_by_id = {}
        try:
            from app.services.ai.agent_manager import load_agent_identity_map
            from app.models.agent import AIAgent

            record_agent_ids = sorted({str(r.agent_id) for r in records if r.agent_id})
            if record_agent_ids:
                agent_map = await load_agent_identity_map(db, record_agent_ids)
                type_rows = (
                    await db.execute(
                        select(AIAgent.id, AIAgent.agent_type).where(
                            AIAgent.id.in_(record_agent_ids)
                        )
                    )
                ).all()
                for type_row in type_rows:
                    raw_type = type_row[1] or "GENERAL"
                    agent_type_by_id[str(type_row[0])] = str(getattr(raw_type, "value", raw_type))
        except Exception:
            pass
            
        fallback_history = []
        for r in records:
            agent_identity = _resolve_agent_identity(r, agent_map)
            agent_name = agent_identity["agent_name"]
            agent_display_name = agent_identity["agent_display_name"]
            agent_avatar_url = agent_identity["agent_avatar_url"]
                
            # Each record has a query (user message) and a summary (assistant reply)
            if r.query:
                fallback_history.append({
                    "role": "user",
                    "content": r.query,
                    "timestamp": r.created_at.isoformat() if r.created_at else None
                })
            if r.summary or r.process_timeline or r.reasoning_content:
                fallback_history.append({
                    "role": "assistant",
                    "content": r.summary or "",
                    "reasoning_content": r.reasoning_content,
                    "process_timeline": r.process_timeline,
                    "timestamp": r.created_at.isoformat() if r.created_at else None,
                    "agent_name": agent_name,
                    "agent_display_name": agent_display_name,
                    "agent_avatar_url": agent_avatar_url,
                    "agent_type": agent_type_by_id.get(str(r.agent_id)) or "GENERAL",
                    "trace_id": r.trace_id,
                    "feedback": r.feedback,
                    "prompt_tokens": int(r.prompt_tokens or 0),
                    "completion_tokens": int(r.completion_tokens or 0),
                    "total_tokens": int(r.total_tokens or 0),
                    "has_data_output": bool(getattr(r, "has_data_output", 0) or False)
                })
        history = fallback_history
        
    # 引用详情走 Redis 旁路存储，覆盖上面三条来源（Redis 正常 / 审计合并 / DB 兜底），
    # 在此汇合点统一回填一次，避免每个分支各补一遍。
    detail_trace_ids = [
        str(message.get("trace_id"))
        for message in history
        if message.get("role") == "assistant" and message.get("trace_id")
    ]
    if detail_trace_ids:
        from app.services.ai.knowledge_citation_store import knowledge_citation_store

        details_by_trace = await knowledge_citation_store.load_many(detail_trace_ids)
        for message in history:
            if message.get("role") != "assistant":
                continue
            found = details_by_trace.get(str(message.get("trace_id") or ""))
            if found:
                message["citations"] = found

    return StandardResponse(data=ConversationHistoryResponse(
        conversation_id=conversation_id,
        messages=history
    ))


async def _load_active_chat_model(db: AsyncSession, model_name: str):
    """按 `model_id` 取一条启用的模型记录；查不到返回 None。"""
    from sqlalchemy import select

    from app.models.ai_model import AIModel

    result = await db.execute(
        select(AIModel).where(
            AIModel.model_id == model_name,
            AIModel.is_active.is_(True),
        )
    )
    return result.scalar_one_or_none()


async def _load_conversation_agent_models(
    db: AsyncSession, *, conversation_id: str, user_id: Any
) -> tuple[str, str]:
    """反查该会话所属智能体的已发布版本模型：返回 (主模型, 合成模型)。

    输入框没有手动选模型时，前端不会传 `model_id`，端点此前只能退回
    `agent_context_max_tokens`——那是**系统设置里的可配置项**（初始值 64k，见
    系统设置 · 系统配置，迁移 V126 写入），不是常量；而执行期预算是按版本模型
    （以及独立配置的合成模型）的真实窗口算的。两者不相等时分母就与实际不符
    （配置 64k 而模型 128k 时界面显示偏满、模型 32k 时显示偏空——以为还能装，
    其实已经该压缩了）。注意两种「本来就该用配置值」的情形：模型注册表没配
    `context_size`，或会话走的是系统默认模型（执行期对这两类不采纳模型窗口）。
    会话没有独立表，智能体归属取该会话最近一条执行历史。
    """
    from sqlalchemy import desc, select

    from app.models.agent import AIAgentVersion
    from app.models.audit import AgentExecutionHistory

    stmt = (
        select(AgentExecutionHistory.agent_id)
        .where(
            AgentExecutionHistory.conversation_id == conversation_id,
            AgentExecutionHistory.user_id == str(user_id),
        )
        .order_by(desc(AgentExecutionHistory.created_at))
        .limit(1)
    )
    agent_id = (await db.execute(stmt)).scalar_one_or_none()
    if not agent_id:
        return "", ""
    version_stmt = (
        select(AIAgentVersion.model_name, AIAgentVersion.synthesis_model_name)
        .where(
            AIAgentVersion.agent_id == agent_id,
            AIAgentVersion.status == "PUBLISHED",
        )
        .order_by(AIAgentVersion.version_number.desc())
        .limit(1)
    )
    row = (await db.execute(version_stmt)).first()
    if not row:
        return "", ""
    return str(row[0] or "").strip(), str(row[1] or "").strip()


def _merge_context_usage_model_names(
    requested_model_id: Optional[str], agent_models: tuple[str, str]
) -> tuple[str, str]:
    """合并「输入框选中的主模型」与「版本配置的主/合成模型」。

    合成模型**永远**来自版本配置，与用户有没有手动选主模型无关：执行期的预算
    契约是 `min(主模型窗口, 合成模型窗口)`（见 `_runtime_context_metadata`），
    只要漏掉合成模型，用户选一个大窗口模型时水位线分母就会偏大——界面说还装得下，
    后端其实已经按合成模型的窗口开始压缩了。
    """
    agent_primary, agent_synthesis = agent_models
    primary = str(requested_model_id or "").strip() or str(agent_primary or "").strip()
    synthesis = str(agent_synthesis or "").strip()
    if not synthesis or synthesis == primary:
        synthesis = ""
    return primary, synthesis


async def _resolve_context_usage_models(
    db: AsyncSession,
    *,
    conversation_id: str,
    user_id: Any,
    requested_model_id: Optional[str],
) -> tuple[Any, Any]:
    """解析水位线要用的 (主模型行, 合成模型行)；查不到的一侧为 None。

    合成模型**无条件**反查：它只存在于版本配置里，而执行期预算是主模型与合成模型
    窗口的较小值。曾经只在「没传 model_id」时才反查，用户手动选大窗口模型时合成
    模型就被丢掉，水位线分母偏大。
    """
    primary_name, synthesis_name = _merge_context_usage_model_names(
        requested_model_id,
        await _load_conversation_agent_models(
            db, conversation_id=conversation_id, user_id=user_id
        ),
    )
    primary_row = await _load_active_chat_model(db, primary_name) if primary_name else None
    synthesis_row = (
        await _load_active_chat_model(db, synthesis_name)
        if synthesis_name and synthesis_name != primary_name
        else None
    )
    return primary_row, synthesis_row


@router.get(
    "/conversation/{conversation_id}/context-usage",
    response_model=StandardResponse[Dict[str, Any]],
    summary="获取会话上下文使用情况",
    description="按 session_status 的同一估算口径返回当前会话上下文使用量，不触发模型调用。",
)
async def get_conversation_context_usage(
    conversation_id: str,
    model_id: Optional[str] = Query(None, description="当前输入框选中的模型 ID"),
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    user_id = _require_chat_user_id(user_info)

    runtime_model_info: Dict[str, Any] = {}
    # 主模型：显式选中的优先，否则跟随智能体默认（版本配置）。两种情况下都要反查
    # 版本配置——合成模型只在那里，而执行期预算是主模型与合成模型的较小窗口。
    requested_model_id = str(model_id or "").strip()
    if db is not None:
        model, synthesis_model = await _resolve_context_usage_models(
            db,
            conversation_id=conversation_id,
            user_id=user_id,
            requested_model_id=requested_model_id,
        )
        if model is not None:
            # 复用 post-route 的预算契约（`_runtime_context_metadata`），**不要**在这里
            # 手搓 runtime_model_info：手搓必然漏字段，而 `estimate_context_usage` 是按
            # 契约键名读取的。此前就漏了 `completion_reserve_tokens`，导致这里走"不扣输出
            # 预留"的兜底公式，输入框水位线（自动压缩触发线 / 请求输入上限）比真实值各
            # 偏大一个 max_output_tokens，并与同一会话的调用统计弹框自相矛盾。
            try:
                from app.services.ai.agent_service import AgentService
                from app.services.ai.config import RuntimeModelInfo

                def _info(row: Any, source: str) -> Any:
                    return RuntimeModelInfo(
                        configured_model=row.model_id,
                        effective_model_id=row.model_id,
                        source=source,
                        context_size=row.context_size,
                        max_output_tokens=row.max_output_tokens,
                    )

                runtime_model_info = await AgentService()._runtime_context_metadata(
                    _info(
                        model,
                        # 与阶段②采纳模型窗口的判据一致：显式选中的模型才用它的窗口。
                        source="runtime_override" if model_id else "agent_config",
                    ),
                    # 执行期预算取主模型与合成模型的较小窗口，这里必须同口径；漏掉
                    # 合成模型会让分母偏大（合成窗口更小时尤其明显）。
                    synthesis_runtime_model_info=(
                        _info(synthesis_model, "agent_config")
                        if synthesis_model is not None
                        else None
                    ),
                )
            except Exception as exc:
                # 预算契约不可用时**不要**退回手搓的字段字典：那份字典正是本接口此前
                # 出错的原因（键名与消费方不一致，水位线会静默偏大）。退化为"运行时模型
                # 未知"，由 `estimate_context_usage` 按 agent_context_max_tokens 配置兜底，
                # 这是该函数为未知模型定义的既有语义。
                logger.warning(
                    "Failed to build runtime context metadata for context-usage; "
                    "falling back to config-based budget: %s",
                    exc,
                )
                runtime_model_info = {}

    usage = await estimate_context_usage(
        user_id=user_id,
        conversation_id=conversation_id,
        runtime_model_info=runtime_model_info,
        empty_history_is_zero=True,
        # 展示层专用：用最近一次模型调用的真实 usage 校准对话部分估算（实测低约 20%）。
        # 这是本函数**唯一**开启校准的调用点；session_status 与运行时裁剪判定保持纯估算。
        calibrate=True,
    )
    try:
        from app.services.config_service import resolve_effective_sandbox_policy

        sandbox_policy = resolve_effective_sandbox_policy(
            await ConfigService.get("sandbox_policy", "local"),
        ).strip().lower()
    except Exception as exc:
        logger.warning("读取 sandbox_policy 失败: %s", exc)
        sandbox_policy = None
    try:
        raw_auto_warm = await ConfigService.get("sandbox_auto_warm", "true")
        sandbox_auto_warm = str(raw_auto_warm).strip().lower() in ("true", "1", "yes", "on")
    except Exception as exc:
        logger.warning("读取 sandbox_auto_warm 失败: %s", exc)
        sandbox_auto_warm = True
    try:
        # 浮标要显示「空闲 Xm 自动回收」，因此必须与回收器**同源**取值：
        # 此前前端把 30 分钟写死在组件里，管理台把 sandbox_idle_time 改成 15 分钟后
        # 界面仍在说 30m（用户截图取证）。这里复用回收器唯一的解析函数。
        from app.services.ai.runtime.agentscope import workspace as sandbox_workspace

        # 该解析函数曾名 `_effective_sandbox_idle_seconds`，后提升为公共名
        # `resolve_effective_sandbox_idle_seconds`；两者指向同一实现。这里「优先公共名、
        # 回退旧名」，使得沙箱模块的这次重命名无论是否与本改动同步落地，取到的都是回收器
        # 正在用的**同一个**函数（同源不变），不会因名字未同步而静默降级。
        resolve_idle_seconds = getattr(
            sandbox_workspace, "resolve_effective_sandbox_idle_seconds", None
        ) or getattr(sandbox_workspace, "_effective_sandbox_idle_seconds")

        idle_default_seconds = (
            sandbox_workspace.K8S_WORKSPACE_IDLE_SECONDS
            if sandbox_policy == "k8s"
            else sandbox_workspace.DOCKER_WORKSPACE_IDLE_SECONDS
        )
        sandbox_idle_minutes = round(
            await resolve_idle_seconds(default_seconds=idle_default_seconds) / 60.0,
            1,
        )
    except Exception as exc:
        logger.warning("读取 sandbox_idle_time 失败: %s", exc)
        sandbox_idle_minutes = None
    return StandardResponse(
        data={
            **usage,
            "sandbox_policy": sandbox_policy,
            "sandbox_runtime_env": get_env(),
            "sandbox_auto_warm": sandbox_auto_warm,
            "sandbox_idle_minutes": sandbox_idle_minutes,
        }
    )


class ConversationFinalizeResponse(BaseModel):
    finalized: bool = Field(..., description="是否已受理并触发后台摘要写入")
    conversation_id: Optional[str] = None
    reason: Optional[str] = Field(None, description="未受理时的原因（后台执行，不回报写入结果）")


# 切会话收尾是「通知式」调用：前端一律 fire-and-forget，从不读返回值。
# 摘要合并要跑 LLM + embedding（线上实测均值 21.8s、最坏 57s）。如果在这里同步 await，
# 每次点击历史项都会占住浏览器一条同源连接几十秒；用户来回连点几次就把同源 6 条连接
# 全占满，最后一次切换的 GET /chat/history 只能排队，界面一直停在
# 「正在加载历史记录...」，直到前面的收尾请求陆续返回。摘要写入不需要调用方等待，
# 因此改为后台执行、立即答复。
_finalize_session_tasks: "set[asyncio.Task]" = set()


async def _run_finalize_session(user_id: str, conversation_id: str) -> None:
    """后台执行会话摘要收尾；异常必须自吞，不能污染已返回的响应。"""
    from app.services.ai.session_summary_service import SessionSummaryService

    try:
        await SessionSummaryService.finalize_session(user_id, conversation_id)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - 后台任务无处上报，只记录
        logger.warning(
            "[Memory] Background finalize failed user=%s conv=%s: %s",
            user_id,
            conversation_id,
            exc,
        )


@router.post(
    "/conversation/{conversation_id}/finalize",
    response_model=StandardResponse[ConversationFinalizeResponse],
    summary="结束会话并刷新记忆摘要",
    description=(
        "切换或新建会话前调用，强制合并当前会话摘要（跳过防抖）。"
        "摘要合并（含 LLM 与 embedding）在后台执行，接口立即返回，"
        "避免收尾请求长期占用浏览器同源连接、把随后的历史加载阻塞在队列里。"
    ),
)
async def finalize_conversation(
    conversation_id: str,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    user_id = _require_chat_user_id(user_info)
    cid = (conversation_id or "").strip()
    if not cid:
        return StandardResponse(
            data=ConversationFinalizeResponse(
                finalized=False,
                conversation_id=conversation_id,
                reason="missing_conversation_id",
            )
        )

    task = asyncio.create_task(_run_finalize_session(user_id, cid))
    # 必须持有强引用：asyncio 只持弱引用，任务可能在执行前被 GC 回收。
    _finalize_session_tasks.add(task)
    task.add_done_callback(_finalize_session_tasks.discard)

    return StandardResponse(
        data=ConversationFinalizeResponse(
            finalized=True,
            conversation_id=cid,
            reason=None,
        )
    )


class ContextBreakdown(BaseModel):
    """一次模型请求的上下文组成估算。"""

    system_prompt_tokens: int = Field(0, description="系统提示词估算 Token")
    tools_tokens: int = Field(0, description="工具 schema 估算 Token")
    conversation_tokens: int = Field(0, description="对话消息估算 Token")
    total_tokens: int = Field(0, description="三项合计的估算 Token")
    estimated: bool = Field(True, description="是否为平台估算值")
    source: str = Field("agentscope_count_tokens", description="Token 估算来源")


class ModelCallStatDetail(BaseModel):
    call_index: int = Field(..., description="调用序号")
    timestamp: str = Field(..., description="时间戳")
    conversation_id: str = Field(..., description="会话ID")
    agent_name: str = Field(..., description="智能体名称")
    model_name: str = Field(..., description="使用的模型名称")
    input_message_count: int = Field(..., description="输入消息轮数")
    has_tools_bound: bool = Field(..., description="是否绑定了工具")
    input_tokens: int = Field(..., description="输入 Token 数（含缓存命中的总输入)")
    output_tokens: int = Field(..., description="输出 Token 数")
    cache_input_tokens: int = Field(..., description="缓存命中输入 Token")
    uncached_input_tokens: Optional[int] = Field(
        None,
        description="未缓存输入 Token（= input_tokens - cache_input_tokens；无缓存记录时为 None）",
    )
    total_tokens: int = Field(..., description="总 Token")
    has_tool_calls: bool = Field(..., description="是否触发了工具调用")
    tool_names: List[str] = Field(..., description="调用的工具名称列表")
    elapsed_ms: float = Field(..., description="调用耗时(ms)")
    trace_id: Optional[str] = Field(None, description="本次运行的 Trace ID")
    subagent: Optional[Dict[str, Any]] = Field(
        None,
        description="委派子代理标记（含 agent_name / run_id / child_trace_id）；空表示主代理调用",
    )
    child_session_id: Optional[str] = Field(None, description="子代理运行所在的临时会话 ID")
    parent_trace_id: Optional[str] = Field(None, description="子代理调用归属的父 Trace ID")
    response_text: Optional[str] = Field("", description="模型输出文本")
    reasoning_content: Optional[str] = Field("", description="模型深度思考内容")
    tool_calls: Optional[List[Dict[str, Any]]] = Field(default_factory=list, description="工具调用详情")
    context_size: Optional[int] = Field(None, description="模型物理上下文窗口大小(Token)")
    context_budget: Optional[int] = Field(None, description="平台侧上下文 Token 预算上限(agent_context_max_tokens，实际截断水位线)")
    physical_window: Optional[int] = Field(None, description="最终模型物理上下文窗口大小(Token)")
    history_budget: Optional[int] = Field(None, description="历史消息可用 Token 预算")
    completion_reserve_tokens: Optional[int] = Field(None, description="单次输出预留 Token 上限")
    request_input_budget: Optional[int] = Field(None, description="扣除输出后的单次请求输入预算")
    prompt_overhead_reservation_tokens: Optional[int] = Field(None, description="系统提示和工具开销预留 Token")
    effective_completion_limit: Optional[int] = Field(None, description="边界请求实际采用的输出上限")
    overhead_reservation_tokens: Optional[int] = Field(None, description="历史之外的总预留 Token")
    message_roles: Optional[Dict[str, int]] = Field(default_factory=dict, description="各角色消息条数统计")
    contains_compaction: bool = Field(False, description="是否包含早前对话的裁剪摘录")
    prompt_layout_mode: Optional[str] = Field(None, description="提示词布局模式 (enabled/observe；历史 legacy 兼容按 enabled 处理)")
    usage_source: Optional[str] = Field(None, description="Token 用量来源")
    context_breakdown: Optional[ContextBreakdown] = Field(
        None,
        description="系统提示词、工具 schema 和对话消息的 Token 组成估算",
    )


class ModelCallStatsResponse(BaseModel):
    stats: List[ModelCallStatDetail] = Field(..., description="大模型调用指标列表")


class ContextCompactionRecord(BaseModel):
    event_id: str
    conversation_id: str
    event_type: str
    source: str
    stage: str
    occurred_at: str
    title: str = "上下文已压缩"
    status: str = "success"
    preview: str = ""
    trace_id: Optional[str] = None
    agent_name: Optional[str] = None
    model_name: Optional[str] = None
    dropped: Optional[int] = None
    kept: Optional[int] = None
    origin: Optional[str] = None
    token_used: Optional[int] = None
    token_budget: Optional[int] = None
    history_budget: Optional[int] = None
    physical_window: Optional[int] = None
    completion_reserve_tokens: Optional[int] = None
    request_input_budget: Optional[int] = None
    overhead_reservation_tokens: Optional[int] = None
    prompt_overhead_reservation_tokens: Optional[int] = None
    summary_chars: Optional[int] = None
    saved_tokens: Optional[int] = None
    saved_percent: Optional[float] = None


class ContextCompactionsResponse(BaseModel):
    records: List[ContextCompactionRecord] = Field(default_factory=list)
    count: int = 0
    retention_seconds: int = context_compaction_log_service.TTL_SECONDS


class ManualContextCompactionRequest(BaseModel):
    retain_ratio: float = Field(0.5, description="保留最近历史比例，仅支持 0.25、0.5、0.75")
    mode: Literal["fast", "smart"] = Field("fast", description="快速压缩或调用模型进行智能摘要")


@router.get(
    "/conversation/{conversation_id}/context_compactions",
    response_model=StandardResponse[ContextCompactionsResponse],
    summary="获取会话上下文压缩时间线",
    description="读取当前用户当前会话最近七天的上下文压缩结构化记录。",
)
async def get_context_compactions(
    conversation_id: str,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    raw_user_id = _require_chat_user_id(user_info)

    raw_records = await context_compaction_log_service.list_records(
        raw_user_id, conversation_id
    )
    records: List[ContextCompactionRecord] = []
    for raw_record in raw_records:
        try:
            records.append(ContextCompactionRecord.model_validate(raw_record))
        except Exception:
            logger.warning(
                "Skip invalid context compaction API record conversation=%s",
                conversation_id,
            )

    return StandardResponse(
        data=ContextCompactionsResponse(
            records=records,
            count=len(records),
        )
    )


async def _resolve_conversation_owner_user_id(
    db: AsyncSession, conversation_id: str
) -> Optional[str]:
    """审计视图：从历史行解析某个会话的归属用户 ID。

    压缩时间线按「用户 + 会话」存储，管理员查看他人会话时必须先定位归属人，
    否则读到的是管理员自己名下的空记录（该能力过去一直缺失，审计页的压缩页签
    在看他人会话时是空的）。
    """
    from app.models.audit import AgentExecutionHistory
    from sqlalchemy import select

    normalized = str(conversation_id or "").strip()
    if not normalized:
        return None
    result = await db.execute(
        select(AgentExecutionHistory.user_id)
        .where(
            AgentExecutionHistory.conversation_id == normalized,
            AgentExecutionHistory.user_id.is_not(None),
        )
        .order_by(AgentExecutionHistory.created_at.desc())
        .limit(1)
    )
    owner = result.scalar_one_or_none()
    return str(owner) if owner else None


@router.get(
    "/admin/conversation/{conversation_id}/context_compactions",
    response_model=StandardResponse[ContextCompactionsResponse],
    summary="[审计] 获取任意用户会话的上下文压缩时间线",
    description=(
        "聊天日志审计页专用：admin 可按会话归属人读取他人会话的上下文压缩记录。"
        "非 admin 一律 403。聊天界面（EmbedChat）不会调用此端点。"
    ),
    dependencies=[Depends(require_admin)],
)
async def get_admin_context_compactions(
    conversation_id: str,
    db: AsyncSession = Depends(get_db_session),
):
    """聊天日志审计：按会话归属人读取压缩时间线（require_admin 门控）。"""
    owner_user_id = await _resolve_conversation_owner_user_id(db, conversation_id)
    raw_records = (
        await context_compaction_log_service.list_records(owner_user_id, conversation_id)
        if owner_user_id
        else []
    )
    records: List[ContextCompactionRecord] = []
    for raw_record in raw_records:
        try:
            records.append(ContextCompactionRecord.model_validate(raw_record))
        except Exception:
            logger.warning(
                "Skip invalid context compaction API record conversation=%s",
                conversation_id,
            )

    return StandardResponse(
        data=ContextCompactionsResponse(
            records=records,
            count=len(records),
        )
    )


@router.post(
    "/conversation/{conversation_id}/context_compactions/manual",
    response_model=StandardResponse[Dict[str, Any]],
    summary="手动压缩会话上下文",
    description="由当前用户手动触发一次上下文压缩；保留原始历史，仅更新可供后续请求使用的摘要。",
)
async def manual_context_compaction(
    conversation_id: str,
    request: ManualContextCompactionRequest = ManualContextCompactionRequest(),
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    user_id = _require_chat_user_id(user_info)
    try:
        result = await agent_service.manual_compact_conversation(
            user_id, conversation_id, retain_ratio=request.retain_ratio, mode=request.mode
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return StandardResponse(data=result)


@router.get("/conversation/{conversation_id}/model_calls",
    response_model=StandardResponse[ModelCallStatsResponse],
    summary="获取会话的大模型调用明细",
    description="从服务端的 Redis 列表中获取当前会话的大模型调用指标，支持通过 trace_id 过滤。"
)
async def get_conversation_model_calls(
    conversation_id: str,
    trace_id: Optional[str] = None,
    user_info: Dict[str, Any] = Depends(require_api_key)
):
    uid = _require_chat_user_id(user_info)

    from app.services.ai.runtime.agentscope.middleware import STATS_KEY_SUFFIX
    from app.services.ai.memory_service import memory_service
    from app.core.redis import get_redis

    key = f"{memory_service.KEY_PREFIX}:{uid}:{conversation_id}:{STATS_KEY_SUFFIX}"
    redis = await get_redis()
    if not redis:
        return StandardResponse(data=ModelCallStatsResponse(stats=[]))

    raw_data = await redis.lrange(key, 0, -1)
    stats = []
    for item in raw_data:
        try:
            if isinstance(item, bytes):
                item = item.decode("utf-8")
            record = json.loads(item)
            if trace_id and record.get("trace_id") != trace_id:
                continue
            stats.append(record)
        except Exception:
            continue

    return StandardResponse(data=ModelCallStatsResponse(stats=stats))


async def _enforce_chat_model_whitelist(
    *,
    db: AsyncSession,
    user_info: Dict[str, Any],
    chat_user_id: Any,
    effective_execution_options: Dict[str, Any],
    agent_id: Optional[str],
    version_id: Optional[str],
) -> None:
    """聊天模型白名单：只拦客户端显式注入的模型覆盖，未配置（None）= 不限制。

    智能体版本指定的模型天然豁免——用户「选回默认模型」必须始终合法；
    全局执行选项配置与系统默认模型不经过这里，白名单不影响它们。
    """
    override_model = str(effective_execution_options.get("model") or "").strip()
    if not override_model or str(user_info.get("role") or "") == "admin":
        return

    allowed_model_ids = await PermissionService(db).get_chat_allowed_model_ids(chat_user_id)
    if allowed_model_ids is None:
        return

    agent_default_model = await AgentManagerService.published_agent_model_name(
        db, agent_id, version_id, user=user_info
    )
    if agent_default_model:
        allowed_model_ids = allowed_model_ids | {agent_default_model}

    if override_model not in allowed_model_ids:
        logger.warning(
            "chat model override rejected: user=%s model=%s agent=%s",
            chat_user_id, override_model, agent_id,
        )
        raise HTTPException(
            status_code=403,
            detail="该模型不在你的可用范围内，请联系管理员调整",
        )


@router.post("/completions",
    response_model=StandardResponse[ChatCompletionResponse],
    summary="发送对话请求",
    description="统一的对话接口，支持流式 (SSE) 和非流式响应。流式响应直接返回 `text/event-stream`，非流式返回标准 JSONWrapper。",
    responses={
        200: {"description": "成功响应 (非流式)"},
        400: {"description": "参数错误"},
        500: {"description": "内部错误"}
    }
)
async def create_chat_completion(
    completion_request: ChatCompletionRequest,
    request: Request,
    user_info: Dict[str, Any] = Depends(require_api_key),
    # scope="function"：db 只在前置校验（归属、模型白名单、资源快照）里用，随后
    # 返回 StreamingResponse。默认 scope 会让 session 活到整条 SSE 结束（producer
    # 硬超时默认 600s、可配到 3600s），把连接和事务一直占着；function scope 让它在
    # 流开始前归还，事务立刻结束、读过的表上的共享 MDL 随之释放。
    db: AsyncSession = Depends(get_db_session, scope="function")
):
    """
    Unified Chat Completion endpoint (V1).
    Supports both standard JSON response and SSE Streaming.
    """
    chat_user_id = _require_chat_user_id(user_info)

    # 频率上限：completions 是「每发一条消息一次」的入口，也是唯一会触发模型调用的
    # 用户面接口。120 次/分钟对人工对话是极宽松的阈值，但足以挡住脚本刷额度。
    # Redis 不可用时 hit_rate_limit 自身 fail-open，不会把正常对话打挂。
    if await hit_rate_limit(f"chat:completions:{chat_user_id}", CHAT_COMPLETION_RATE_LIMIT_PER_MINUTE):
        raise HTTPException(status_code=429, detail="对话请求过于频繁，请稍后再试")

    # 归属守卫：拒绝把提问写进他人的会话。会话 ID 由客户端传入且换用户后可能残留，
    # 不挡住就会出现「新用户把自己的轮次写进别人会话」的越界写入。
    if completion_request.conversation_id and await _conversation_blocked_for_user(
        db, chat_user_id, completion_request.conversation_id
    ):
        raise HTTPException(status_code=403, detail="该会话不属于当前用户")

    # Initialize Request Execution Options
    effective_execution_options = dict(completion_request.execution_options or {})
    # 资源范围只能由服务端会话快照决定，禁止客户端通过 execution_options 注入范围。
    effective_execution_options.pop("resource_scope", None)
    # 模型白名单：只约束客户端显式注入的模型覆盖（智能体默认模型豁免）。
    await _enforce_chat_model_whitelist(
        db=db,
        user_info=user_info,
        chat_user_id=chat_user_id,
        effective_execution_options=effective_execution_options,
        agent_id=completion_request.agent_id,
        version_id=completion_request.version_id,
    )
    if "injected_context" in effective_execution_options:
        effective_execution_options["injected_context"] = sanitize_injected_context(
            effective_execution_options["injected_context"]
        )
    if completion_request.grounding_action:
        effective_execution_options["grounding_action"] = dict(
            completion_request.grounding_action
        )
    # 无人值守来源（定时 / 订阅任务）必须在 execution_options 里留一个标记：
    # 工具层只拿得到 execution_options，拿不到 user_info，否则 ask_user_question
    # 会在没有在线用户的链路里弹出一张永远没人回答的卡。
    from app.services.ai.tool_nudge_policy import unattended_delivery_marker

    if unattended_delivery_marker(user_info):
        effective_execution_options["unattended"] = True
    if effective_execution_options:
        set_execution_options_context(effective_execution_options)
    else:
        set_execution_options_context({}) # Clear/Default

    validate_chat_completion_messages(
        completion_request.messages,
        completion_request.conversation_id,
    )

    # 会话资源范围以服务端 Redis 为准，客户端只用于立即刷新 UI，不能伪造范围。
    conversation_scope = {
        "project_name": "",
        "datasets": [],
        "knowledge_bases": [],
        "skills": [],
        "mcp_tools": [],
    }
    if completion_request.conversation_id:
        conversation_scope = await ConversationResourceService.get(
            chat_user_id,
            completion_request.conversation_id,
        )
    if any(
        conversation_scope.get(key)
        for key in ("datasets", "knowledge_bases", "skills", "mcp_tools")
    ):
        effective_execution_options["resource_scope"] = conversation_scope
    scoped_kb_ids = [str(item.get("id")) for item in conversation_scope.get("knowledge_bases", []) if item.get("id")]
    effective_knowledge_dataset_ids = scoped_kb_ids or completion_request.knowledge_dataset_ids
    from app.services.ai.metadata_dataset_scope import (
        merge_request_metadata_dataset_ids,
        resolve_effective_metadata_dataset_ids,
    )

    history = [msg.model_dump() for msg in completion_request.messages]
    # 团队空间附件鉴权依赖 `user_info["fs_acl"]`：必须在附件路径清洗之前水合快照，
    # 否则合法团队文件附件会在入口侧被误杀；异常时降级不阻断对话。
    try:
        from app.services.fs_share_access import hydrate_acl_snapshot

        await hydrate_acl_snapshot(db, user_info)
    except Exception as acl_err:
        logger.warning("[Attachments] 团队空间 ACL 快照水合失败（已降级继续）: %s", acl_err)

    # Review C8 入口侧：`files[].url` 由客户端自报，`type=local_file` 不代表任何授权。
    # 摘掉指向非当前用户可读资源的条目，避免非法绝对路径进入提示词与落库。
    try:
        from app.services.ai.attachment_guard import sanitize_attachment_paths

        sanitize_attachment_paths(history, user_info, source="chat_completions")
    except Exception as attachment_err:
        logger.warning("[Attachments] 附件路径清洗失败（已跳过）: %s", attachment_err)


    session_dataset_ids = [
        str(item.get("id"))
        for item in conversation_scope.get("datasets", []) or []
        if item.get("id")
    ]
    request_metadata_dataset_ids = merge_request_metadata_dataset_ids(
        request_ids=completion_request.metadata_dataset_ids,
        messages=history,
    )
    effective_metadata_dataset_ids = resolve_effective_metadata_dataset_ids(
        request_ids=request_metadata_dataset_ids,
        session_ids=session_dataset_ids,
    )
    effective_execution_options["metadata_dataset_scope"] = {
        "source": "turn" if request_metadata_dataset_ids else ("session" if session_dataset_ids else "user"),
        "request_ids": list(request_metadata_dataset_ids or []),
        "session": list(conversation_scope.get("datasets", []) or []),
    }
    
    # --- Orchestration / Routing Logic ---
    # DEPRECATED here: Moved to AgentService/ContextManager for better trace and CoT logging.
    # We now let agent_service handle the routing if agent_id is missing.
    
    # Extract API Key for Context Propagation (Tool Authorization)
    api_key_str = request.headers.get("X-API-Key")
    if not api_key_str:
        auth = request.headers.get("Authorization")
        if auth:
            if auth.startswith("Bearer "):
                api_key_str = auth.split(" ")[1]
            else:
                api_key_str = auth

    request_claim = None
    if completion_request.client_request_id and completion_request.conversation_id:
        from app.services.ai.runtime.chat_request_idempotency import chat_request_idempotency

        request_claim = await chat_request_idempotency.claim(
            user_id=chat_user_id,
            conversation_id=completion_request.conversation_id,
            client_request_id=completion_request.client_request_id,
        )
        if request_claim is not None and not request_claim.acquired:
            if completion_request.stream:
                return _duplicate_chat_request_response(request_claim)
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "duplicate_chat_request",
                    "status": request_claim.status,
                    "trace_id": request_claim.trace_id,
                    "message": "相同发送请求已提交，请勿重复操作。",
                },
            )

    authorized_resource_scope: Dict[str, Any] = {"status": "unavailable"}
    accessible_resource_snapshot = None
    try:
        from app.services.ai.accessible_resource_catalog import fetch_accessible_resource_snapshot

        raw_numeric_user_id = user_info.get("user_id") or user_info.get("id")
        numeric_user_id = int(raw_numeric_user_id) if raw_numeric_user_id is not None else None
        accessible_resource_snapshot = await fetch_accessible_resource_snapshot(
            db,
            user_id=numeric_user_id,
            user_name=user_info.get("user_name") or user_info.get("username"),
            is_admin=user_info.get("role") == "admin",
        )
        authorized_resource_scope = accessible_resource_snapshot.counts
    except Exception as exc:  # 目录统计只用于可观测性，不能阻断聊天请求
        logger.warning("Failed to load authorized resource counts for trace: %s", exc)

    agent_max_toolcall_timeout_seconds = await load_agent_max_toolcall_timeout()
    request_observability = {
        "authenticated": True,
        "parameters_validated": True,
        "resource_snapshot": accessible_resource_snapshot,
        "idempotency_status": (
            "已通过"
            if request_claim is not None
            else "未启用（无客户端请求 ID 或未绑定会话）"
        ),
        "resource_scope": {
            key: len(conversation_scope.get(key, []) or [])
            for key in ("datasets", "knowledge_bases", "skills", "mcp_tools")
        },
        "turn_resource_scope": {
            "datasets": len({
                str(item).strip()
                for item in (effective_metadata_dataset_ids or [])
                if str(item).strip()
            }),
            "knowledge_bases": len({
                str(item).strip()
                for item in (effective_knowledge_dataset_ids or [])
                if str(item).strip()
            }),
        },
        "authorized_resource_scope": authorized_resource_scope,
        "agent_max_toolcall_timeout": int(agent_max_toolcall_timeout_seconds),
    }

    # Convert Pydantic models to dicts for the service
    quick_context = (
        completion_request.quick_context.model_dump(exclude_none=True)
        if completion_request.quick_context
        else None
    )
    if completion_request.stream:
        lane_user_id = chat_user_id
        conversation_id = completion_request.conversation_id
        claim_trace_id: Optional[str] = None
        claim_status = "completed"

        def _resolve_lane_token() -> Optional[str]:
            """本轮会话 lane 锁的令牌，用作 compare-and-delete 的期望值。

            优先取 run_handle 上记录的真实令牌（agent_service 在 hold 成功后写入），
            取不到时退回本轮已观察到的顶层 trace_id（即 acquire 时 `token = trace_id`）。
            两者都拿不到就返回 None——那意味着只能退回无条件强删，属于兜底而非正常路径。
            """
            from app.services.ai.runtime.conversation_run_registry import (
                conversation_run_registry,
            )

            handle = conversation_run_registry.get(lane_user_id, conversation_id)
            token = getattr(handle, "lane_token", None) if handle is not None else None
            if token:
                return str(token)
            return str(claim_trace_id) if claim_trace_id else None

        async def _release_locks_on_client_abort(lane_token: Optional[str] = None) -> None:
            from app.services.ai.runtime.conversation_run_cancel import release_conversation_run_locks

            await release_conversation_run_locks(
                user_id=lane_user_id,
                conversation_id=conversation_id,
                trace_id=lane_token if lane_token is not None else _resolve_lane_token(),
            )

        client_disconnected_event = asyncio.Event()
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

        # ---- 流式事件日志（断线恢复期增量拉取）----
        # 高频增量不逐条落 Redis：按时间窗口/长度阈值合并后再写，避免 token 级
        # 事件把 Redis 压垮；其余事件立即写入。写入独立于 client_disconnected_event，
        # 否则客户端断开后就没有日志可供切回时拉取。
        STREAM_JOURNAL_COALESCED_TYPES = {
            "answer",
            "answer_delta",
            "reasoning_content",
            "thinking",
            "process_narration",
            "process_narration_commit",
            "process_narration_promote",
        }
        # 合并窗口：同一窗口内的高频增量合并成一条事件。1000ms 让「TTL 1800s 内的
        # 事件条数」落在容量预算内（此前 300ms 时理论上限约 6000 条，会先被 LTRIM
        # 截断）；正文恢复时的更新粒度由毫秒级变为每秒一次，体感差异可忽略。
        STREAM_JOURNAL_COALESCE_INTERVAL_SECONDS = 1.0
        STREAM_JOURNAL_COALESCE_MAX_CHARS = 2000
        stream_journal_pending: list[dict[str, Any]] = []
        stream_journal_chars = 0
        stream_journal_last_flush = time.monotonic()

        async def _flush_stream_journal(*, force: bool = False) -> None:
            nonlocal stream_journal_chars, stream_journal_last_flush
            if not stream_journal_pending:
                return
            now = time.monotonic()
            if (
                not force
                and now - stream_journal_last_flush < STREAM_JOURNAL_COALESCE_INTERVAL_SECONDS
                and stream_journal_chars < STREAM_JOURNAL_COALESCE_MAX_CHARS
            ):
                return
            batch = list(stream_journal_pending)
            stream_journal_pending.clear()
            stream_journal_chars = 0
            stream_journal_last_flush = now
            from app.services.ai.runtime.conversation_stream_journal import (
                conversation_stream_journal,
            )

            # 这里的 lane_user_id 就是 create_chat_completion 开头解析出的稳定用户 ID
            # （lane_user_id = chat_user_id = _require_chat_user_id(user_info)），
            # 与 journal 的 require_user_id 口径一致，避免匿名身份被 fail-closed 丢日志。
            await conversation_stream_journal.append(lane_user_id, conversation_id, batch)

        async def _record_stream_event(chunk: Any) -> None:
            nonlocal stream_journal_chars
            if not isinstance(chunk, dict):
                return
            event_type = str(chunk.get("type") or "")
            from app.services.ai.runtime.conversation_stream_journal import (
                TRANSIENT_EVENT_TYPES,
            )

            if event_type in TRANSIENT_EVENT_TYPES:
                # 瞬态帧（工具进度）不落日志；这里必须直接返回，否则每条进度都会
                # 强制 flush 一次正文合并窗口，把事件日志写得又碎又慢。
                return
            from app.services.ai.runtime.conversation_stream_journal import (
                is_thinking_heartbeat,
            )

            if is_thinking_heartbeat(chunk):
                # 每个思考增量都会额外先发一条 thinking/continuing 心跳：纯心跳，
                # 重放没有信息量。不挡掉，1500 token 的深度思考就占掉 1500 条日志
                # 配额，把工具事件与正文挤出 8000 条上限。
                return
            if event_type in STREAM_JOURNAL_COALESCED_TYPES:
                stream_journal_pending.append(chunk)
                stream_journal_chars += len(str(chunk.get("content") or ""))
                await _flush_stream_journal()
                return
            await _flush_stream_journal(force=True)
            from app.services.ai.runtime.conversation_stream_journal import (
                conversation_stream_journal,
            )

            await conversation_stream_journal.append(lane_user_id, conversation_id, [chunk])

        lane_acquired = False

        async def _clear_stream_journal_on_lane() -> None:
            nonlocal lane_acquired
            if lane_acquired:
                return
            # 必须在拿到会话运行锁之后才能清理事件日志：若当前尚有上一轮任务持锁运行，
            # 排队中的新请求提前 clear 会把在途任务的过程日志与序号全部抹掉。
            from app.services.ai.runtime.conversation_stream_journal import (
                conversation_stream_journal,
            )

            await conversation_stream_journal.clear(lane_user_id, conversation_id)
            lane_acquired = True

        request_observability["_on_lane_acquired"] = _clear_stream_journal_on_lane

        async def _producer_task() -> None:
            nonlocal claim_trace_id, claim_status, request_claim
            terminal_enqueued = False
            try:
                async for chunk in agent_service.chat_completion_stream(
                    history,
                    agent_id=completion_request.agent_id,
                    version_id=completion_request.version_id,
                    conversation_id=completion_request.conversation_id,
                    user_info=user_info,
                    api_key=api_key_str,
                    enable_multi_agent=completion_request.enable_multi_agent,
                    execution_options=effective_execution_options,
                    permission_options=completion_request.permission_options,
                    knowledge_dataset_ids=effective_knowledge_dataset_ids,
                    metadata_dataset_ids=effective_metadata_dataset_ids,
                    reusable_result_id=completion_request.reusable_result_id,
                    quick_context=quick_context,
                    request_observability=request_observability,
                ):
                    if isinstance(chunk, dict):
                        if chunk.get("trace_id"):
                            new_trace_id = str(chunk["trace_id"])
                            if new_trace_id != claim_trace_id:
                                claim_trace_id = new_trace_id
                                if request_claim is not None:
                                    from app.services.ai.runtime.chat_request_idempotency import (
                                        chat_request_idempotency,
                                    )

                                    request_claim = await chat_request_idempotency.update_trace_id(
                                        request_claim, claim_trace_id
                                    )
                        # 只有**轮次级**终态才把 request claim 标成 failed。
                        #
                        # 工具失败会以 {"type": "log", "status": "error"} 混在同一条
                        # 流里（见 event_stream 里「工具日志失败不应中断循环」的说明），
                        # 按 status 一刀切会把「工具失败后模型照样答完」的这一轮记成
                        # 失败：幂等重放时直接回放上一轮的 failed，用户重发也拿不到答案。
                        chunk_type = str(chunk.get("type") or "")
                        chunk_status = str(chunk.get("status") or "")
                        if chunk_type == "error" or (
                            chunk_type == "run_status" and chunk_status == "error"
                        ):
                            claim_status = "failed"
                    # 清理只由 `_on_lane_acquired`（真正拿到会话锁之后）驱动，这里**不能**有兜底：
                    # 会话忙 / 配额超限的早退路径从未持有过锁，它们随后发出的 error 帧一旦触发
                    # clear，就会把仍持锁在跑那一轮的 journal 与序号计数一起抹掉，前端续显直接断。
                    # 事件日志独立于连接状态：客户端断开后 producer 仍继续跑，
                    # 这些事件是切回页面时"继续实时显示"的唯一来源；未拿锁期间不污染上一轮日志。
                    if lane_acquired:
                        await _record_stream_event(chunk)
                    if not client_disconnected_event.is_set():
                        await queue.put(("chunk", chunk))
                if not terminal_enqueued and not client_disconnected_event.is_set():
                    await queue.put(("done", None))
                await _flush_stream_journal(force=True)
                if request_claim is not None:
                    from app.services.ai.runtime.chat_request_idempotency import chat_request_idempotency

                    await chat_request_idempotency.finish(
                        request_claim,
                        status=claim_status,
                        trace_id=claim_trace_id,
                    )
            except asyncio.CancelledError:
                if request_claim is not None:
                    from app.services.ai.runtime.chat_request_idempotency import chat_request_idempotency

                    await chat_request_idempotency.finish(
                        request_claim,
                        status="failed",
                        trace_id=claim_trace_id,
                    )
                from app.core.cancellation import spawn_detached

                # 令牌必须在**取消的当下**取：等 detached 协程真正跑起来时，
                # run_handle 可能已经 unregister，届时就只剩盲删这条路了。
                lane_token = _resolve_lane_token()
                spawn_detached(
                    _release_locks_on_client_abort(lane_token),
                    name=f"release-locks-producer-{conversation_id or 'unknown'}",
                )
                raise
            except Exception as exc:
                logger.error(
                    "[ChatAPI] Background producer task encountered error: %s",
                    exc,
                    exc_info=True,
                )
                if request_claim is not None:
                    from app.services.ai.runtime.chat_request_idempotency import chat_request_idempotency

                    await chat_request_idempotency.finish(
                        request_claim,
                        status="failed",
                        trace_id=claim_trace_id,
                    )
                if not client_disconnected_event.is_set():
                    await queue.put(("error", exc))

        producer_task = asyncio.create_task(
            _producer_task(),
            name=f"chat-producer-{conversation_id or 'unknown'}",
        )

        # ---- producer 硬超时看门狗（A3）----
        # 正常情况下：客户端读完 [DONE] 或中途断开后，producer 仍会在后台把
        # FinalizeStep 的落库/摘要/审计跑完，随后随 `track_conversation_run` /
        # `conversation_run_lane.hold` 退出自然释放会话锁；此时看门狗跟随
        # producer 提前结束，不会残留。
        # 最坏情况：FinalizeStep 因 Redis/DB 挂起等因素无限卡住，producer 变成
        # 无人回收的游离任务，同时一直占用会话 lane 锁，导致该会话后续所有消息
        # 都“会话忙”。看门狗在硬超时后 cancel producer（其 CancelledError 分支
        # 会释放锁），并兜底再强释放一次锁，保证会话尽快可复用。
        async def _producer_watchdog(
            hard_timeout: float, lock_grace_seconds: float = 5.0
        ) -> None:
            try:
                await asyncio.wait_for(
                    asyncio.shield(producer_task), timeout=hard_timeout
                )
            except asyncio.TimeoutError:
                logger.error(
                    "[ChatAPI] producer hard timeout %.0fs conversation=%s; "
                    "force-cancelling producer and releasing session locks.",
                    hard_timeout,
                    conversation_id,
                )
                if not producer_task.done():
                    producer_task.cancel()
                # 先把终态错误帧放进队列：producer 若卡在不可取消的 await 上，
                # SSE 会一直 keepalive，前端永远等不到终态。
                await _emit_producer_watchdog_timeout_frame(
                    queue,
                    hard_timeout=hard_timeout,
                    conversation_id=conversation_id,
                )
                # 留一点宽限，让 producer 的 CancelledError 分支自己完成自然锁释放；
                # 无论结果如何，下方都会再幂等强释放一次兜底。
                try:
                    await asyncio.wait_for(
                        asyncio.shield(producer_task), timeout=lock_grace_seconds
                    )
                except (asyncio.TimeoutError, asyncio.CancelledError):
                    pass
                try:
                    await _release_locks_on_client_abort()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning(
                        "[ChatAPI] watchdog failed to release locks conversation=%s: %s",
                        conversation_id,
                        exc,
                    )
            except asyncio.CancelledError:
                # 看门狗自身被取消（如进程关闭）：尽量同步收尾 producer，避免锁残留。
                if not producer_task.done():
                    producer_task.cancel()
                raise

        # 取值语义（0 = 关闭、60-3600 范围校验、与工具超时的维度差异）统一收在
        # producer_watchdog 模块，这里只调用，避免默认值出现第二份。
        _producer_hard_timeout_seconds = await load_producer_hard_timeout()
        if _producer_hard_timeout_seconds > 0:
            # 看门狗随 producer 结束而结束：`wait_for` 会在 producer 完成后提前返回，
            # 不会为了等满整个 hard_timeout 而残留。
            # 必须持引用：否则事件循环只保留弱引用，极端情况下看门狗被 GC 后，
            # 整轮唯一的 600s 兜底消失，只剩会话锁 TTL 自然过期。
            watchdog_task = asyncio.create_task(
                _producer_watchdog(_producer_hard_timeout_seconds),
                name=f"chat-producer-watchdog-{conversation_id or 'unknown'}",
            )
            _BACKGROUND_TASKS.add(watchdog_task)
            watchdog_task.add_done_callback(_BACKGROUND_TASKS.discard)

        async def sse_generator() -> AsyncGenerator[str, None]:
            client_disconnected = False
            last_keepalive = 0.0
            try:
                run_config_payload = json.dumps(
                    {
                        "type": "run_config",
                        "agent_max_toolcall_timeout": int(agent_max_toolcall_timeout_seconds),
                    },
                    ensure_ascii=False,
                )
                yield f"data: {run_config_payload}\n\n"
                while True:
                    if not client_disconnected and await request.is_disconnected():
                        client_disconnected = True
                        client_disconnected_event.set()
                        logger.info(
                            "[ChatAPI] Client disconnected (mobile background or connection dropped) "
                            "for conversation=%s; background producer continues persistence.",
                            conversation_id,
                        )
                        break

                    try:
                        tag, payload = await asyncio.wait_for(queue.get(), timeout=0.25)
                    except asyncio.TimeoutError:
                        if producer_task.done() and queue.empty():
                            break
                        # 长时间静默（纯推理/工具执行、无事件输出）时周期性下发 keepalive
                        # 数据帧：既能防止代理/中间层超时断流，也能让前端读循环 resetStallTimer，
                        # 避免在真实 2s 静默窗口内误弹“AI 还在思考”Stall 提示。
                        now = time.monotonic()
                        if now - last_keepalive >= 1.0:
                            yield "data: {\"type\":\"keepalive\"}\n\n"
                            last_keepalive = now
                        continue

                    if tag == "chunk":
                        yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                    elif tag == "done":
                        yield "data: [DONE]\n\n"
                        break
                    elif tag == "error":
                        # producer 异常路径：必须向客户端发出 error 帧并补 [DONE]，
                        # 否则连接被静默关闭，前端 isChatStreamDone 永不置真、用户只看到"回答中断"
                        # 却没有任何错误原因。error 帧 shape 与链路内错误帧保持一致（type=error, content）。
                        try:
                            err_text = sanitize_error_text(payload) if payload is not None else "未知错误"
                        except Exception:  # 兜底：即便序列化失败也绝不静默关闭
                            err_text = "服务处理出错，请稍后重试"
                        yield (
                            "data: "
                            + json.dumps(
                                {"type": "error", "content": err_text},
                                ensure_ascii=False,
                            )
                            + "\n\n"
                        )
                        yield "data: [DONE]\n\n"
                        break
            except asyncio.CancelledError:
                client_disconnected_event.set()
                logger.info(
                    "[ChatAPI] SSE streaming cancelled by client for conversation=%s; "
                    "background producer task continues to finish message persistence.",
                    conversation_id,
                )
            finally:
                client_disconnected_event.set()
                # 客户端断开连接时，保持 producer_task 在后台独立运行完成消息落库
                pass

        return StreamingResponse(
            sse_generator(),
            media_type="text/event-stream",
            headers=SSE_RESPONSE_HEADERS,
        )
    else:
        # Standard non-streaming response
        # Extract API Key for Context Propagation (Tool Authorization)
        api_key_str = request.headers.get("X-API-Key")
        if not api_key_str:
            auth = request.headers.get("Authorization")
            if auth:
                if auth.startswith("Bearer "):
                    api_key_str = auth.split(" ")[1]
                else:
                    api_key_str = auth

        try:
            result = await agent_service.chat_completion(
                history,
                agent_id=completion_request.agent_id,
                version_id=completion_request.version_id,
                conversation_id=completion_request.conversation_id,
                user_info=user_info,
                api_key=api_key_str,
                enable_multi_agent=completion_request.enable_multi_agent,
                execution_options=effective_execution_options,
                permission_options=completion_request.permission_options,
                knowledge_dataset_ids=effective_knowledge_dataset_ids,
                metadata_dataset_ids=effective_metadata_dataset_ids,
                reusable_result_id=completion_request.reusable_result_id,
                quick_context=quick_context,
                request_observability=request_observability,
            )
        except Exception:
            if request_claim is not None:
                from app.services.ai.runtime.chat_request_idempotency import chat_request_idempotency

                await chat_request_idempotency.finish(request_claim, status="failed")
            raise
        if request_claim is not None:
            from app.services.ai.runtime.chat_request_idempotency import chat_request_idempotency

            trace_id = result.get("trace_id") if isinstance(result, dict) else None
            await chat_request_idempotency.finish(
                request_claim,
                status="completed",
                trace_id=trace_id,
            )
        return StandardResponse(data=result)


_RESUME_JOURNAL_COALESCED_TYPES = {
    "answer",
    "answer_delta",
    "reasoning_content",
    "thinking",
    "process_narration",
    "process_narration_commit",
    "process_narration_promote",
}


async def _emit_producer_watchdog_timeout_frame(
    queue: "asyncio.Queue[tuple[str, Any]]",
    *,
    hard_timeout: float,
    conversation_id: str | None,
    label: str = "chat",
) -> None:
    """看门狗强杀时补一条终态错误帧。

    没有它，producer 卡在不可取消的 await 上时 SSE 只会一直下发 keepalive：
    前端既收不到 ``done`` 也收不到 ``error``，工具卡永远停在「仍在处理中」，
    用户只能刷新页面或等 run-status 慢慢收敛。放进队列后 SSE 会按既有协议
    发 ``{"type":"error"}`` + ``[DONE]``，前端据错误帧把挂起行按失败落定。
    """
    message = (
        f"本轮处理超过 {hard_timeout:g} 秒，已被平台强制终止并释放会话锁。"
        "若仍在等待结果，请稍后重新发送。"
    )
    try:
        queue.put_nowait(("error", RuntimeError(message)))
    except asyncio.QueueFull:  # 无界队列不会触发，防御被替换成有界队列
        logger.warning(
            "[ChatAPI] %s watchdog could not enqueue timeout frame conversation=%s",
            label,
            conversation_id,
        )


async def _build_resume_background_sse_response(
    *,
    request: Request,
    pending_request_id: str,
    user_info: Dict[str, Any],
    stream_factory: Callable[[Callable[[], Awaitable[None]]], AsyncGenerator[Dict[str, Any], None]],
    label: str,
) -> StreamingResponse:
    """为工具确认与外部执行恢复端点提供与主对话一致的后台 producer + journal + keepalive SSE。"""
    from app.services.ai.runtime.agentscope.confirmations import pending_agentscope_confirmations
    from app.services.ai.runtime.conversation_run_cancel import release_conversation_run_locks
    from app.services.ai.runtime.conversation_stream_journal import (
        TRANSIENT_EVENT_TYPES,
        conversation_stream_journal,
    )

    current_user_id = (user_info or {}).get("user_id") or (user_info or {}).get("id")
    pending = await pending_agentscope_confirmations.peek_async(
        pending_request_id,
        user_id=current_user_id,
    )
    conversation_id = (
        getattr(getattr(pending, "runner", None), "conversation_id", None)
        or (getattr(getattr(pending, "snapshot", None), "conversation_id", None) if pending else None)
    )
    lane_user_id = current_user_id or (getattr(pending, "user_id", None) if pending else None)

    client_disconnected_event = asyncio.Event()
    queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

    stream_journal_pending: list[dict[str, Any]] = []
    stream_journal_chars = 0
    stream_journal_last_flush = time.monotonic()
    lane_acquired = False

    async def _release_locks_on_abort() -> None:
        if lane_user_id and conversation_id:
            # 同主流：带本轮 lane 令牌做 compare-and-delete，避免把「取消后立刻
            # 发起的新一轮」刚抢到的锁一起删掉。
            from app.services.ai.runtime.conversation_run_registry import (
                conversation_run_registry,
            )

            handle = conversation_run_registry.get(lane_user_id, conversation_id)
            lane_token = getattr(handle, "lane_token", None) if handle is not None else None
            await release_conversation_run_locks(
                user_id=lane_user_id,
                conversation_id=conversation_id,
                trace_id=str(lane_token) if lane_token else None,
            )

    async def _flush_resume_journal(*, force: bool = False) -> None:
        nonlocal stream_journal_chars, stream_journal_last_flush
        if not stream_journal_pending or not conversation_id or not lane_user_id:
            return
        now = time.monotonic()
        if not force and now - stream_journal_last_flush < 1.0 and stream_journal_chars < 2000:
            return
        batch = list(stream_journal_pending)
        stream_journal_pending.clear()
        stream_journal_chars = 0
        stream_journal_last_flush = now
        await conversation_stream_journal.append(lane_user_id, conversation_id, batch)

    async def _record_resume_event(chunk: Any) -> None:
        nonlocal stream_journal_chars
        if not isinstance(chunk, dict) or not conversation_id or not lane_user_id:
            return
        event_type = str(chunk.get("type") or "")
        if event_type in TRANSIENT_EVENT_TYPES:
            return
        from app.services.ai.runtime.conversation_stream_journal import (
            is_thinking_heartbeat,
        )

        if is_thinking_heartbeat(chunk):
            # 与主流同口径：思考心跳不进日志，避免挤占 8000 条上限。
            return
        if event_type in _RESUME_JOURNAL_COALESCED_TYPES:
            stream_journal_pending.append(chunk)
            stream_journal_chars += len(str(chunk.get("content") or ""))
            await _flush_resume_journal()
            return
        await _flush_resume_journal(force=True)
        await conversation_stream_journal.append(lane_user_id, conversation_id, [chunk])

    async def _on_lane_acquired() -> None:
        nonlocal lane_acquired
        if lane_acquired:
            return
        if conversation_id and lane_user_id:
            # 权限确认 / 外部执行恢复与挂起前同属一轮思考卡片：只清旧事件列表、保留
            # `:seq` 单调递增，避免恢复流新事件从 1 重新编号后在前端 `orderTimelineBySeq`
            # 中插队到审批前步骤之前，也为后续放开恢复期事件续显保持游标连续。
            await conversation_stream_journal.clear(
                lane_user_id,
                conversation_id,
                preserve_seq=True,
            )
        lane_acquired = True

    async def _producer_task() -> None:
        try:
            async for chunk in stream_factory(_on_lane_acquired):
                if lane_acquired:
                    await _record_resume_event(chunk)
                if not client_disconnected_event.is_set():
                    await queue.put(("chunk", chunk))
            if not client_disconnected_event.is_set():
                await queue.put(("done", None))
            await _flush_resume_journal(force=True)
        except asyncio.CancelledError:
            from app.core.cancellation import spawn_detached

            spawn_detached(
                _release_locks_on_abort(),
                name=f"release-locks-resume-{conversation_id or 'unknown'}",
            )
            raise
        except Exception as exc:
            logger.error(
                "[ChatAPI] Background resume producer (%s) encountered error: %s",
                label,
                exc,
                exc_info=True,
            )
            if not client_disconnected_event.is_set():
                await queue.put(("error", exc))

    producer_task = asyncio.create_task(
        _producer_task(),
        name=f"chat-resume-producer-{label}-{conversation_id or 'unknown'}",
    )

    async def _producer_watchdog(
        hard_timeout: float, lock_grace_seconds: float = 5.0
    ) -> None:
        try:
            await asyncio.wait_for(asyncio.shield(producer_task), timeout=hard_timeout)
        except asyncio.TimeoutError:
            logger.error(
                "[ChatAPI] resume producer (%s) hard timeout %.0fs conversation=%s",
                label,
                hard_timeout,
                conversation_id,
            )
            if not producer_task.done():
                producer_task.cancel()
            # 与主通道同口径：恢复流（审批后继续跑）也要有终态帧，否则长工具
            # 卡住时卡片会一直显示「仍在处理中」。
            await _emit_producer_watchdog_timeout_frame(
                queue,
                hard_timeout=hard_timeout,
                conversation_id=conversation_id,
                label=label,
            )
            try:
                await asyncio.wait_for(
                    asyncio.shield(producer_task), timeout=lock_grace_seconds
                )
            except (asyncio.TimeoutError, asyncio.CancelledError):
                pass
            try:
                await _release_locks_on_abort()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "[ChatAPI] resume watchdog failed to release locks conversation=%s: %s",
                    conversation_id,
                    exc,
                )
        except asyncio.CancelledError:
            if not producer_task.done():
                producer_task.cancel()
            raise

    hard_timeout = await load_producer_hard_timeout()
    if hard_timeout > 0:
        watchdog_task = asyncio.create_task(
            _producer_watchdog(hard_timeout),
            name=f"chat-resume-watchdog-{label}-{conversation_id or 'unknown'}",
        )
        _BACKGROUND_TASKS.add(watchdog_task)
        watchdog_task.add_done_callback(_BACKGROUND_TASKS.discard)

    async def sse_generator() -> AsyncGenerator[str, None]:
        client_disconnected = False
        last_keepalive = 0.0
        try:
            while True:
                if not client_disconnected and await request.is_disconnected():
                    client_disconnected = True
                    client_disconnected_event.set()
                    break
                try:
                    tag, payload = await asyncio.wait_for(queue.get(), timeout=0.25)
                except asyncio.TimeoutError:
                    if producer_task.done() and queue.empty():
                        break
                    now = time.monotonic()
                    if now - last_keepalive >= 1.0:
                        yield 'data: {"type":"keepalive"}\n\n'
                        last_keepalive = now
                    continue

                if tag == "chunk":
                    yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                elif tag == "done":
                    yield "data: [DONE]\n\n"
                    break
                elif tag == "error":
                    try:
                        err_text = sanitize_error_text(payload) if payload is not None else "未知错误"
                    except Exception:
                        err_text = "服务处理出错，请稍后重试"
                    yield (
                        "data: "
                        + json.dumps({"type": "error", "content": err_text}, ensure_ascii=False)
                        + "\n\n"
                    )
                    yield "data: [DONE]\n\n"
                    break
        except asyncio.CancelledError:
            client_disconnected_event.set()
            logger.info(
                "[ChatAPI] Resume SSE (%s) cancelled by client for conversation=%s; "
                "background producer continues.",
                label,
                conversation_id,
            )
        finally:
            client_disconnected_event.set()

    return StreamingResponse(
        sse_generator(),
        media_type="text/event-stream",
        headers=SSE_RESPONSE_HEADERS,
    )


@router.post(
    "/permissions/{permission_request_id}/confirm",
    summary="确认或拒绝待执行工具调用",
    description="确认 AgentScope ASK 工具调用后继续原 Agent 运行，流式返回后续 SSE。",
)
async def confirm_tool_permission(
    permission_request_id: str,
    confirm_request: ToolPermissionConfirmRequest,
    request: Request,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    return await _build_resume_background_sse_response(
        request=request,
        pending_request_id=permission_request_id,
        user_info=user_info,
        label="permission",
        stream_factory=lambda on_lane_acquired: agent_service.resume_agentscope_permission_stream(
            permission_request_id=permission_request_id,
            confirmed=confirm_request.confirmed,
            grant_scope=confirm_request.scope,
            user_info=user_info,
            on_lane_acquired=on_lane_acquired,
        ),
    )


@router.post(
    "/conversations/{conversation_id}/approval-mode",
    summary="生成中切换审批模式（仅放宽）",
    description=(
        "会话生成中把审批模式切换到更宽松的一档（如 请求批准 → 自动批准），"
        "当前这一轮后续的工具调用立即按新模式判定。收严请等生成结束后再切。"
    ),
)
async def update_runtime_approval_mode(
    conversation_id: str,
    payload: RuntimeApprovalModeUpdateRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    from app.services.ai.runtime.agentscope.runtime_approval_mode import (
        is_approval_mode_widening,
        normalize_runtime_approval_mode,
        runtime_approval_modes,
    )

    user_id = _require_chat_user_id(user_info)
    if not await _conversation_belongs_to_user(
        db, user_id, conversation_id, instance_id=payload.instance_id
    ):
        raise HTTPException(status_code=404, detail="会话不存在")

    target = normalize_runtime_approval_mode(payload.approval_mode)
    if target is None:
        raise HTTPException(status_code=400, detail="无效的审批模式")

    # 目标必须比三种已知的当前值都更宽松：客户端自报的当前模式、本轮真实基准模式
    # （runner 固化值，刷新页面后客户端未必知道）、当前已生效的运行时覆盖。
    # 缺少本轮基准时至少要有 from 或覆盖，不能凭空放宽。
    from_mode = normalize_runtime_approval_mode(payload.from_approval_mode)
    base_mode = await runtime_approval_modes.get_turn_base(user_id, conversation_id)
    active_mode = await runtime_approval_modes.get_active_mode(user_id, conversation_id)
    known_modes: list[str] = []
    for mode in (from_mode, base_mode, active_mode):
        if mode is not None and mode not in known_modes:
            known_modes.append(mode)
    if not known_modes:
        raise HTTPException(status_code=400, detail="缺少当前审批模式，无法确认是否为放宽切换")

    # 幂等重试：目标已等于当前生效覆盖，且不违反任何已知基准时视为成功（不重复写）。
    if active_mode == target and all(
        mode == target or is_approval_mode_widening(mode, target) for mode in known_modes
    ):
        return StandardResponse(
            data={
                "conversation_id": conversation_id,
                "approval_mode": target,
                "applied": False,
            }
        )

    if any(not is_approval_mode_widening(base, target) for base in known_modes):
        raise HTTPException(
            status_code=400,
            detail="生成中只能切换到更宽松的审批模式，收严请在生成结束后切换",
        )

    applied, effective = await runtime_approval_modes.set_if_widening(
        user_id, conversation_id, target, from_mode=from_mode
    )
    final_mode = normalize_runtime_approval_mode(effective)
    if final_mode is None:
        raise HTTPException(status_code=400, detail="当前状态不允许切换到该审批模式，请稍后重试")
    # 并发写入时存储里可能已是更宽松的一方：返回真正生效的模式，前端据此展示与自动确认。
    return StandardResponse(
        data={
            "conversation_id": conversation_id,
            "approval_mode": final_mode,
            "applied": applied,
        }
    )


@router.get(
    "/permissions/grants/{conversation_id}",
    summary="列出本会话已放行的工具",
    description=(
        "返回当前用户在该会话内已授权「本会话总是允许」的工具名。"
        "注意：历史回放只重建时间线、不重建确认卡片，撤销入口目前只在本轮页面内可见。"
    ),
)
async def list_tool_permission_grants(
    conversation_id: str,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    from app.services.ai.runtime.agentscope.session_permission_grants import (
        session_permission_grants,
    )

    tool_names = await session_permission_grants.list_grants(
        user_info.get("user_id") or user_info.get("id"),
        conversation_id,
    )
    return StandardResponse(
        data={"conversation_id": conversation_id, "tool_names": tool_names}
    )


@router.delete(
    "/permissions/grants/{conversation_id}/{tool_name}",
    summary="撤销本会话的工具授权",
    description="撤销后该工具在本会话内重新回到逐次确认。",
)
async def revoke_tool_permission_grant(
    conversation_id: str,
    tool_name: str,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    from app.services.ai.runtime.agentscope.session_permission_grants import (
        session_permission_grants,
    )

    revoked = await session_permission_grants.revoke(
        user_info.get("user_id") or user_info.get("id"),
        conversation_id,
        tool_name,
    )
    return StandardResponse(
        data={
            "conversation_id": conversation_id,
            "tool_name": tool_name,
            "revoked": revoked,
        }
    )


@router.post(
    "/external-executions/{external_execution_request_id}/resume",
    summary="提交外部执行工具结果并恢复 Agent",
    description="客户端执行 external tool 后，通过此接口回传结果并继续原 Agent 运行。",
)
async def resume_external_execution(
    external_execution_request_id: str,
    resume_request: ExternalExecutionResumeRequest,
    request: Request,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    return await _build_resume_background_sse_response(
        request=request,
        pending_request_id=external_execution_request_id,
        user_info=user_info,
        label="external",
        stream_factory=lambda on_lane_acquired: agent_service.resume_agentscope_external_execution_stream(
            external_execution_request_id=external_execution_request_id,
            results=[item.model_dump() for item in resume_request.results],
            user_info=user_info,
            on_lane_acquired=on_lane_acquired,
        ),
    )


class _ChatHistoryQueryParams:
    """`/history` 与 `/admin/history` 共用的查询参数。

    两个路由共用同一份签名，避免「审计端点加了筛选条件、常规端点忘了加」这类漂移。
    """

    def __init__(
        self,
        page: int = 1,
        page_size: int = 20,
        agent_id: Optional[str] = None,
        conversation_id: Optional[str] = None,
        username: Optional[str] = None,
        user_key: Optional[str] = None,
        keyword: Optional[str] = None,
        status: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        group_by_conversation: bool = False,
        scope: Optional[str] = None,
    ) -> None:
        self.page = page
        self.page_size = page_size
        self.agent_id = agent_id
        self.conversation_id = conversation_id
        self.username = username
        self.user_key = user_key
        self.keyword = keyword
        self.status = status
        self.start_date = start_date
        self.end_date = end_date
        self.group_by_conversation = group_by_conversation
        self.scope = scope


class _ChatUserSummaryQueryParams:
    """`/admin/user-summary`（按用户聚合视图）的查询参数。

    刻意只保留「会话级能筛」的维度（来源 / 智能体 / 时间）＋ 用户维度的关键词与状态：
    用户卡的数字随筛选变化，所以这里每多一个条件，聚合口径都要跟着对齐一次。
    """

    def __init__(
        self,
        page: int = 1,
        page_size: int = 20,
        keyword: Optional[str] = None,
        status: Optional[str] = None,
        agent_id: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        scope: Optional[str] = None,
        sort: Optional[str] = None,
    ) -> None:
        self.page = page
        self.page_size = page_size
        self.keyword = keyword
        self.status = status
        self.agent_id = agent_id
        self.start_date = start_date
        self.end_date = end_date
        self.scope = scope
        self.sort = sort


def _parse_history_date_range(
    start_date: Optional[str], end_date: Optional[str]
) -> Tuple[Optional[datetime], Optional[datetime]]:
    """解析聊天日志的日期区间参数，非法格式一律 400。

    结束日期的纯日期（`YYYY-MM-DD`）补到当日 23:59:59.999999：前端用的是
    `<input type="date">`，只给日期时 `created_at <= 2026-12-07 00:00:00` 会把
    当天写下的历史整段漏掉——用户看到的是「选到今天，今天的记录反而没了」。

    表里的 `created_at` 是 naive 本地时间（`datetime.now`）：带时区偏移（含 `Z`）的
    ISO 字符串必须先换算成本地时间再去掉 `tzinfo`，否则 PostgreSQL（asyncpg）把
    aware datetime 和 `TIMESTAMP WITHOUT TIME ZONE` 比较会直接抛 500。
    """
    start_dt = None
    end_dt = None
    try:
        if start_date:
            start_dt = datetime.fromisoformat(str(start_date).strip().replace("Z", "+00:00"))
            if start_dt.tzinfo is not None:
                start_dt = start_dt.astimezone().replace(tzinfo=None)
        if end_date:
            raw = str(end_date).strip()
            end_dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if end_dt.tzinfo is not None:
                end_dt = end_dt.astimezone().replace(tzinfo=None)
            # 判定依据是「有没有时间部分」而不是字符长度：`2026-12-07` 是纯日期，
            # `2026-12-07Z` 不该因为多一个字符就被当成带时间的区间端点。
            if not any(sep in raw for sep in ("T", " ", ":")):
                end_dt = end_dt.replace(hour=23, minute=59, second=59, microsecond=999999)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use ISO 8601.")
    return start_dt, end_dt


#: SQL BIGINT 有符号上限：超过此值的脏数据不能进 `User.id IN (...)`，否则 PG/MySQL 会报越界 500。
_MAX_BIGINT_ID = (1 << 63) - 1


def _parse_positive_int_ids(values: List[Any]) -> List[int]:
    """安全抽取正整数账号 ID：拒绝 Unicode 上标数字（如 `²`）与超 BIGINT 越界值。"""
    ids: set[int] = set()
    for value in values:
        text = str(value or "").strip()
        if not text or not (text.isascii() and text.isdigit()):
            continue
        parsed = int(text)
        if 0 < parsed <= _MAX_BIGINT_ID:
            ids.add(parsed)
    return sorted(ids)


def _remember_missing_owner(store: Dict[str, str], row: Any) -> None:
    """记下「username 为空但 user_id 有值」的历史行（trace_id → user_id）。

    审计页下钻时列表子行与面包屑必须显示同一个人：这类行按用户名 join 不到账号表，
    只能稍后按 id 反查补名字，否则会出现「面包屑是张三、下面每行署名匿名」。
    """
    if str(getattr(row, "username", "") or "").strip():
        return
    user_id = str(getattr(row, "user_id", "") or "").strip()
    trace_id = str(getattr(row, "trace_id", "") or "")
    if user_id and trace_id:
        store[trace_id] = user_id


async def _load_user_display_by_id(
    db: AsyncSession, user_ids: List[Any]
) -> Dict[str, Dict[str, Any]]:
    """按账号 id 批量取「用户名 / 真实姓名 / 头像」，用于 username 缺失的存量行。"""
    from app.models.user import User
    from sqlalchemy import select

    ids = _parse_positive_int_ids(user_ids)
    if not ids:
        return {}
    rows = (
        await db.execute(
            select(User.id, User.user_name, User.real_name, User.avatar_url).where(
                User.id.in_(ids)
            )
        )
    ).all()
    result: Dict[str, Dict[str, Any]] = {}
    for user_id, user_name, real_name, avatar_url in rows:
        display: Dict[str, Any] = {}
        if str(user_name or "").strip():
            display["username"] = str(user_name).strip()
        clean_real_name = str(real_name or "").strip()
        if clean_real_name:
            display["user_real_name"] = clean_real_name
        if avatar_url:
            display["user_avatar_url"] = str(avatar_url)
        if display:
            result[str(user_id)] = display
    return result


async def _load_user_display_map(
    db: AsyncSession, usernames: List[Any]
) -> Dict[str, Dict[str, Any]]:
    """按用户名批量取「真实姓名 / 头像」，供审计页把 `demo2` 显示成 `demo2 · 陈晓龙`。

    一次 `IN` 查询覆盖整页，绝不逐行查（审计页一页几十行，逐行查就是几十次往返）。
    查不到的账号（已删除 / 外部同步）不出现在结果里，前端回落到只显示用户名。
    """
    from app.models.user import User
    from sqlalchemy import select

    names = sorted({str(name) for name in usernames if str(name or "").strip()})
    if not names:
        return {}
    rows = (
        await db.execute(
            select(User.user_name, User.real_name, User.avatar_url).where(
                User.user_name.in_(names)
            )
        )
    ).all()
    result: Dict[str, Dict[str, Any]] = {}
    for user_name, real_name, avatar_url in rows:
        display: Dict[str, Any] = {}
        clean_real_name = str(real_name or "").strip()
        if clean_real_name:
            display["user_real_name"] = clean_real_name
        if avatar_url:
            display["user_avatar_url"] = str(avatar_url)
        if display:
            # 键统一小写：SQL 的 IN 走库的排序规则（MySQL 默认大小写不敏感），
            # 但字典查找是精确匹配，不归一就会出现「SQL 查到了、回填时丢了」。
            result[str(user_name).strip().lower()] = display
    return result


async def _resolve_owner_user_ids_by_username(
    db: AsyncSession, usernames: List[Any]
) -> Dict[str, str]:
    """审计视图：把历史行上的用户名解析成用户 ID。

    资源范围按「归属用户 + 会话」存储，历史行可能只有 username（早期行的 user_id 为空），
    所以要能按用户名回填出归属人，否则管理员的审计列表里项目范围会整列为空。
    """
    from app.models.user import User
    from sqlalchemy import select

    names = sorted({str(name) for name in usernames if str(name or "").strip()})
    if not names:
        return {}
    result = await db.execute(select(User.user_name, User.id).where(User.user_name.in_(names)))
    return {str(name): str(user_id) for name, user_id in result.all()}


async def _load_history_resource_scopes(
    db: AsyncSession,
    rows: List[Any],
    *,
    scoped_user_id: Optional[str],
    cross_user: bool,
) -> List[Dict[str, Any]]:
    """按归属读取这些历史行所属会话的资源范围，返回值与 `rows` **一一对应**（同序同长）。

    - 自隔离视图：所有行都属于 `scoped_user_id`，一次批量读。
    - 审计视图（`cross_user`）：同一页里可能混着多个用户，必须按「归属用户 + 会话」
      逐个读，否则读到的是管理员自己名下的空范围，审计页的项目范围会整列丢失。

    刻意返回**列表**而不是 `conversation_id -> scope` 映射：审计视图一页里同一个
    conversation_id 可能分属两个归属人（历史遗留的串号会话），按 cid 建映射会互相覆盖，
    把项目名显示成另一个人的；列表按行对齐则天然没有这个歧义。
    """
    if not rows:
        return []

    if not cross_user:
        conversation_ids = [
            str(getattr(row, "conversation_id", "") or "") for row in rows
        ]
        wanted = [cid for cid in conversation_ids if cid]
        scopes = (
            await ConversationResourceService.get_many(scoped_user_id, wanted)
            if wanted
            else {}
        )
        return [scopes.get(cid, {}) if cid else {} for cid in conversation_ids]

    owner_map = await _resolve_owner_user_ids_by_username(
        db, [getattr(row, "username", None) for row in rows]
    )
    row_keys: List[tuple[str, str]] = []
    pairs: List[tuple[str, str]] = []
    for row in rows:
        conversation_id = str(getattr(row, "conversation_id", "") or "")
        owner_id = str(
            getattr(row, "user_id", "")
            or owner_map.get(str(getattr(row, "username", "") or ""))
            or ""
        )
        row_keys.append((owner_id, conversation_id))
        if owner_id and conversation_id:
            pairs.append((owner_id, conversation_id))

    scopes_by_owner = (
        await ConversationResourceService.get_many_for_owners(pairs) if pairs else {}
    )
    return [
        scopes_by_owner.get((owner_id, conversation_id), {})
        if conversation_id
        else {}
        for owner_id, conversation_id in row_keys
    ]


#: 图片用量里允许回填给前端的键。
#:
#: 白名单而不是黑名单：`meta_info` 是公共字段，谁往里塞东西都不会通知到这里，
#: 用黑名单早晚会漏（`timeout_seconds`、决策快照就是塞在同一个字段里的）。
_IMAGE_USAGE_KEYS = (
    "tool",
    "requested_count",
    "succeeded_count",
    "size",
    "model",
    "upstream_tokens",
    "elapsed_ms",
)


async def _load_image_usage_by_trace(
    db: AsyncSession, trace_ids: List[str]
) -> Dict[str, List[Dict[str, Any]]]:
    """按 trace 批量取图像工具用量（原始单次记录，不聚合）。

    为什么不复用 `/dashboard/token-stats/image-usage` 那套聚合：那里是运营报表
    口径（按人/按智能体汇总），这里要喂给消息气泡，必须与 SSE 推送的单次事件
    同构，否则前端得为「实时」和「历史」维护两套渲染。
    """
    if not trace_ids:
        return {}

    from sqlalchemy import case, or_, select

    from app.models.audit import AgentExecutionTrace
    from app.utils.image_usage import IMAGE_USAGE_TOOL_NAMES, image_usage_from_tool_output

    # 只取 image_usage 这一个 JSON 键：meta_info 里还有决策快照等大对象，
    # 整列拖回来只为抽一个小字典不划算。
    usage_col = AgentExecutionTrace.meta_info["image_usage"]
    is_image_tool = AgentExecutionTrace.tool_name.in_(sorted(IMAGE_USAGE_TOOL_NAMES))
    stmt = (
        select(
            AgentExecutionTrace.trace_id,
            usage_col.label("image_usage"),
            # 历史兜底要读整段工具输出，但只有图像工具需要——用 CASE 把别的工具
            # （尤其是 model_call 的大响应）挡掉，别为了几个字段把整列拖回来。
            case((is_image_tool, AgentExecutionTrace.tool_output), else_=None).label(
                "tool_output"
            ),
        )
        .where(
            AgentExecutionTrace.trace_id.in_(trace_ids),
            or_(usage_col.isnot(None), is_image_tool),
        )
        .order_by(AgentExecutionTrace.trace_id, AgentExecutionTrace.step_number)
    )

    rows = (await db.execute(stmt)).all()
    by_trace: Dict[str, List[Dict[str, Any]]] = {}
    for trace_id, raw, tool_output in rows:
        usage: Any = raw
        if isinstance(usage, (str, bytes, bytearray)):
            try:
                usage = json.loads(usage)
            except (TypeError, ValueError):
                usage = None
        if not isinstance(usage, dict) or not usage:
            # 修复前的轨迹把量留在了工具输出里（见 app/utils/image_usage 的说明）
            usage = image_usage_from_tool_output(tool_output)
        if not isinstance(usage, dict):
            continue
        cleaned = {key: usage[key] for key in _IMAGE_USAGE_KEYS if key in usage}
        if not cleaned:
            continue
        by_trace.setdefault(str(trace_id), []).append(cleaned)
    return by_trace


async def _build_chat_history_response(
    *,
    params: "_ChatHistoryQueryParams",
    request: Request,
    db: AsyncSession,
    cross_user: bool,
):
    """历史查询的唯一实现；`cross_user` 仅供审计端点使用。"""
    from sqlalchemy import select
    from app.schemas.agent import AgentExecutionHistoryResponse
    from app.services.ai.agent_manager import load_agent_identity_map

    start_dt, end_dt = _parse_history_date_range(params.start_date, params.end_date)

    user_info = getattr(request.state, "user", None) if request else None
    if not user_info:
        raise HTTPException(status_code=401, detail="缺少用户身份")

    if cross_user:
        # 审计视图（仅 admin 可达，见 `/admin/history` 的 require_admin）：按 username
        # 可选筛选，但不做用户过滤——这正是聊天日志审计页需要的跨用户视图。
        # 注意：常规端点永远不会走到这里，EmbedChat 的会话读取始终自隔离。
        history_user_id: Optional[str] = None
    else:
        # 1. 会话数据严格自隔离：任何角色（含 admin）都只能读取自己的历史。
        #    这里刻意不再保留 `role == "admin"` 的跨用户旁路——admin 登录 EmbedChat 时
        #    若继承了他人残留的会话 ID，就会真的读到别人的会话正文。
        history_user_id = _require_chat_user_id(user_info)

    # 查询构建收敛到 app/services/ai/history_query.py：
    # 会话级属性（来源 / 智能体 / 时间）过滤分组代表行，
    # 轮次级属性（关键词 / 状态）以会话键 IN 子查询判定会话内存在性。
    query, count_query = build_history_query(
        page=params.page,
        page_size=params.page_size,
        user_id=history_user_id,
        username=params.username,
        # user_key 只给审计视图用：常规端点若接受它，就等于用一个查询参数绕开了
        # `user_id` 自隔离（同一份筛选逻辑里 user_key 的优先级最高）。
        user_key=params.user_key if cross_user else None,
        agent_id=params.agent_id,
        conversation_id=params.conversation_id,
        keyword=params.keyword,
        status=params.status,
        start_dt=start_dt,
        end_dt=end_dt,
        scope=params.scope,
        group_by_conversation=params.group_by_conversation,
    )

    # Get Total Count
    total_result = await db.execute(count_query)
    total = total_result.scalar() or 0

    result = await db.execute(query)
    
    # 智能体身份不再整表拉取：改成拿到本页行之后按 agent_id 精确查
    # （见下方 items 组装处的 load_agent_identity_map）。整表拉取既浪费一次全表扫描，
    # 又会被 list_agents 的可见性过滤连累——那正是普通用户看不到智能体名的根因。

    # /history is DB-backed, while reusable-result metadata is also persisted in
    # Redis history. Merge it by assistant trace_id so a refreshed conversation
    # can restore both the data badge and the generated/reused relation.
    # 审计视图刻意跳过：Redis 历史按「用户 + 会话」存储，用管理员身份读他人会话只会
    # 读到空值（或管理员自己名下的同名会话），没有任何可用的跨用户语义。
    reusable_metadata_by_trace: Dict[str, Dict[str, Any]] = {}
    redis_identity_by_trace: Dict[str, Dict[str, Any]] = {}
    if (
        params.conversation_id
        and not cross_user
        and _should_enrich_history_reusable_metadata(user_info)
    ):
        try:
            redis_window = _history_reusable_metadata_window(params.page, params.page_size)
            redis_history = await memory_service.get_history(
                _require_chat_user_id(user_info),
                params.conversation_id,
                **redis_window,
            )
            for message in redis_history:
                if message.get("role") != "assistant" or not message.get("trace_id"):
                    continue
                metadata: Dict[str, Any] = {}
                # 旧 Redis 消息可能没有该字段；不要用默认 false 覆盖数据库里
                # 已经保存的 has_data_output=true。
                if message.get("has_data_output"):
                    metadata["has_data_output"] = True
                if message.get("reusable_result_id"):
                    metadata["reusable_result_id"] = str(message["reusable_result_id"])
                if message.get("reusable_result_status"):
                    metadata["reusable_result_status"] = str(message["reusable_result_status"])
                reusable_metadata_by_trace[str(message["trace_id"])] = metadata
                # 同一轮在 Redis 里存了智能体名字，顺带收下来给存量行兜底（不额外读一次）
                if message.get("agent_name") or message.get("agent_display_name"):
                    redis_identity_by_trace[str(message["trace_id"])] = {
                        "agent_name": message.get("agent_name"),
                        "agent_display_name": message.get("agent_display_name"),
                    }
        except Exception as exc:
            logger.debug("[History API] Failed to enrich output metadata from Redis: %s", exc)

    items = []
    #: username 为空的存量行：trace_id → user_id，供最后的账号回填使用
    missing_owner_by_trace: Dict[str, str] = {}
    if params.group_by_conversation:
        rows = result.all()
        scopes = await _load_history_resource_scopes(
            db,
            [row_obj for row_obj, _ in rows],
            scoped_user_id=history_user_id,
            cross_user=cross_user,
        )
        agent_map = await load_agent_identity_map(
            db, [getattr(row_obj, "agent_id", None) for row_obj, _ in rows]
        )
        for index, (row_obj, turn_count) in enumerate(rows):
            _remember_missing_owner(missing_owner_by_trace, row_obj)
            item = AgentExecutionHistoryResponse.from_orm(row_obj)
            item = item.model_copy(update=reusable_metadata_by_trace.get(str(item.trace_id), {}))
            item.turn_count = turn_count
            _apply_agent_identity(item, agent_map, redis_identity_by_trace)
            if item.conversation_id:
                scope = scopes[index] if index < len(scopes) else {}
                item.project_name = scope.get("project_name") or None
            items.append(item)
    else:
        rows = result.scalars().all()
        scopes = await _load_history_resource_scopes(
            db, list(rows), scoped_user_id=history_user_id, cross_user=cross_user
        )
        agent_map = await load_agent_identity_map(
            db, [getattr(row, "agent_id", None) for row in rows]
        )
        for index, row in enumerate(rows):
            _remember_missing_owner(missing_owner_by_trace, row)
            item = AgentExecutionHistoryResponse.from_orm(row)
            item = item.model_copy(update=reusable_metadata_by_trace.get(str(item.trace_id), {}))
            _apply_agent_identity(item, agent_map, redis_identity_by_trace)
            if item.conversation_id:
                scope = scopes[index] if index < len(scopes) else {}
                item.project_name = scope.get("project_name") or None
            items.append(item)
    
    # 引用详情走 Redis 旁路存储（见 knowledge_citation_store）：DB 历史本身不含它，
    # 这里统一回填一次，让刷新后的历史消息仍能展开引用弹层。
    # 放在组装循环之后而非其中，是因为 result.all() 只能消费一次，且分组/非分组
    # 两个分支都要覆盖。
    if items:
        from app.services.ai.knowledge_citation_store import knowledge_citation_store

        citations_by_trace = await knowledge_citation_store.load_many(
            [str(item.trace_id) for item in items if item.trace_id]
        )
        if citations_by_trace:
            items = [
                item.model_copy(update={"citations": citations_by_trace[str(item.trace_id)]})
                if str(item.trace_id or "") in citations_by_trace
                else item
                for item in items
            ]

    # 图片用量同理批量回填。不回填的话刷新页面后消息底部的「图片：出图 2 张 …」
    # 就消失（那行只来自本轮 SSE），用户会以为图片没计量、或者以为账单是错的。
    if items:
        image_usage_by_trace = await _load_image_usage_by_trace(
            db, [str(item.trace_id) for item in items if item.trace_id]
        )
        if image_usage_by_trace:
            items = [
                item.model_copy(update={"image_usage": image_usage_by_trace[str(item.trace_id)]})
                if str(item.trace_id or "") in image_usage_by_trace
                else item
                for item in items
            ]

    # username 为空的存量行：先按 user_id 反查补出用户名，后面的姓名回填才有键可用。
    if missing_owner_by_trace:
        owner_by_id = await _load_user_display_by_id(
            db, sorted(set(missing_owner_by_trace.values()))
        )
        if owner_by_id:
            items = [
                item.model_copy(
                    update=owner_by_id[missing_owner_by_trace[str(item.trace_id)]]
                )
                if str(item.trace_id) in missing_owner_by_trace
                and missing_owner_by_trace[str(item.trace_id)] in owner_by_id
                else item
                for item in items
            ]

    # 归属用户的真实姓名 / 头像：历史行只落 `username`，审计页要把 `demo2` 认成
    # `demo2 · 陈晓龙` 只能靠反查账号表。整页一次 IN 查询，不逐行查。
    if items:
        user_display_by_name = await _load_user_display_map(
            db, [item.username for item in items]
        )
        if user_display_by_name:
            items = [
                item.model_copy(update=user_display_by_name[str(item.username or "").strip().lower()])
                if str(item.username or "").strip().lower() in user_display_by_name
                else item
                for item in items
            ]

    return StandardResponse(data=AgentExecutionHistoryListResponse(
        total=total,
        page=params.page,
        page_size=params.page_size,
        items=items
    ))


class HomeRecommendationRequest(BaseModel):
    """首页推荐生成参数；variation 只用于“换一批”时换角度。"""

    variation: str = Field(default="", max_length=64)
    days: int = Field(default=3, ge=1, le=7)


@router.get(
    "/home-context",
    summary="获取欢迎页最近会话上下文",
    description="当前用户最近 N 天的普通会话，仅返回标题、智能体与时间，不触发模型调用；days=0 表示不限时间，只取最近一条。",
)
async def get_home_context(
    days: int = Query(0, ge=0, le=365),
    limit: int = Query(1, ge=1, le=5),
    request: Request = None,
    db: AsyncSession = Depends(get_db_session),
):
    user_info = getattr(request.state, "user", None) if request else None
    user_id = _require_numeric_chat_user_id(user_info)
    from app.services.workbench_conversation_service import list_recent_conversations

    # days=0 表示“只要最近一条”，不受时间窗限制；继续入口用这个口径。
    since = datetime.now() - timedelta(days=days) if days > 0 else None
    rows = await list_recent_conversations(db, user_id=user_id, limit=limit, since=since)
    items = []
    for row in rows:
        target = row.get("target") or {}
        items.append({
            "conversation_id": target.get("conversation_id") or "",
            "title": row.get("title") or "未命名会话",
            "subtitle": row.get("subtitle") or "",
            "agent_id": target.get("agent_id") or "",
            "occurred_at": row.get("occurred_at") or "",
        })
    return {"items": items, "count": len(items)}


class InputPolishContextMessage(BaseModel):
    role: str = Field(..., max_length=20, description="user 或 assistant")
    content: str = Field(default="", max_length=4000, description="消息纯文本摘录")


class InputPolishContext(BaseModel):
    recent_messages: List[InputPolishContextMessage] = Field(
        default_factory=list,
        max_length=20,
        description="最近 1~3 轮有效对话摘录",
    )
    agent_name: Optional[str] = Field(default=None, max_length=120)
    agent_description: Optional[str] = Field(default=None, max_length=320)
    datasets: List[str] = Field(default_factory=list, max_length=20)
    knowledge_bases: List[str] = Field(default_factory=list, max_length=20)
    skills: List[str] = Field(default_factory=list, max_length=20)
    attachments: List[str] = Field(default_factory=list, max_length=20)


class InputPolishRequest(BaseModel):
    text: str = Field(..., description="输入框里尚未发送的文字")
    model: Optional[str] = Field(
        default=None,
        max_length=200,
        description="当前手动选择的模型；缺省使用系统默认模型",
    )
    agent_id: Optional[str] = Field(
        default=None,
        max_length=128,
        description="当前调试/会话智能体 ID；用于沿用主聊天的模型白名单豁免",
    )
    version_id: Optional[str] = Field(
        default=None,
        max_length=128,
        description="当前调试的智能体版本 ID",
    )
    variant: int = Field(
        default=0,
        ge=0,
        le=20,
        description="换一版时递增，用于生成不同措辞",
    )
    use_context: bool = Field(
        default=True,
        description="是否结合传入的对话与资源上下文优化表达",
    )
    context: Optional[InputPolishContext] = Field(
        default=None,
        description="可选的轻量上下文（最近对话、当前智能体、已挂载资源名称）",
    )


class InputPolishResponse(BaseModel):
    suggestion: str
    changes: List[str] = Field(default_factory=list)
    questions: List[str] = Field(default_factory=list)
    variant: int = 0
    context_used: bool = False
    context_summary: List[str] = Field(default_factory=list)


@router.post(
    "/home-recommendations",
    summary="生成欢迎页行动推荐",
    description="基于当前用户最近 N 天会话生成 3 张可执行卡片；无上下文时返回空列表。",
)
async def generate_home_recommendations_endpoint(
    payload: Optional[HomeRecommendationRequest] = None,
    request: Request = None,
    db: AsyncSession = Depends(get_db_session),
):
    user_info = getattr(request.state, "user", None) if request else None
    user_id = _require_chat_user_id(user_info)
    from app.services.ai.home_recommendation_service import (
        generate_home_recommendations,
        load_recent_conversation_context,
    )

    days = payload.days if payload else 3
    context = await load_recent_conversation_context(db, user_id=user_id, days=days, limit=5)
    if not context:
        return {"cards": [], "source_count": 0}
    try:
        cards = await generate_home_recommendations(
            context,
            variation_seed=payload.variation if payload else "",
            days=days,
        )
    except Exception as exc:
        logger.warning("Failed to generate home recommendations: %s", exc)
        raise HTTPException(status_code=503, detail="生成推荐失败，请稍后重试") from exc
    return {"cards": cards, "source_count": len(context)}


@router.post(
    "/input-polish",
    response_model=StandardResponse[InputPolishResponse],
    summary="优化输入表达",
    description=(
        "把输入框里还没说清楚的输入整理成更清晰的表达。只调用一次模型："
        "不创建会话、不写历史、不占上下文，也不代表用户发送消息。"
    ),
)
async def polish_chat_input(
    payload: InputPolishRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
    # 与 require_api_key 的 db 用同一个 function-scope 依赖（FastAPI 按 callable+scope
    # 缓存复用），这样下面的 commit 能一并结束鉴权阶段留下的事务、把连接还给连接池。
    db: AsyncSession = Depends(get_db_session, scope="function"),
):
    chat_user_id = _require_chat_user_id(user_info)

    from app.services.ai.input_polish_service import (
        polish_input_text,
        validate_input_polish_text,
    )
    from app.utils.model_credentials import ModelCredentialError

    try:
        text = validate_input_polish_text(payload.text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if await hit_rate_limit(
        f"chat:input-polish:{chat_user_id}",
        CHAT_INPUT_POLISH_RATE_LIMIT_PER_MINUTE,
    ):
        raise HTTPException(status_code=429, detail="优化请求过于频繁，请稍后再试")

    override_model = (payload.model or "").strip() or None
    # 手动选的模型仍要过同一份白名单；没选时走系统默认模型，由运行时解析。
    await _enforce_chat_model_whitelist(
        db=db,
        user_info=user_info,
        chat_user_id=chat_user_id,
        effective_execution_options={"model": override_model or ""},
        agent_id=payload.agent_id,
        version_id=payload.version_id,
    )
    # 与主聊天相同，月度配额耗尽后不能再发起新的模型调用（否则这是可无限
    # 绕过额度、产生真实供应商费用的入口）。无用户名的内部调用沿用原行为。
    from app.services.quota_service import QuotaService

    quota_block = await QuotaService(db).check_before_call(user_info)
    if quota_block:
        raise HTTPException(status_code=429, detail=quota_block)
    # 白名单校验只读，结束后立刻提交以结束事务、把连接还给连接池：接下来最长 25 秒
    # 的模型调用（以及失败后的纠错重试）不能一直占着池化连接和它持有的共享 MDL。
    await db.commit()

    try:
        polish_kwargs: Dict[str, Any] = {
            "variant": payload.variant or 0,
            "model_override": override_model,
        }
        if payload.context is not None or payload.use_context is False:
            polish_kwargs["use_context"] = bool(payload.use_context)
            polish_kwargs["context"] = (
                payload.context.model_dump() if payload.context is not None else None
            )
        result = await polish_input_text(
            text,
            **polish_kwargs,
        )
    except asyncio.TimeoutError as exc:
        raise HTTPException(status_code=504, detail="模型响应超时，请稍后再试") from exc
    except ModelCredentialError as exc:
        # ModelCredentialError 继承自 ValueError：必须排在通用 ValueError 前面，
        # 否则「模型凭据不可用」会被误报成「模型返回的建议不可用，请重试」。
        logger.warning("Input polish model credential unavailable: %s", exc)
        raise HTTPException(
            status_code=503,
            detail="当前模型配置不可用，请联系管理员检查模型凭据",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="模型返回的建议不可用，请重试") from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - 不把上游错误细节透给前端
        logger.warning("Failed to polish chat input: %s", exc)
        raise HTTPException(status_code=503, detail="优化表达失败，请稍后再试") from exc

    return StandardResponse(
        data=InputPolishResponse(
            suggestion=result["suggestion"],
            changes=list(result.get("changes") or []),
            questions=list(result.get("questions") or []),
            variant=int(result.get("variant") or 0),
            context_used=bool(result.get("context_used")),
            context_summary=list(result.get("context_summary") or []),
        )
    )


@router.get("/history", 
    response_model=StandardResponse[AgentExecutionHistoryListResponse],
    summary="查询历史记录",
    description="支持分页、筛选查询持久化的对话历史。支持按会话聚合展示。"
)
async def get_history(
    params: _ChatHistoryQueryParams = Depends(),
    request: Request = None,
    db: AsyncSession = Depends(get_db_session)
):
    """当前用户自己的历史记录。任何角色（含 admin）都看不到他人会话。"""
    return await _build_chat_history_response(
        params=params, request=request, db=db, cross_user=False
    )


@router.get(
    "/admin/history",
    response_model=StandardResponse[AgentExecutionHistoryListResponse],
    summary="[审计] 查询全部用户历史记录",
    description=(
        "聊天日志审计页专用：admin 可跨用户查询会话历史，支持按 username 筛选。"
        "非 admin 一律 403。聊天界面（EmbedChat）不会调用此端点。"
    ),
    dependencies=[Depends(require_admin)],
)
async def get_admin_history(
    params: _ChatHistoryQueryParams = Depends(),
    request: Request = None,
    db: AsyncSession = Depends(get_db_session)
):
    """聊天日志审计：admin 跨用户历史视图（require_admin 门控）。"""
    return await _build_chat_history_response(
        params=params, request=request, db=db, cross_user=True
    )


@router.get(
    "/admin/user-summary",
    response_model=StandardResponse[ChatUserSummaryListResponse],
    summary="[审计] 按用户聚合聊天日志",
    description=(
        "聊天日志审计页「按用户」视图的数据源：按归属人聚合会话数 / 轮次数 / 异常数 / "
        "最近活跃时间，支持用户名或真实姓名关键词、状态、智能体、时间与来源筛选。"
        "非 admin 一律 403；普通用户看自己的日志不需要这个维度。"
    ),
    dependencies=[Depends(require_admin)],
)
async def get_admin_chat_user_summary(
    params: _ChatUserSummaryQueryParams = Depends(),
    db: AsyncSession = Depends(get_db_session),
):
    """按用户维度聚合的历史统计（admin 专属）。

    「按用户」与「按会话」的分工：前者回答「谁在用、用了多少、谁在报错」，后者回答
    「这段提问发生在哪个会话里」。因此关键词在这里只匹配人（用户名 / 真实姓名），
    而不是消息正文——搜正文请用「按会话」。
    """
    from app.schemas.agent import ChatUserSummaryItem
    from app.services.ai.history_query import build_user_summary_query

    start_dt, end_dt = _parse_history_date_range(params.start_date, params.end_date)
    page = max(1, int(params.page or 1))
    # 一页最多 100 个用户：审计页的下拉只有 15/30/50，给外部调用留一点余量即可。
    page_size = min(100, max(1, int(params.page_size or 20)))

    rows_query, count_query = build_user_summary_query(
        page=page,
        page_size=page_size,
        keyword=params.keyword,
        status=params.status,
        agent_id=params.agent_id,
        start_dt=start_dt,
        end_dt=end_dt,
        scope=params.scope,
        sort=params.sort,
    )
    total = (await db.execute(count_query)).scalar() or 0
    rows = (await db.execute(rows_query)).all()

    # `username` 为空的历史行（只有 user_id）在内层查询里 join 不上账号表，只能拿到
    # user_key。这类行在真实数据里很少，但一旦出现就会显示成「匿名」且点不进去，
    # 所以这里按「user_key == User.id」再补一次（仅当 key 是纯数字），一次 IN 查完。
    fallback_ids = _parse_positive_int_ids(
        [row.user_key for row in rows if not str(row.username or "").strip()]
    )
    fallback_by_id: Dict[str, Any] = {}
    if fallback_ids:
        from app.models.user import User
        from sqlalchemy import select as _select

        user_rows = (
            await db.execute(
                _select(
                    User.id, User.user_name, User.real_name, User.avatar_url, User.role
                ).where(User.id.in_(fallback_ids))
            )
        ).all()
        fallback_by_id = {
            str(user_id): (user_name, real_name, avatar_url, role)
            for user_id, user_name, real_name, avatar_url, role in user_rows
        }

    items: List[Any] = []
    for row in rows:
        key = str(row.user_key or "")
        username = (str(row.username).strip() or None) if row.username else None
        clean_real_name = str(row.real_name or "").strip() or None
        avatar_url = str(row.avatar_url) if row.avatar_url else None
        role = (str(row.role).strip() or None) if row.role else None

        if username is None and key in fallback_by_id:
            user_name, real_name, user_avatar_url, user_role = fallback_by_id[key]
            username = (str(user_name).strip() or None) if user_name else None
            clean_real_name = str(real_name or "").strip() or None
            avatar_url = str(user_avatar_url) if user_avatar_url else None
            role = (str(user_role).strip() or None) if user_role else None

        items.append(
            ChatUserSummaryItem(
                user_key=key,
                username=username,
                real_name=clean_real_name,
                avatar_url=avatar_url,
                role=role,
                session_count=int(row.session_count or 0),
                turn_count=int(row.turn_count or 0),
                error_count=int(row.error_count or 0),
                last_active_at=row.last_active_at,
            )
        )

    return StandardResponse(
        data=ChatUserSummaryListResponse(
            total=total, page=page, page_size=page_size, items=items
        )
    )

async def _clear_conversation_runtime_state(user_id: Any, conversation_id: Optional[str]) -> None:
    """删除或截断会话历史后同步清理 AgentState、挂起确认与断线回放日志。"""
    if user_id is None or not conversation_id:
        return
    # 运行时审批覆盖「只属于当前轮」：单独推进 epoch，前面任何清理步骤失败都不能
    # 让旧的放宽覆盖继续存活到后续轮次。
    try:
        from app.services.ai.runtime.agentscope.runtime_approval_mode import (
            runtime_approval_modes,
        )

        await runtime_approval_modes.begin_turn(user_id, conversation_id)
    except Exception as cleanup_err:
        logger.warning(
            "[ChatAPI] Failed to invalidate runtime approval mode for conversation=%s: %s",
            conversation_id,
            cleanup_err,
        )
    try:
        from app.services.ai.runtime.agentscope.confirmations import (
            pending_agentscope_confirmations,
        )
        from app.services.ai.runtime.agentscope.state_store import agent_state_store
        from app.services.ai.runtime.conversation_stream_journal import (
            conversation_stream_journal,
        )

        await agent_state_store.delete(user_id, conversation_id)
        # 截断/删除历史 ≈ 「此前一切挂起立即作废」，所以走 begin_new_turn 推进水位，
        # 而不是只调 clear_conversation：清理只认会话索引成员，索引缺成员（升级残留 /
        # SADD 失败 / 键被淘汰）时清不掉，而这张卡是**当前轮**产生的、created_at 晚于
        # 任何历史水位，门禁也兜不住——旧快照里的 agent_state 会被写回刚被截断的会话。
        await pending_agentscope_confirmations.begin_new_turn(user_id, conversation_id)
        await conversation_stream_journal.clear(user_id, conversation_id)
    except Exception as cleanup_err:
        logger.warning(
            "[ChatAPI] Failed to clear runtime state for conversation=%s: %s",
            conversation_id,
            cleanup_err,
        )


@router.delete("/history/{trace_id}",
    response_model=StandardResponse[Dict[str, bool]],
    summary="删除历史记录",
    description="删除指定的对话历史记录及关联的追踪日志。"
)
async def delete_history(
    trace_id: str,
    request: Request,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Delete a specific history record.
    """
    from app.models.audit import AgentExecutionHistory, AgentExecutionTrace
    from sqlalchemy import delete, select

    effective_user_info = user_info or (getattr(request.state, "user", None) if request else None)
    current_user_id = _require_chat_user_id(effective_user_info)

    # 1. Find Record——先按「当前用户」过滤：他人记录一律按不存在处理（404），
    #    任何角色（含 admin）都不能删除别人的历史与轨迹。
    stmt = (
        select(AgentExecutionHistory)
        .where(
            AgentExecutionHistory.trace_id == trace_id,
            AgentExecutionHistory.user_id == current_user_id,
        )
    )
    result = await db.execute(stmt)
    history = result.scalar_one_or_none()

    if not history:
        raise HTTPException(status_code=404, detail="History not found")

    # 2. Delete Traces and History
    await db.execute(delete(AgentExecutionTrace).where(AgentExecutionTrace.trace_id == trace_id))
    await db.execute(delete(AgentExecutionHistory).where(AgentExecutionHistory.trace_id == trace_id))
    
    await db.commit()

    # Redis 旁路存储的引用详情不随 DB 级联删除，需显式清理（失败只告警）
    from app.services.ai.knowledge_citation_store import knowledge_citation_store

    await knowledge_citation_store.delete_many([trace_id])

    return StandardResponse(data={"success": True})

class BatchDeleteHistoryRequest(BaseModel):
    conversation_ids: List[str] = Field(..., description="待批量删除的会话ID列表")

@router.post("/history/batch-delete",
    response_model=StandardResponse[Dict[str, bool]],
    summary="批量删除历史记录",
    description="根据一组会话 ID 批量删除对应的对话历史记录及关联的追踪日志。"
)
async def batch_delete_history(
    payload: BatchDeleteHistoryRequest,
    request: Request,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session)
):
    from app.models.audit import AgentExecutionHistory, AgentExecutionTrace
    from sqlalchemy import delete, select

    if not payload.conversation_ids:
        raise HTTPException(status_code=400, detail="conversation_ids 不能为空")

    # 1. 严格自隔离：任何角色（含 admin）都只能删除属于自己的会话，
    #    不能借 conversation_ids 删除他人的 DB 历史与 Redis 记忆。
    effective_user_info = user_info or (getattr(request.state, "user", None) if request else None)
    current_user_id = _require_chat_user_id(effective_user_info)

    # 2. 取出会话归属人；Redis key 的 user_id 必须与 DB 删除范围同源。
    stmt = (
        select(
            AgentExecutionHistory.conversation_id,
            AgentExecutionHistory.trace_id,
            AgentExecutionHistory.username,
            AgentExecutionHistory.user_id,
        )
        .where(
            AgentExecutionHistory.conversation_id.in_(payload.conversation_ids),
            AgentExecutionHistory.user_id == current_user_id,
        )
    )

    result = await db.execute(stmt)
    history_rows = result.all()
    trace_ids = [row.trace_id for row in history_rows if row.trace_id]

    # 3. 执行批量级联删除
    if trace_ids:
        await db.execute(delete(AgentExecutionTrace).where(AgentExecutionTrace.trace_id.in_(trace_ids)))

    delete_history_stmt = delete(AgentExecutionHistory).where(
        AgentExecutionHistory.conversation_id.in_(payload.conversation_ids),
        AgentExecutionHistory.user_id == current_user_id,
    )

    await db.execute(delete_history_stmt)
    
    await db.commit()

    if trace_ids:
        # trace_ids 已在上方按权限范围筛出（见 stmt 的 user_id 过滤）
        from app.services.ai.knowledge_citation_store import knowledge_citation_store

        await knowledge_citation_store.delete_many(trace_ids)

    # 数据库历史删除后同步清理会话 Redis、AgentScope 状态、挂起快照与断线回放日志。
    # 删除范围已被 user_id 收敛到当前用户，绝不能按传入的 conversation_id 去清他人状态。
    from app.services.ai.memory_service import memory_service
    for conversation_id in payload.conversation_ids:
        await memory_service.clear_history(current_user_id, conversation_id)
        await _clear_conversation_runtime_state(current_user_id, conversation_id)

    return StandardResponse(data={"success": True})


class TruncateHistoryRequest(BaseModel):
    conversation_id: str = Field(..., description="会话ID")
    keep_count: int = Field(..., ge=0, description="保留前 N 条消息数量")


@router.post(
    "/history/truncate",
    response_model=StandardResponse[Dict[str, Any]],
    summary="截断会话历史记录",
    description="当用户编辑历史消息重发时，将服务端该会话的记忆与数据库记录截断至指定条数。",
)
async def truncate_history_endpoint(
    payload: TruncateHistoryRequest,
    request: Request,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    from app.models.audit import AgentExecutionHistory, AgentExecutionTrace
    from app.services.ai.memory_service import memory_service
    from app.services.ai.runtime.session_run_lane import conversation_run_lane
    from sqlalchemy import delete, select

    user_id = _require_chat_user_id(user_info)

    # 拦截运行中的截断请求，避免后台 producer 与截断并发写入造成历史错位或状态撕裂。
    if await conversation_run_lane.is_locked(
        user_id=str(user_id),
        conversation_id=payload.conversation_id,
    ):
        raise HTTPException(
            status_code=409,
            detail="当前会话正在生成中，请先停止生成后再重发或截断历史",
        )

    # 1. 截断 Redis 记忆
    history_truncated = await memory_service.truncate_history(
        user_id=str(user_id),
        conversation_id=payload.conversation_id,
        keep_count=payload.keep_count,
    )
    if not history_truncated:
        raise HTTPException(
            status_code=503,
            detail="会话历史暂时无法同步，请稍后重试",
        )

    # 2. 基于保留消息轨迹精确同步裁剪 DB 审计历史（而非脆弱的 keep_count // 2 猜轮数）
    remaining_messages: List[Dict[str, Any]] = []
    if payload.keep_count > 0:
        try:
            remaining_messages = await memory_service.get_history(
                str(user_id),
                payload.conversation_id,
            )
        except Exception:
            remaining_messages = []

    stmt = (
        select(AgentExecutionHistory)
        .where(
            AgentExecutionHistory.conversation_id == payload.conversation_id,
            AgentExecutionHistory.user_id == user_id,
        )
        .order_by(AgentExecutionHistory.created_at.asc())
    )
    result = await db.execute(stmt)
    rows = result.scalars().all()

    to_delete = []
    if rows:
        if payload.keep_count == 0:
            to_delete = list(rows)
        elif remaining_messages:
            retained_trace_ids = {
                str(msg.get("trace_id"))
                for msg in remaining_messages
                if isinstance(msg, dict) and msg.get("trace_id")
            }
            matched_indices = [
                idx for idx, row in enumerate(rows) if row.trace_id and row.trace_id in retained_trace_ids
            ]
            if matched_indices:
                to_delete = rows[max(matched_indices) + 1 :]
            else:
                retained_user_turns = sum(
                    1
                    for msg in remaining_messages
                    if isinstance(msg, dict) and msg.get("role") == "user"
                )
                to_delete = rows[retained_user_turns:]
        else:
            keep_turns = payload.keep_count // 2
            to_delete = rows[keep_turns:]

    if to_delete:
        trace_ids = [r.trace_id for r in to_delete if r.trace_id]
        if trace_ids:
            await db.execute(
                delete(AgentExecutionTrace).where(AgentExecutionTrace.trace_id.in_(trace_ids))
            )
        del_ids = [r.id for r in to_delete]
        await db.execute(
            delete(AgentExecutionHistory).where(AgentExecutionHistory.id.in_(del_ids))
        )
        await db.commit()

        if trace_ids:
            from app.services.ai.knowledge_citation_store import knowledge_citation_store

            await knowledge_citation_store.delete_many(trace_ids)

    await _clear_conversation_runtime_state(str(user_id), payload.conversation_id)

    return StandardResponse(data={"success": True, "keep_count": payload.keep_count})

async def _build_trace_logs_response(
    *,
    trace_id: str,
    user_info: Dict[str, Any],
    db: AsyncSession,
    cross_user: bool,
):
    """执行链路查询的唯一实现；`cross_user` 仅供审计端点使用。"""
    from app.models.audit import AgentExecutionTrace, AgentExecutionHistory
    from sqlalchemy import select
    from app.schemas.agent import AgentExecutionStep, AgentExecutionHistoryResponse
    from app.services.ai.audit_payload import bound_audit_payload

    # 1. Fetch High-Level History.
    #    常规端点：只能读自己的轨迹，他人 trace_id 按「不存在」处理，既不返回步骤也不
    #    泄露该 trace 是否存在（任何角色含 admin 都一样）。
    #    审计端点：admin 跨用户读取，不做用户过滤——聊天日志审计页需要它。
    history_stmt = select(AgentExecutionHistory).where(
        AgentExecutionHistory.trace_id == trace_id
    )
    if not cross_user:
        history_stmt = history_stmt.where(
            AgentExecutionHistory.user_id == _require_chat_user_id(user_info)
        )
    history_res = await db.execute(history_stmt)
    history_item = history_res.scalar_one_or_none()
    if not history_item:
        raise HTTPException(status_code=404, detail="History not found")
    # 2. Fetch Trace Steps
    trace_stmt = select(AgentExecutionTrace).where(AgentExecutionTrace.trace_id == trace_id)
    if history_item and history_item.created_at:
        from datetime import timedelta
        start_bound = history_item.created_at - timedelta(days=1)
        end_bound = history_item.created_at + timedelta(days=1)
        trace_stmt = trace_stmt.where(
            AgentExecutionTrace.created_at >= start_bound,
            AgentExecutionTrace.created_at <= end_bound
        )

    result = await db.execute(
        trace_stmt.order_by(AgentExecutionTrace.step_number)
    )
    rows = result.scalars().all()
    
    steps = []
    for row in rows:
        steps.append(AgentExecutionStep(
            step_number=row.step_number,
            event_type=row.event_type,
            agent_name=row.agent_name,
            model=getattr(row, "model", None),
            temperature=getattr(row, "temperature", None),
            tool_name=row.tool_name,
            tool_input=bound_audit_payload(row.tool_input),
            tool_output=bound_audit_payload(row.tool_output),
            execution_time_ms=row.execution_time_ms,
            status=row.status,
            error_message=row.error_message,
            timestamp=row.created_at,
            span_id=getattr(row, "span_id", None),
            parent_span_id=getattr(row, "parent_span_id", None),
            meta_info=getattr(row, "meta_info", None),
        ))
        
    return StandardResponse(data=TraceLogResponse(
        trace_id=trace_id,
        total_steps=len(steps),
        steps=steps,
        history=AgentExecutionHistoryResponse.from_orm(history_item) if history_item else None
    ))


@router.get("/logs/{trace_id}", 
    response_model=StandardResponse[TraceLogResponse],
    summary="获取执行链路",
    description="获取单次对话的详细内部执行步骤 (Trace)。"
)
async def get_trace_logs(
    trace_id: str,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """当前用户自己的执行链路。任何角色（含 admin）都读不到他人轨迹。"""
    return await _build_trace_logs_response(
        trace_id=trace_id, user_info=user_info, db=db, cross_user=False
    )


@router.get(
    "/admin/logs/{trace_id}",
    response_model=StandardResponse[TraceLogResponse],
    summary="[审计] 获取任意用户的执行链路",
    description=(
        "聊天日志审计页专用：admin 可查看任意用户单次对话的完整执行步骤。"
        "非 admin 一律 403。聊天界面（EmbedChat）不会调用此端点。"
    ),
    dependencies=[Depends(require_admin)],
)
async def get_admin_trace_logs(
    trace_id: str,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """聊天日志审计：admin 跨用户执行链路视图（require_admin 门控）。"""
    return await _build_trace_logs_response(
        trace_id=trace_id, user_info=user_info, db=db, cross_user=True
    )

@router.post("/agents/{agent_id}/chat",
    response_model=StandardResponse[ChatCompletionResponse],
    summary="指定智能体对话",
    description="Restful 风格的快捷接口，直接与指定智能体对话。"
)
async def create_agent_chat(
    agent_id: str, 
    completion_request: ChatCompletionRequest,
    request: Request,
    # 与 create_chat_completion 保持同一套鉴权与 session 生命周期：这里只是换了个
    # RESTful 入口，鉴权强度不能跟着入口变。
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session, scope="function"),
):
    """
    RESTful endpoint for agent-specific chat.
    Overrides agent_id in request body if provided.
    """
    completion_request.agent_id = agent_id
    # create_chat_completion 是 FastAPI 路径函数，user_info/db 的默认值只是 Depends
    # 占位对象，直调时不会被解析（进函数取 user_id 就会 401）。必须由本端点声明后显式透传。
    return await create_chat_completion(
        completion_request, request, user_info=user_info, db=db
    )

@router.get("/export/data/{trace_id}",
    summary="导出查询数据",
    description="根据 Trace ID 导出最近一次工具调用的结构化数据 (CSV/Excel)。"
)
async def export_trace_data(
    trace_id: str,
    format: str = "xlsx",
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Export tool output data for a given trace.
    """
    # Permission Check: only the owner can export（任何角色都不得导出他人数据）
    from app.models.audit import AgentExecutionHistory
    from sqlalchemy import select
    current_user_id = _require_chat_user_id(user_info)
    history_stmt = (
        select(AgentExecutionHistory)
        .where(
            AgentExecutionHistory.trace_id == trace_id,
            AgentExecutionHistory.user_id == current_user_id,
        )
    )
    history_res = await db.execute(history_stmt)
    history_item = history_res.scalar_one_or_none()
    if not history_item:
        raise HTTPException(status_code=404, detail="History not found")

    data = await ExportService.get_trace_data(trace_id)
    if not data:
        raise HTTPException(status_code=404, detail="No exportable data found for this trace.")

    filename = f"export_{trace_id}"
    is_xlsx = format.lower() == "xlsx"
    if is_xlsx:
        content = ExportService.json_to_excel(data)
        ext, media_type = "xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        content = ExportService.json_to_csv(data)
        ext, media_type = "csv", "text/csv"
    out_name = f"{filename}.{ext}"

    # 导出产物落盘到用户工作区目录 {root}/{user_key}/export/，并登记到 ai_artifacts
    # （只存元信息，具体内容留在工作区），返回带鉴权 token 的 download_url。
    from pathlib import Path
    from app.services.ai.runtime.agentscope.workspace import (
        resolve_workspace_root,
        resolve_workspace_user_key,
    )
    from app.services.ai.tools.generated_file_service import register_artifact

    workspace_root = await resolve_workspace_root()
    user_key = resolve_workspace_user_key(
        user_id=history_item.user_id,
        user_name=history_item.username,
    )
    export_dir = Path(workspace_root) / user_key / "export"
    export_dir.mkdir(parents=True, exist_ok=True)
    out_path = export_dir / out_name
    if isinstance(content, bytes):
        out_path.write_bytes(content)
    else:
        out_path.write_bytes(content.encode("utf-8"))

    # owner_user_id：优先取鉴权用户 id，回退 history.user_id（register_artifact 内部会 int() 转换）
    owner_user_id = history_item.user_id
    artifact = await register_artifact(
        source_path=out_path,
        filename=out_name,
        owner_user_id=owner_user_id,
        artifact_type="export",
        conversation_id=history_item.conversation_id,
        trace_id=trace_id,
    )
    return {
        "filename": artifact.filename,
        "mime_type": media_type,
        "size": artifact.size,
        "download_url": artifact.download_url,
        "expires_at": artifact.expires_at.isoformat(),
    }


class UploadResponse(BaseModel):
    url: str = Field(..., description="文件在服务器上的绝对路径（供 AI 与鉴权预览使用）")
    filename: str = Field(..., description="原始文件名")
    size: int = Field(..., description="文件字节大小")
    ext: str = Field(..., description="文件后缀名")

@router.post("/upload",
    response_model=StandardResponse[UploadResponse],
    summary="会话附件上传",
    description="支持会话过程中附件的上传、自动清洗和安全托管（最大限制 20MB，阻断敏感危险后缀）。文件保存至本人 agent_workspaces/uploads 目录。",
)
async def upload_chat_file(
    file: UploadFile = File(...),
    user_info: Dict[str, Any] = Depends(require_api_key)
):
    """
    Upload a session attachment into the current user's private workspace uploads folder.
    """
    # 1. 20MB 大小硬上限校验
    MAX_SIZE = 20 * 1024 * 1024
    contents = await file.read(MAX_SIZE + 1)
    if len(contents) > MAX_SIZE:
        raise HTTPException(status_code=400, detail="文件大小超出 20MB 限制")
    
    # 2. 安全危险后缀拦截
    ext = os.path.splitext(file.filename or "")[1].lower()
    forbidden_exts = {".exe", ".bat", ".sh", ".cmd", ".com", ".msi", ".php", ".jsp", ".asp", ".py", ".pl"}
    if ext in forbidden_exts:
        raise HTTPException(status_code=403, detail=f"禁止上传该类型文件: {ext}")
        
    # 3. 文件名清洗：默认保留原名落盘，仅在重名时追加短后缀防冲突
    upload_dir = get_user_uploads_dir(user_info)
    if not upload_dir:
        raise HTTPException(status_code=403, detail="无法解析用户工作目录，上传失败。")
    os.makedirs(upload_dir, exist_ok=True)

    # 文件个数预算与工作空间、技能目录同一份口径（目录累计）。
    existing_files = await asyncio.to_thread(
        count_files_under, upload_dir, stop_above=MAX_FILES_PER_DIRECTORY
    )
    if existing_files + 1 > MAX_FILES_PER_DIRECTORY:
        raise HTTPException(
            status_code=413,
            detail=(
                f"附件目录文件数已达上限（{MAX_FILES_PER_DIRECTORY} 个），"
                "请先清理不再需要的附件后再上传"
            ),
        )
    
    # 落盘默认用原文件名，所以写失败必须自己清掉半成品：否则会留下一个和用户
    # 真实附件同名的 0 字节文件，后续同名上传被迫改名，AI 还可能把它当真实资料读。
    file_path: Optional[str] = None
    try:
        file_path, handle = open_upload_storage_file(upload_dir, file.filename)
        with handle as f:
            f.write(contents)
    except Exception as e:
        logger.error(f"Failed to save uploaded file: {e}")
        if file_path:
            try:
                os.remove(file_path)
            except OSError:
                pass
        raise HTTPException(status_code=500, detail="保存文件失败，请稍后重试。")
        
    return StandardResponse(data=UploadResponse(
        url=file_path,
        filename=file.filename or os.path.basename(file_path),
        size=len(contents),
        ext=ext.replace(".", "")
    ))


class ActiveConversationRequest(BaseModel):
    conversation_id: str = Field(..., description="会话 ID")


@router.get("/active", summary="获取当前活跃的会话 ID")
async def get_active_conversation(
    user_info: dict = Depends(require_api_key),
    instance_id: Optional[str] = Query(default=None, max_length=128),
):
    from app.services.ai.memory_service import memory_service
    stable_user_id = _require_chat_user_id(user_info)
    user_id: Any = int(stable_user_id) if stable_user_id.isdigit() else stable_user_id
    conv_id = await memory_service.get_active_conversation(user_id, instance_id=instance_id)
    return StandardResponse(data={"conversation_id": conv_id})


@router.post("/active", summary="设置当前活跃的会话 ID")
async def set_active_conversation(
    body: ActiveConversationRequest,
    user_info: dict = Depends(require_api_key),
    instance_id: Optional[str] = Query(default=None, max_length=128),
    db: AsyncSession = Depends(get_db_session),
):
    from app.services.ai.memory_service import memory_service
    stable_user_id = _require_chat_user_id(user_info)

    # 归属守卫：不允许把「已属于他人」的会话登记成自己的活跃会话。
    # 换用户登录后本地残留的 conversation_id 正是从这里被写进新用户身份的，
    # 不挡住就会让新用户后续的提问落进别人的会话。
    if await _conversation_blocked_for_user(db, stable_user_id, body.conversation_id):
        raise HTTPException(status_code=403, detail="该会话不属于当前用户，无法设为活跃会话")

    user_id: Any = int(stable_user_id) if stable_user_id.isdigit() else stable_user_id
    await memory_service.set_active_conversation(
        user_id,
        body.conversation_id,
        instance_id=instance_id,
    )
    return StandardResponse(data={"status": "success"})


class ConversationOwnershipResponse(BaseModel):
    owned: bool = Field(..., description="会话里是否有当前用户自己的轮次或记忆")
    foreign: bool = Field(..., description="会话里是否有其他用户的轮次（可能与 owned 同时为真）")


@router.get(
    "/conversation/{conversation_id}/ownership",
    response_model=StandardResponse[ConversationOwnershipResponse],
    summary="查询会话归属",
    description=(
        "供前端在采用某个会话 ID 之前校验归属：宿主下发或本地存储残留的会话 ID "
        "若属于他人，必须丢弃并新建会话。任何角色（含 admin）都按当前用户判定。"
    ),
)
async def get_conversation_ownership(
    conversation_id: str,
    instance_id: Optional[str] = Query(default=None, max_length=128),
    user_info: dict = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    user_id = _require_chat_user_id(user_info)
    # 两个字段是**相互独立的事实**，不是二选一：
    #   foreign 这个 cid 里有没有别人的轮次；
    #   owned   这个 cid 里有没有我自己的轮次/记忆（不含「只是被我设为活跃」）。
    # 前端据此判定「能否采用/续写」：只有 `foreign and not owned` 才拦（读侧本就按用户过滤，
    # 混杂会话拦下来只会让用户打不开自己参与过的历史——刷新后续接也会断）。
    # `instance_id` 仍接收（前端各处统一携带）但**不参与**归属判定：`owned` 不采信活跃指针，
    # 实例分桶只影响 `_conversation_belongs_to_user` 的空会话回退（读取路径仍在用）。
    foreign = await _conversation_owned_by_other_user(db, user_id, conversation_id)
    owned = await _conversation_has_own_content(db, user_id, conversation_id)
    return StandardResponse(
        data=ConversationOwnershipResponse(owned=owned, foreign=foreign)
    )


@router.get("/conversation/{conversation_id}/resource-scope", summary="获取会话资源范围")
async def get_conversation_resource_scope(
    conversation_id: str,
    user_info: dict = Depends(require_api_key),
):
    user_id = _require_chat_user_id(user_info)
    scope = await ConversationResourceService.get(user_id, conversation_id)
    return StandardResponse(data=scope)


@router.put("/conversation/{conversation_id}/resource-scope", summary="更新会话资源范围")
async def update_conversation_resource_scope(
    conversation_id: str,
    body: ConversationResourceScopeRequest,
    user_info: dict = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    user_id = _require_chat_user_id(user_info)
    normalized = await _normalize_conversation_resource_scope(db, user_info, body.model_dump())
    scope = await ConversationResourceService.replace(user_id, conversation_id, normalized)
    return StandardResponse(data=scope)


class ConversationRoutingUpdateRequest(BaseModel):
    routing_mode: str = Field(default="auto", description="auto | expert")
    expert_agent_id: Optional[str] = Field(default="", description="专家模式必填")


@router.get(
    "/conversation/{conversation_id}/routing",
    summary="获取会话级专家选择",
    description="无记录时返回 data=null，由前端回落账号默认。",
)
async def get_conversation_routing(
    conversation_id: str,
    user_info: dict = Depends(require_api_key),
):
    user_id = _require_chat_user_id(user_info)
    routing = await ConversationRoutingService.get(user_id, conversation_id)
    return StandardResponse(data=routing)


@router.put(
    "/conversation/{conversation_id}/routing",
    summary="更新会话级专家选择",
    description="专家模式会校验智能体可用性与当前用户权限，与账号级路由偏好保持一致。",
)
async def update_conversation_routing(
    conversation_id: str,
    body: ConversationRoutingUpdateRequest,
    user_info: dict = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    user_id = _require_chat_user_id(user_info)
    mode = "expert" if body.routing_mode == "expert" else "auto"
    agent_id = str(body.expert_agent_id or "").strip()

    if mode == "expert":
        if not agent_id:
            raise HTTPException(
                status_code=422,
                detail="专家模式必须选择智能体",
            )
        try:
            agent = await AgentManagerService.resolve_embed_agent_access(
                db, agent_id, user_info
            )
            active_config = await AgentManagerService.get_active_agent_config(
                db, agent_id=str(agent.id)
            )
            if not active_config:
                raise LookupError("agent_not_ready")
        except LookupError:
            raise HTTPException(
                status_code=404,
                detail="智能体不存在、已停用或尚未发布",
            ) from None
        except PermissionError:
            raise HTTPException(status_code=403, detail="无权使用该智能体") from None
        agent_id = str(agent.id)
    else:
        agent_id = ""

    routing = await ConversationRoutingService.replace(
        user_id, conversation_id, mode, agent_id
    )
    return StandardResponse(data=routing)
