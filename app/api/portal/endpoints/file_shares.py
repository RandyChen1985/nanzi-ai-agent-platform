"""工作区文件在线分享（所有者视角）。

只服务登录用户管理自己的分享：创建 / 列表 / 作废 / 切换内容模式。访客下载走免鉴权的
``/api/v1/share/file/*``（见 ``app/api/v1/endpoints/file_share.py``）。

与会话分享（``chat_shares.py``）刻意保持同构：同样的有效期入参、同样的「查不到与不是你的
一律 404」、同样的对外链接拼装方式。差别只有两处——创建时收的是**文件路径**而不是会话 ID；
多一个 ``rel_path`` 出现在响应里（工作空间要知道「这个文件被分享过」，而访客接口永远不出现它）。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_api_key
from app.core.orm import get_db_session
from app.schemas.response import StandardResponse
from app.services import conversation_share_service as conv_share
from app.services import file_share_service as share_service
from app.services.ai.conversation_identity import MissingUserIdentityError, require_user_id
from app.services.app_public_url_service import get_app_public_url

logger = logging.getLogger(__name__)

router = APIRouter()


class ExpiryPayload(BaseModel):
    """前端有效期选项：与会话分享同一份定义，直接复用 ``resolve_expires_at``。"""

    mode: Literal["preset", "custom", "permanent"] = "preset"
    preset: Optional[str] = "7d"
    value: Optional[int] = None
    unit: Optional[Literal["hour", "day"]] = None


class RenewSharePayload(BaseModel):
    """续期请求体：与创建时的 ``expiry`` 同形，服务端按当前到期时间重算。"""

    expiry: ExpiryPayload


class CreateFileSharePayload(BaseModel):
    """创建文件分享：路径按工作区语义传（绝对路径或相对工作区根均可）。

    ``artifact_id`` 是给生成类产物用的第二条入口：图片/导出件的产物落在
    ``<user_key>/generated/`` 下，但前端只拿得到 ``download_url``、没有工作区路径，
    于是把已经在工作区里的文件误判成「未落盘」。传 ID 让后端自己反查路径，
    既不必暴露服务器路径，也不用前端拼路径猜。
    """

    path: Optional[str] = Field(default=None, max_length=1024)
    artifact_id: Optional[str] = Field(default=None, max_length=64)
    access_mode: Literal["public", "secret"] = "secret"
    secret: Optional[str] = None
    expiry: ExpiryPayload = Field(default_factory=ExpiryPayload)
    watermark_enabled: bool = True
    # 内容模式：snapshot（默认，冻结指纹）/ live（跟随源文件）。用 Literal 而不是 str，
    # 让「拼错成 liver」在 422 阶段就被拦下，而不是落库成一个被归一成 snapshot 的静默默认。
    content_mode: Literal["snapshot", "live"] = "snapshot"
    # 访客页展示项：只收布尔，未知键由 service 侧的 normalize_viewer_options 丢弃；
    # 缺省 None 等价于「标准页」，与历史调用方一致。
    viewer_options: Optional[Dict[str, bool]] = None

    @model_validator(mode="after")
    def _require_one_source(self):
        """``path`` 与 ``artifact_id`` 至少给一个，否则后端只能回一句「路径为空」。"""
        if not (self.path or self.artifact_id):
            raise ValueError("path 与 artifact_id 至少提供一个")
        return self


class UpdateContentModePayload(BaseModel):
    """切换内容模式的请求体：只有模式一个字段。"""

    content_mode: Literal["snapshot", "live"]


def _current_user(user_info: Dict[str, Any]) -> tuple[str, str]:
    """取当前用户 ID 与用户名；身份不可靠时 401，不做匿名降级。"""
    try:
        user_id = require_user_id(user_info)
    except MissingUserIdentityError as exc:
        raise HTTPException(status_code=401, detail="当前用户身份无效") from exc
    username = str(user_info.get("username") or user_info.get("user_name") or "")
    return user_id, username


async def _resolve_share_base_url(request: Request) -> str:
    """解析对外基础地址：优先系统配置的公开地址，未配置时回退到本次请求的 base_url。"""
    base = await get_app_public_url()
    if not base:
        base = str(request.base_url).rstrip("/")
    return base


async def _build_share_url(share_id: str, request: Request, *, base_url: Optional[str] = None) -> str:
    """拼对外链接：列表场景可传入预解析的 ``base_url`` 避免逐行 N+1 查配置。"""
    base = base_url if base_url is not None else await _resolve_share_base_url(request)
    return f"{base}/s/{share_id}"


def _plain_secret(row: Any) -> Optional[str]:
    """回显明文密码：列表里要能反复「复制密码」；解不开（密钥轮换）返回 None 而不是 500。"""
    if not row.secret_cipher:
        return None
    return conv_share.decrypt_secret(row.secret_cipher)


def _serialize(row: Any, secret: Optional[str]) -> Dict[str, Any]:
    """行 → 响应字段；**不含绝对路径**，前端拿到的就是可展示的那几项。

    ``rel_path``（相对分享人工作区根，如 ``docs/报表.xlsx``）是**所有接口里唯一**出现
    文件路径的地方：工作空间要靠它把分享对回文件行。它**不含** ``workspace_key``——
    目录名是内部实现（``admin__1``），对本人的 UI 毫无用处，而拼出绝对路径所需的另一半
    正是它。访客接口任何响应都不会出现这个字段。

    ``viewer_options`` 下发归一后的完整 7 项（而不是原样回显）：前端据此渲染「更多设置」
    里的 chip 与摘要，不必再自带一份默认值表，也不会因为库里存了残缺 JSON 而渲染成
    「全都关着」。
    """
    raw_watermark = getattr(row, "watermark_enabled", None)
    return {
        "share_id": row.share_id,
        "rel_path": str(getattr(row, "rel_path", "") or ""),
        "file_name": row.file_name,
        "file_ext": row.file_ext or "",
        "file_size": int(row.file_size or 0),
        "mime_type": row.mime_type or "",
        "access_mode": row.access_mode,
        "watermark_enabled": True if raw_watermark is None else bool(raw_watermark),
        "source_scope": share_service.normalize_source_scope(getattr(row, "source_scope", None)),
        "team_space_id": getattr(row, "team_space_id", None),
        "share_kind": share_service.normalize_share_kind(getattr(row, "share_kind", None)),
        "content_mode": share_service.normalize_content_mode(getattr(row, "content_mode", None)),
        "viewer_options": share_service.normalize_viewer_options(
            getattr(row, "viewer_options", None)
        ),
        "secret": secret,
        "status": conv_share.derive_share_status(row),
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "revoked_at": row.revoked_at.isoformat() if row.revoked_at else None,
        "view_count": int(getattr(row, "view_count", 0) or 0),
        "last_viewed_at": (
            row.last_viewed_at.isoformat() if getattr(row, "last_viewed_at", None) else None
        ),
        "download_count": int(row.download_count or 0),
        "last_downloaded_at": (
            row.last_downloaded_at.isoformat() if row.last_downloaded_at else None
        ),
    }


@router.post("", response_model=StandardResponse[Dict[str, Any]], summary="创建文件分享")
async def create_share(
    payload: CreateFileSharePayload,
    request: Request,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    _current_user(user_info)  # 身份不可靠时直接 401
    try:
        row = await share_service.create_share(
            db,
            user_info=user_info,
            raw_path=payload.path,
            artifact_id=payload.artifact_id,
            access_mode=payload.access_mode,
            secret=payload.secret,
            expiry=payload.expiry.model_dump(),
            watermark_enabled=payload.watermark_enabled,
            content_mode=payload.content_mode,
            viewer_options=payload.viewer_options,
        )
    except share_service.FileShareTargetError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        # resolve_expires_at 的自定义区间校验走这里
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    data = _serialize(row, _plain_secret(row))
    # 明文只在创建响应里出现一次：前端「复制分享信息」用它，之后只回显解密结果
    data["secret"] = row.__dict__.get("plaintext_secret") or data.get("secret")
    data["url"] = await _build_share_url(row.share_id, request)
    return StandardResponse(data=data)


@router.get("", response_model=StandardResponse[Dict[str, Any]], summary="我分享的文件链接")
async def list_shares(
    request: Request,
    include_revoked: bool = False,
    rel_path: Optional[str] = Query(
        default=None,
        max_length=1024,
        description="只返回该文件的链接（相对我的工作区根，如 docs/报表.xlsx）",
    ),
    source_scope: Optional[Literal["personal", "team"]] = None,
    team_space_id: Optional[str] = None,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """我分享出去的文件链接；给 ``rel_path`` 时只取这个文件的（分享弹窗列表态用）。

    每行附带 ``source_changed`` / ``source_missing``：列表上要能直接看出「这条链接背后的
    文件已经改过了 / 已经不在了」。这两个标记只是提示，真正的拦截在访客侧。
    """
    user_id, _username = _current_user(user_info)
    try:
        rows = await share_service.list_shares(
            db,
            user_id=user_id,
            include_revoked=include_revoked,
            rel_path=rel_path,
            source_scope=source_scope,
            team_space_id=team_space_id,
        )
    except share_service.FileShareTargetError as exc:
        # 只可能是 rel_path 不合法（含 .. / 绝对路径 / 空段）——回 400 而不是「查不到」，
        # 否则前端拼错路径只会看到空列表，排查时无从下手
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    states = await share_service.mark_source_state(db, rows)
    base_url = await _resolve_share_base_url(request)
    items: List[Dict[str, Any]] = []
    for row in rows:
        item = _serialize(row, _plain_secret(row))
        item["url"] = await _build_share_url(row.share_id, request, base_url=base_url)
        state = states.get(str(row.share_id)) or {}
        item["source_changed"] = bool(state.get("source_changed"))
        item["source_missing"] = bool(state.get("source_missing"))
        items.append(item)
    return StandardResponse(data={"total": len(items), "items": items})


@router.post(
    "/{share_id}/content-mode",
    response_model=StandardResponse[Dict[str, Any]],
    summary="切换分享的内容模式",
)
async def update_content_mode(
    share_id: str,
    payload: UpdateContentModePayload,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """在「快照 / 实时跟随」之间切换；快照落后时这是最省事的修法，不必重发链接。

    404 与 409 要分清楚，否则前端给不出可行动的提示：

    - **404**：链接不存在，或不是本人的（两者同一响应，不暴露存在性）；
    - **409**：链接是本人的，但切回快照时源文件已经不在了——「以此刻内容重新冻结」这件事
      做不到。此时模式**不变**（仍是 live），用户可以先把文件放回去再切。
    """
    user_id, _username = _current_user(user_info)
    try:
        row = await share_service.update_content_mode(
            db, user_id=user_id, share_id=share_id, content_mode=payload.content_mode
        )
    except share_service.FileShareNotFoundError as exc:
        raise HTTPException(status_code=404, detail="分享不存在") from exc
    except share_service.FileShareTargetError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except share_service.FileShareConflictError as exc:
        # 分享已失效 / 文件过大无法重新冻结：都是「当前状态不允许这么做」，同回 409
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return StandardResponse(data=_serialize(row, _plain_secret(row)))


@router.post("/{share_id}/revoke", response_model=StandardResponse[Dict[str, Any]], summary="作废分享")
async def revoke_share(
    share_id: str,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    user_id, _username = _current_user(user_info)
    ok = await share_service.revoke_share(db, user_id=user_id, share_id=share_id)
    if not ok:
        # 非本人与不存在同样 404：不能让人拿 share_id 试探归属
        raise HTTPException(status_code=404, detail="分享不存在")
    return StandardResponse(data={"revoked": True})


@router.post(
    "/{share_id}/renew",
    response_model=StandardResponse[Dict[str, Any]],
    summary="续期文件分享",
)
async def renew_share(
    share_id: str,
    payload: RenewSharePayload,
    request: Request,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """延长我的某条文件分享：链接、密码与内容模式都不变，只更新到期时间。

    404 = 不存在或非本人；409 = 已作废 / 原本永久；400 = 有效期参数非法。
    已过期但未作废的链接可以续，续期后立即恢复访客访问。
    """
    user_id, _username = _current_user(user_info)
    try:
        row = await share_service.renew_share(
            db,
            user_id=user_id,
            share_id=share_id,
            expiry=payload.expiry.model_dump(),
        )
    except share_service.FileShareNotFoundError as exc:
        raise HTTPException(status_code=404, detail="分享不存在") from exc
    except share_service.FileShareConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    data = _serialize(row, _plain_secret(row))
    data["url"] = await _build_share_url(row.share_id, request)
    return StandardResponse(data=data)
