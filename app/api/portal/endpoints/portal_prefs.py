"""
数据门户个人偏好接口（Portal Preferences）

存储用户置顶的数据门户卡片 ID 列表到 Redis。
Key: agent:portal_prefs:{user_id}
Value: JSON 字符串，结构为 { "pinned_group_ids": ["id1", "id2"] }
"""
import json
import logging
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel, Field, field_validator

from app.core.avatar_assets import (
    ALLOWED_AVATAR_TYPES,
    BRANDING_AVATARS_DIR,
    BRANDING_AVATARS_URL,
    MAX_AVATAR_BYTES,
    resolve_avatar_extension,
    save_avatar_file,
)
from app.core.dependencies import require_api_key
from app.core.orm import get_db_session
from app.core.redis import get_redis
from app.services.ai.agent_manager import AgentManagerService
from app.services.ui_mode_policy import (
    UI_MODES,
    UiModePolicy,
    clamp_mode,
    effective_policy,
)

logger = logging.getLogger(__name__)

router = APIRouter()

MAX_PINNED_GROUPS = 50  # 最多允许置顶的卡片数，防止滥用
MAX_PINNED_CONVERSATIONS = 20  # 最多允许置顶的会话数，防止置顶区挤掉整个列表
MAX_CARD_ORDER = 200   # 最多记录排序的卡片数
MAX_QUESTION_CLICKS = 500  # 最多记录的问题点击 key 数
GLOBAL_AGENT_AVATAR_KEY = "agent:branding:default_agent_avatar"
# 给用户看的模式名称：403 的 detail 直接展示在前端 toast 里
UI_MODE_LABELS = {"user": "用户模式", "pro": "专业模式"}
# 登录页视觉风格白名单与默认值：经典原版 + 8 套科技风；未设置偏好时用经典
LOGIN_THEMES = ("classic", "f1", "f2", "f3", "f4", "g", "h", "i", "j")
DEFAULT_LOGIN_THEME = "classic"


def _redis_key(user_id: int) -> str:
    return f"agent:portal_prefs:{user_id}"


def _decode_redis_text(raw: Any) -> str:
    """Redis 文本值统一解码（None 归一为空串）。"""
    if raw is None:
        return ""
    return raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)


class PinnedConversation(BaseModel):
    """置顶会话的快照。

    只存 ID 不够：历史侧栏首屏只加载 20 条会话，置顶的会话很可能不在当前分页里，
    刷新后就没有数据可渲染，表现为「置顶凭空消失」。快照让置顶区在任何分页窗口下
    都能稳定展示；会话重新出现在列表时前端会用最新数据覆盖这些字段。
    """

    conversation_id: str
    title: str = ""
    created_at: str = ""
    agent_name: str = ""
    turn_count: int = 0


class PortalPrefs(BaseModel):
    pinned_group_ids: List[str] = Field(default_factory=list, description="已置顶的数据门户卡片 ID 列表，保持插入顺序")
    card_order: List[str] = Field(default_factory=list, description="拖拽自定义排序的卡片 ID 全量列表")
    expanded_group_ids: List[str] = Field(default_factory=list, description="已展开相关数据面板的卡片 ID 列表")
    question_clicks: Dict[str, int] = Field(default_factory=dict, description="本地问题点击次数备份（query → count），用于跨 session 保留常问数据")
    pinned_kb_dataset_ids: List[str] = Field(default_factory=list, description="已置顶的知识库数据集 ID 列表")
    pinned_conversations: List[PinnedConversation] = Field(default_factory=list, description="已置顶的会话快照列表，首位为最近置顶")
    markdown_theme: str = Field(default="", description="用户自定义的 AI 消息排版样式偏好")
    # 空字符串 = 用户从未选过，读取时按角色给默认值（管理员 pro / 其他 user）。
    # 不用 Literal 是为了兼容历史 JSON 里可能出现的空值。
    ui_mode: str = Field(default="", description="界面模式：user（用户模式）/ pro（专业模式）")
    # 登录页视觉风格偏好：存 Redis 供跨设备同步，未设置或历史脏值读取时回落默认 classic。
    login_theme: str = Field(default=DEFAULT_LOGIN_THEME, description="登录页视觉风格：classic/f1/f2/f3/f4/g/h/i/j，默认 classic")

    @field_validator("login_theme", mode="before")
    @classmethod
    def _coerce_login_theme(cls, value: Any) -> str:
        # 容忍 Redis 历史数据里的 null / 大小写 / 脏值，防止整份偏好 JSON 解析失败
        return _resolve_login_theme(value)
    # 空字符串 = 从未忽略过任何版本。存归一化后的三段（1.0.24），
    # 上游出现更大的 tag 时自然失配，「忽略此版本」就自动失效——不是永久静音。
    ignored_update_version: str = Field(default="", description="用户已忽略提示的版本号（三段，如 1.0.24）")
    agent_avatar: str = Field(default="", description="[历史保留] 旧版个人头像偏好；读取时一律以全局键 agent:branding:default_agent_avatar 为准，写入时恒为空")
    routing_mode: Literal["auto", "expert"] = Field(default="auto", description="Embed 路由模式")
    expert_agent_id: str = Field(default="", description="Embed 默认智能体 ID")
    routing_configured: bool = Field(default=False, description="用户是否明确设置过 Embed 路由模式")
    history_sidebar_open: bool = Field(default=False, description="会话历史侧栏是否展开（账号级，跨设备）")
    left_sidebar_collapsed: bool = Field(default=False, description="左侧主导航是否折叠（账号级，跨设备）")
    embed_tour_version: int = Field(default=0, description="EmbedChat 功能引导的内容版本；文案改版时 +1，旧版本视为未完成")
    embed_tour_step: int = Field(default=0, description="引导进行到第几步（0 基，10 表示已完成）")
    embed_tour_completed_at: str = Field(default="", description="引导完成时间（ISO 8601），空表示未完成")
    embed_tour_skipped_at: str = Field(default="", description="引导跳过时间（ISO 8601）。跳过 = 用户明确表示不想看，与「看完」同等对待，否则每次进入都会从上次停的位置继续弹")


class PortalPrefsUpdate(BaseModel):
    pinned_group_ids: List[str] = Field(default_factory=list)
    card_order: List[str] = Field(default_factory=list)
    expanded_group_ids: List[str] = Field(default_factory=list)
    question_clicks: Dict[str, int] = Field(default_factory=dict)
    pinned_kb_dataset_ids: List[str] = Field(default_factory=list)
    # None = 本次请求不改置顶。数据门户等旧调用方全量回写时不带该字段，
    # 若按默认空列表处理会把用户的置顶静默清空。
    pinned_conversations: Optional[List[PinnedConversation]] = None
    markdown_theme: Optional[str] = None
    # None = 本次请求不改侧栏开关；旧页面全量回写时不带该字段，不能把用户的
    # 账号级展开偏好重置为默认关闭。
    history_sidebar_open: Optional[bool] = None
    # 左侧主导航折叠状态同理：旧页面全量回写时不带该字段，必须保留账号现值。
    left_sidebar_collapsed: Optional[bool] = None
    # 注意：agent_avatar 已从全量偏好入口移除。AI 助手头像是全局权威资产，
    # 只允许通过专用的 PUT /agent-avatar 端点写入全局键；全量偏好 PUT 曾经
    # 会被旧页面的陈旧副本携带回写，是"旧头像倒灌覆盖"的入口之一，故彻底拔除。


class PinnedConversationsUpdate(BaseModel):
    conversations: List[PinnedConversation] = Field(default_factory=list)


class RoutingPreferenceUpdate(BaseModel):
    routing_mode: Literal["auto", "expert"] = "auto"
    expert_agent_id: str = ""


class UiModeUpdate(BaseModel):
    """界面模式（用户模式 / 专业模式）。

    单独一个端点而不是走全量 PUT：全量 PUT 会用请求体里的空列表覆盖
    pinned_group_ids / card_order 等字段，只想切个模式就会清掉用户的置顶。
    """

    ui_mode: Literal["user", "pro"]


class LoginThemeUpdate(BaseModel):
    """登录页视觉风格（经典默认 + 8 套科技风）。

    走专用端点而非全量 PUT，避免旧页面回写覆盖其他偏好字段。
    """

    login_theme: Literal["classic", "f1", "f2", "f3", "f4", "g", "h", "i", "j"]

    @field_validator("login_theme", mode="before")
    @classmethod
    def _normalize_input_theme(cls, value: Any) -> Any:
        return value.strip().lower() if isinstance(value, str) else value


class EmbedTourUpdate(BaseModel):
    """功能引导进度（账号级，跨设备）。

    存「版本 + 步数 + 完成时间 + 跳过时间」：版本用于文案改版后重播，
    步数用于断点续播，完成时间用于设置页展示「上次完成」，跳过时间用于
    「跳过之后别再自动弹」。
    """

    version: int = Field(default=0, ge=0, le=999, description="引导内容版本，与前端 TOUR_VERSION 对齐")
    step: int = Field(default=0, ge=0, le=10, description="进行到第几步（0 基，10 = 已完成）")
    skipped_at: str = Field(default="", description="跳过时间；有值即不再自动播放")
    completed_at: str = Field(default="", description="完成时间（ISO 8601），空表示未完成")

    @field_validator("completed_at", "skipped_at")
    @classmethod
    def _trim_timestamp(cls, value: str) -> str:
        # 只做长度兜底：正常值是 ISO 字符串，超长输入不应写进 Redis。
        return (value or "").strip()[:40]


class HistorySidebarPreferenceUpdate(BaseModel):
    open: bool


class LeftSidebarPreferenceUpdate(BaseModel):
    collapsed: bool


def _resolve_ui_mode(value: Any, role: Any, blocked: Any = None) -> str:
    """界面模式兜底 + 夹逼：用户没选过时按角色给默认值。

    管理员默认专业模式（要用完整菜单做配置），其他账号默认用户模式。
    只认 user / pro 两个值，脏数据一律回落默认，避免前端拿到未知值。
    ``blocked`` 是角色级黑名单：偏好被禁时自动落到剩下的那一种。
    """
    return clamp_mode(value, blocked or (), role)


def _resolve_login_theme(value: Any) -> str:
    """登录页风格兜底：只认白名单主题，空值或脏数据一律回落默认 classic。"""
    normalized = str(value or "").strip().lower()
    return normalized if normalized in LOGIN_THEMES else DEFAULT_LOGIN_THEME


async def _load_ui_mode_policy(
    db: Optional[AsyncSession], user_info: Dict[str, Any]
) -> UiModePolicy:
    """解析当前账号生效的界面模式策略。

    读失败一律降级为「都不禁用」：黑名单读不到时把人锁成单模式，比放宽更糟。
    """
    if db is None:
        return UiModePolicy()
    try:
        return await effective_policy(db, int(user_info["user_id"]))
    except Exception as e:  # noqa: BLE001 - 偏好接口不能因为策略解析失败而 5xx
        logger.warning("Failed to resolve ui mode policy: %s", e)
        return UiModePolicy()


def _ui_mode_fields(policy: UiModePolicy) -> Dict[str, Any]:
    """一起下发给前端：被禁的模式、还可用的模式、是谁禁的。"""
    return {
        "blocked_ui_modes": [mode for mode in UI_MODES if mode in policy.blocked],
        "ui_mode_allowed": [mode for mode in UI_MODES if mode not in policy.blocked],
        "ui_mode_blocked_by": policy.blocked_by,
    }


def _parse_portal_prefs(raw: Any) -> PortalPrefs:
    decoded = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
    parsed = json.loads(decoded)
    if not isinstance(parsed, dict):
        raise ValueError("portal prefs must be an object")
    # 兼容新增标记前已经保存过的路由配置：存在路由字段即视为用户配置过。
    if "routing_configured" not in parsed:
        parsed["routing_configured"] = (
            "routing_mode" in parsed or "expert_agent_id" in parsed
        )
    return PortalPrefs.model_validate(parsed)


def _normalize_pinned_conversations(
    items: List[PinnedConversation],
) -> List[PinnedConversation]:
    """清洗置顶会话：丢弃空 ID、按 ID 去重（保留首次出现）、截断字段、限制条数。

    列表顺序就是置顶顺序（首位为最近置顶），因此去重必须保留首次出现，
    不能用 dict 反复赋值把顺序弄乱。
    """

    seen: set = set()
    normalized: List[PinnedConversation] = []
    for item in items or []:
        cid = (item.conversation_id or "").strip()
        if not cid or cid in seen:
            continue
        seen.add(cid)
        try:
            turn_count = max(0, int(item.turn_count or 0))
        except (TypeError, ValueError):
            turn_count = 0
        normalized.append(
            PinnedConversation(
                conversation_id=cid,
                title=(item.title or "").strip()[:200],
                created_at=(item.created_at or "").strip()[:40],
                agent_name=(item.agent_name or "").strip()[:100],
                turn_count=turn_count,
            )
        )
        if len(normalized) >= MAX_PINNED_CONVERSATIONS:
            break
    return normalized


@router.get(
    "",
    response_model=Dict[str, Any],
    summary="获取当前用户的数据门户偏好设置",
)
async def get_portal_prefs(
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    # 角色级黑名单先算出来：下面三条返回路径（Redis 不可用 / 读失败 / 正常）
    # 都必须带上，否则前端会按「两种都能用」渲染，用户点进去才发现被禁。
    policy = await _load_ui_mode_policy(db, user_info)
    mode_fields = _ui_mode_fields(policy)

    redis = await get_redis()
    if not redis:
        fallback = PortalPrefs().model_dump()
        fallback["ui_mode"] = _resolve_ui_mode("", user_info.get("role"), policy.blocked)
        fallback.update(mode_fields)
        return {"code": 0, "data": fallback}

    user_id = int(user_info["user_id"])
    key = _redis_key(user_id)
    try:
        raw = await redis.get(key)
    except Exception as e:
        logger.error("Failed to get portal prefs from Redis: %s", e)
        fallback = PortalPrefs().model_dump()
        fallback["ui_mode"] = _resolve_ui_mode("", user_info.get("role"), policy.blocked)
        fallback.update(mode_fields)
        return {"code": 0, "data": fallback}

    prefs = PortalPrefs()
    if raw:
        try:
            decoded = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
            prefs = _parse_portal_prefs(decoded)
        except Exception as e:
            logger.warning("Failed to parse portal prefs JSON: %s", e)

    data = prefs.model_dump()
    # 用户没选过界面模式时按角色给默认值，再按角色黑名单夹逼：
    # 前端拿到的一定是「当前确实可用的那一模式」，不需要再自己判断角色与黑名单。
    data["ui_mode"] = _resolve_ui_mode(prefs.ui_mode, user_info.get("role"), policy.blocked)
    data["login_theme"] = _resolve_login_theme(prefs.login_theme)
    data.update(mode_fields)
    try:
        # 全局键是 AI 头像的唯一权威源：命中则以它为准，未配置则强制置空为默认形象，
        # 杜绝用户个人偏好里的历史头像（或旧页面写回的陈旧副本）倒灌。
        data["agent_avatar"] = _decode_redis_text(await redis.get(GLOBAL_AGENT_AVATAR_KEY))
    except Exception as e:
        logger.warning("Failed to get global agent avatar from Redis: %s", e)
        data["agent_avatar"] = ""

    return {"code": 0, "data": data}


@router.put(
    "",
    response_model=Dict[str, Any],
    summary="保存当前用户的数据门户偏好设置",
)
async def update_portal_prefs(
    body: PortalPrefsUpdate,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    redis = await get_redis()
    if not redis:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Redis 服务不可用",
        )

    user_id = int(user_info["user_id"])
    key = _redis_key(user_id)

    existing = PortalPrefs()
    try:
        raw = await redis.get(key)
        if raw:
            existing = _parse_portal_prefs(raw)
    except Exception as e:
        logger.warning("Failed to read existing portal prefs before update: %s", e)

    # --- 清理 pinned_group_ids ---
    seen: set = set()
    deduped_pins: List[str] = []
    for gid in body.pinned_group_ids:
        gid = gid.strip()
        if gid and gid not in seen:
            seen.add(gid)
            deduped_pins.append(gid)
            if len(deduped_pins) >= MAX_PINNED_GROUPS:
                break

    # --- 清理 card_order ---
    seen2: set = set()
    deduped_order: List[str] = []
    for gid in body.card_order:
        gid = gid.strip()
        if gid and gid not in seen2:
            seen2.add(gid)
            deduped_order.append(gid)
            if len(deduped_order) >= MAX_CARD_ORDER:
                break

    # --- 清理 expanded_group_ids ---
    deduped_expanded = list(dict.fromkeys(
        gid.strip() for gid in body.expanded_group_ids if gid.strip()
    ))

    # --- 清理 pinned_kb_dataset_ids ---
    deduped_kb_pins = list(dict.fromkeys(
        kid.strip() for kid in body.pinned_kb_dataset_ids if kid.strip()
    ))

    # --- 清理 question_clicks：只保留正整数，限制 key 数量 ---
    clean_clicks: Dict[str, int] = {}
    for q, cnt in body.question_clicks.items():
        q = q.strip()
        if q and isinstance(cnt, int) and cnt > 0:
            clean_clicks[q] = cnt
            if len(clean_clicks) >= MAX_QUESTION_CLICKS:
                break

    prefs = PortalPrefs(
        pinned_group_ids=deduped_pins,
        card_order=deduped_order,
        expanded_group_ids=deduped_expanded,
        question_clicks=clean_clicks,
        pinned_kb_dataset_ids=deduped_kb_pins,
        markdown_theme=(
            body.markdown_theme.strip()
            if body.markdown_theme is not None
            else existing.markdown_theme
        ),
        agent_avatar=(
            # 全量偏好不再接受头像字段；个人偏好中的历史残留一并清空，
            # 避免它在全局键被重置后死灰复燃（读取时也始终以全局键为准）。
            ""
        ),
        # 路由偏好只允许通过 /routing 更新，并在该接口完成智能体权限校验。
        routing_mode=existing.routing_mode,
        expert_agent_id=existing.expert_agent_id if existing.routing_mode == "expert" else "",
        routing_configured=existing.routing_configured,
        # 置顶会话：仅在请求显式携带时替换。数据门户等旧调用方全量回写时
        # 不带该字段（None），必须原样保留，否则会静默清空用户置顶。
        pinned_conversations=(
            existing.pinned_conversations
            if body.pinned_conversations is None
            else _normalize_pinned_conversations(body.pinned_conversations)
        ),
        # 侧栏开关同样只在显式携带时替换，旧调用方全量回写时保留账号现值。
        history_sidebar_open=(
            existing.history_sidebar_open
            if body.history_sidebar_open is None
            else body.history_sidebar_open
        ),
        left_sidebar_collapsed=(
            existing.left_sidebar_collapsed
            if body.left_sidebar_collapsed is None
            else body.left_sidebar_collapsed
        ),
        # 引导状态只允许通过 /embed-tour 写入；旧页面全量回写必须保留现值，
        # 否则会把「已看完」冲回未完成，用户下次进来又被播一遍。
        embed_tour_version=existing.embed_tour_version,
        embed_tour_step=existing.embed_tour_step,
        embed_tour_completed_at=existing.embed_tour_completed_at,
        embed_tour_skipped_at=existing.embed_tour_skipped_at,
        # 界面模式只允许通过 /ui-mode 更新；旧页面全量回写必须保留现值，
        # 否则用户切好的模式会被一次无关的偏好保存冲回默认。
        ui_mode=existing.ui_mode,
        # 登录页风格只允许通过 /login-theme 更新；旧页面全量回写必须保留现值。
        login_theme=_resolve_login_theme(existing.login_theme),
    )

    try:
        # 不设置 TTL，长期保留用户偏好
        await redis.set(key, prefs.model_dump_json())
    except Exception as e:
        logger.error("Failed to save portal prefs to Redis: %s", e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="保存偏好设置失败",
        )

    return {"code": 0, "data": prefs.model_dump(), "message": "偏好已保存"}


@router.put(
    "/pinned-conversations",
    response_model=Dict[str, Any],
    summary="更新当前用户的会话置顶列表",
)
async def update_pinned_conversations(
    body: PinnedConversationsUpdate,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    """只替换置顶字段。

    走专用端点而不是全量 PUT：后者需要先读全量、再整体回写，任何一份陈旧副本
    都会把其它偏好（数据门户卡片、知识库置顶、排版样式）覆盖回旧值。
    """

    redis = await get_redis()
    if not redis:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Redis 服务不可用",
        )

    user_id = int(user_info["user_id"])
    key = _redis_key(user_id)
    prefs = PortalPrefs()
    try:
        raw = await redis.get(key)
        if raw:
            prefs = _parse_portal_prefs(raw)
    except Exception as e:
        logger.warning("Failed to read existing portal prefs before pin update: %s", e)

    prefs.pinned_conversations = _normalize_pinned_conversations(body.conversations)

    try:
        # 与全量偏好一致：不设 TTL，长期保留
        await redis.set(key, prefs.model_dump_json())
    except Exception as e:
        logger.error("Failed to save pinned conversations to Redis: %s", e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="保存置顶失败",
        ) from e

    return {
        "code": 0,
        "data": {
            "pinned_conversations": [
                item.model_dump() for item in prefs.pinned_conversations
            ]
        },
        "message": "置顶已保存",
    }


@router.put(
    "/embed-tour",
    response_model=Dict[str, Any],
    summary="更新当前用户的 EmbedChat 功能引导进度",
)
async def update_embed_tour(
    body: EmbedTourUpdate,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    """只替换引导三字段。

    引导进度是账号级 UI 状态，存 Redis 才能跨设备；走专用端点避免全量偏好
    的陈旧副本把「已看完」覆盖回未完成。
    """

    redis = await get_redis()
    if not redis:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Redis 服务不可用",
        )

    user_id = int(user_info["user_id"])
    key = _redis_key(user_id)
    prefs = PortalPrefs()
    try:
        raw = await redis.get(key)
        if raw:
            prefs = _parse_portal_prefs(raw)
    except Exception as e:
        logger.warning("Failed to read existing portal prefs before tour update: %s", e)

    prefs.embed_tour_version = int(body.version)
    prefs.embed_tour_step = int(body.step)
    prefs.embed_tour_completed_at = body.completed_at
    prefs.embed_tour_skipped_at = body.skipped_at

    try:
        # 与全量偏好一致：不设 TTL，长期保留
        await redis.set(key, prefs.model_dump_json())
    except Exception as e:
        logger.error("Failed to save embed tour state to Redis: %s", e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="保存引导进度失败",
        ) from e

    return {
        "code": 0,
        "data": {
            "embed_tour_version": prefs.embed_tour_version,
            "embed_tour_step": prefs.embed_tour_step,
            "embed_tour_completed_at": prefs.embed_tour_completed_at,
            "embed_tour_skipped_at": prefs.embed_tour_skipped_at,
        },
        "message": "引导进度已保存",
    }


@router.put(
    "/history-sidebar",
    response_model=Dict[str, Any],
    summary="更新当前用户的会话历史侧栏展开偏好",
)
async def update_history_sidebar_preference(
    body: HistorySidebarPreferenceUpdate,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    """只替换侧栏开关。

    侧栏开关是账号级 UI 偏好，存 Redis 以支持跨设备；走专用端点避免全量偏好
    的陈旧副本把其他字段覆盖回旧值。
    """

    redis = await get_redis()
    if not redis:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Redis 服务不可用",
        )

    user_id = int(user_info["user_id"])
    key = _redis_key(user_id)
    prefs = PortalPrefs()
    try:
        raw = await redis.get(key)
        if raw:
            prefs = _parse_portal_prefs(raw)
    except Exception as e:
        logger.warning(
            "Failed to read existing portal prefs before history sidebar update: %s",
            e,
        )

    prefs.history_sidebar_open = bool(body.open)

    try:
        # 与全量偏好一致：不设 TTL，长期保留
        await redis.set(key, prefs.model_dump_json())
    except Exception as e:
        logger.error("Failed to save history sidebar preference to Redis: %s", e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="保存侧栏偏好失败",
        ) from e

    return {
        "code": 0,
        "data": {"history_sidebar_open": prefs.history_sidebar_open},
        "message": "侧栏偏好已保存",
    }


@router.put(
    "/left-sidebar",
    response_model=Dict[str, Any],
    summary="更新当前用户的左侧主导航折叠偏好",
)
async def update_left_sidebar_preference(
    body: LeftSidebarPreferenceUpdate,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    """只替换左侧主导航折叠状态。

    与历史侧栏一样是账号级 UI 偏好，存 Redis 以支持跨设备；走专用端点避免
    全量偏好写回时覆盖其它字段。
    """

    redis = await get_redis()
    if not redis:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Redis 服务不可用",
        )

    user_id = int(user_info["user_id"])
    key = _redis_key(user_id)
    prefs = PortalPrefs()
    try:
        raw = await redis.get(key)
        if raw:
            prefs = _parse_portal_prefs(raw)
    except Exception as e:
        logger.warning(
            "Failed to read existing portal prefs before left sidebar update: %s",
            e,
        )

    prefs.left_sidebar_collapsed = bool(body.collapsed)

    try:
        # 与全量偏好一致：不设 TTL，长期保留
        await redis.set(key, prefs.model_dump_json())
    except Exception as e:
        logger.error("Failed to save left sidebar preference to Redis: %s", e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="保存左侧导航偏好失败",
        ) from e

    return {
        "code": 0,
        "data": {"left_sidebar_collapsed": prefs.left_sidebar_collapsed},
        "message": "左侧导航偏好已保存",
    }


@router.put(
    "/routing",
    response_model=Dict[str, Any],
    summary="更新当前用户的 Embed 智能体路由偏好",
)
async def update_routing_prefs(
    body: RoutingPreferenceUpdate,
    session: AsyncSession = Depends(get_db_session),
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    routing_mode = body.routing_mode
    expert_agent_id = body.expert_agent_id.strip()

    if routing_mode == "expert" and not expert_agent_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="默认智能体模式必须选择智能体",
        )

    if routing_mode == "expert":
        try:
            agent = await AgentManagerService.resolve_embed_agent_access(
                session,
                expert_agent_id,
                user_info,
            )
            active_config = await AgentManagerService.get_active_agent_config(
                session,
                agent_id=str(agent.id),
            )
            if not active_config:
                raise LookupError("agent_not_ready")
        except LookupError:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="智能体不存在、已停用或尚未发布",
            ) from None
        except PermissionError:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="无权使用该智能体",
            ) from None

    redis = await get_redis()
    if not redis:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Redis 服务不可用",
        )

    user_id = int(user_info["user_id"])
    key = _redis_key(user_id)
    prefs = PortalPrefs()
    try:
        raw = await redis.get(key)
        if raw:
            prefs = _parse_portal_prefs(raw)
    except Exception as e:
        logger.warning("Failed to read existing portal prefs before routing update: %s", e)

    prefs.routing_mode = routing_mode
    prefs.expert_agent_id = expert_agent_id if routing_mode == "expert" else ""
    prefs.routing_configured = True

    try:
        await redis.set(key, prefs.model_dump_json())
    except Exception as e:
        logger.error("Failed to save routing prefs to Redis: %s", e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="保存路由偏好失败",
        ) from e

    return {
        "code": 0,
        "data": {
            "routing_mode": prefs.routing_mode,
            "expert_agent_id": prefs.expert_agent_id,
        },
        "message": "路由偏好已保存",
    }


@router.put(
    "/ui-mode",
    response_model=Dict[str, Any],
    summary="更新当前用户的界面模式（用户模式 / 专业模式）",
)
async def update_ui_mode(
    body: UiModeUpdate,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """只改 ui_mode，其余偏好原样保留。

    这里必须做模式黑名单校验（这是本接口唯一需要「权限」的地方）：
    只看 menu:* 权限的话，被角色禁用专业模式的账号直接 PUT 一次就能绕过去。
    但校验的也只是「形态」——页面能看什么仍由各自的 menu:* 决定。
    """
    policy = await _load_ui_mode_policy(db, user_info)
    if body.ui_mode in policy.blocked:
        label = UI_MODE_LABELS.get(body.ui_mode, body.ui_mode)
        source = (
            f"角色「{policy.blocked_by[0]}」"
            if policy.blocked_by
            else "管理员配置"
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"当前账号已被{source}禁用{label}，无法切换到该模式",
        )

    redis = await get_redis()
    if not redis:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Redis 服务不可用",
        )

    user_id = int(user_info["user_id"])
    key = _redis_key(user_id)
    prefs = PortalPrefs()
    try:
        raw = await redis.get(key)
        if raw:
            prefs = _parse_portal_prefs(raw)
    except Exception as e:
        logger.warning("Failed to read existing portal prefs before ui mode update: %s", e)

    prefs.ui_mode = body.ui_mode

    try:
        await redis.set(key, prefs.model_dump_json())
    except Exception as e:
        logger.error("Failed to save ui mode to Redis: %s", e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="保存界面模式失败",
        ) from e

    return {
        "code": 0,
        "data": {"ui_mode": prefs.ui_mode},
        "message": "界面模式已保存",
    }


@router.put(
    "/login-theme",
    response_model=Dict[str, Any],
    summary="更新当前用户的登录页视觉风格偏好",
)
async def update_login_theme(
    body: LoginThemeUpdate,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    """只改 login_theme，其余偏好原样保留。

    登录页风格是账号级偏好，长期存在 Redis（无 TTL）以支持跨设备同步；
    本机 localStorage 由前端同步缓存，保证未登录打开 /login 时首帧无闪烁。
    """
    redis = await get_redis()
    if not redis:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Redis 服务不可用",
        )

    user_id = int(user_info["user_id"])
    key = _redis_key(user_id)
    prefs = PortalPrefs()
    try:
        raw = await redis.get(key)
        if raw:
            prefs = _parse_portal_prefs(raw)
    except Exception as e:
        logger.warning("Failed to read existing portal prefs before login theme update: %s", e)

    prefs.login_theme = _resolve_login_theme(body.login_theme)

    try:
        await redis.set(key, prefs.model_dump_json())
    except Exception as e:
        logger.error("Failed to save login theme to Redis: %s", e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="保存登录页风格失败",
        ) from e

    return {
        "code": 0,
        "data": {"login_theme": prefs.login_theme},
        "message": "登录页风格已保存",
    }


class MarkdownThemeUpdate(BaseModel):
    theme: str

@router.put(
    "/markdown-theme",
    response_model=Dict[str, Any],
    summary="更新当前用户的 AI 消息排版样式偏好",
)
async def update_markdown_theme(
    body: MarkdownThemeUpdate,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    redis = await get_redis()
    if not redis:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Redis 服务不可用",
        )

    user_id = int(user_info["user_id"])
    key = _redis_key(user_id)

    # 1. 读取原有的配置
    prefs = PortalPrefs()
    try:
        raw = await redis.get(key)
        if raw:
            prefs = _parse_portal_prefs(raw)
    except Exception as e:
        logger.warning("Failed to read exist portal prefs: %s", e)

    # 2. 修改排版样式
    prefs.markdown_theme = body.theme.strip()

    # 3. 重新写入 Redis
    try:
        await redis.set(key, prefs.model_dump_json())
    except Exception as e:
        logger.error("Failed to save portal prefs to Redis: %s", e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="保存排版样式偏好失败",
        )

    return {"code": 0, "data": {"markdown_theme": prefs.markdown_theme}, "message": "样式偏好已保存"}


class IgnoredUpdateVersionUpdate(BaseModel):
    """「忽略此版本」：存归一化后的三段版本号，空串表示取消忽略。"""

    version: str = Field(default="", max_length=32, description="已忽略的版本号（三段，如 1.0.24）；空串表示清除")


@router.put(
    "/ignored-update-version",
    response_model=Dict[str, Any],
    summary="更新当前用户已忽略的新版本提示",
)
async def update_ignored_update_version(
    body: IgnoredUpdateVersionUpdate,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    """单独一个端点，理由与 ui_mode / markdown_theme 相同：

    全量偏好 PUT 会用请求体里的空值覆盖其他字段，只想「忽略这个版本」不该
    连带把置顶、侧栏状态写回旧值。
    """

    from app.services.update_check_service import normalize_version

    redis = await get_redis()
    if not redis:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Redis 服务不可用",
        )

    user_id = int(user_info["user_id"])
    key = _redis_key(user_id)

    prefs = PortalPrefs()
    try:
        raw = await redis.get(key)
        if raw:
            prefs = _parse_portal_prefs(raw)
    except Exception as e:
        logger.warning("Failed to read existing portal prefs before ignored-version update: %s", e)

    # 统一存三段归一化形态：四段的 1.0.24.0 与 tag 的 1.0.24 是同一个版本，
    # 若原样存四段，下次比对（与 tag 的三段比）就永远不相等，忽略会失效。
    prefs.ignored_update_version = normalize_version(body.version)

    try:
        # 与全量偏好一致：不设 TTL，长期保留
        await redis.set(key, prefs.model_dump_json())
    except Exception as e:
        logger.error("Failed to save ignored update version to Redis: %s", e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="保存忽略版本失败",
        ) from e

    return {
        "code": 0,
        "data": {"ignored_update_version": prefs.ignored_update_version},
        "message": "已忽略该版本的更新提示" if prefs.ignored_update_version else "已恢复更新提示",
    }


class AgentAvatarUpdate(BaseModel):
    avatar: str = Field(default="", max_length=2048, description="AI 助手头像 URL 或相对路径（为空表示重置）")
    base_avatar: Optional[str] = Field(
        default=None,
        max_length=2048,
        description=(
            "提交方认为的当前全局头像（乐观并发基线）。与全局键不一致时拒绝写入，"
            "防止停留在旧页面/旧偏好上的客户端用陈旧值覆盖其他管理员刚设置的形象；"
            "传 None 表示跳过并发校验（仅用于兼容旧客户端与脚本）。"
        ),
    )


@router.put(
    "/agent-avatar",
    response_model=Dict[str, Any],
    summary="更新 AI 助手头像偏好（仅管理员可用）",
)
async def update_agent_avatar(
    body: AgentAvatarUpdate,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    if user_info.get("role") != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="只有管理员才能设置 AI 助手头像",
        )

    redis = await get_redis()
    if not redis:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Redis 服务不可用",
        )

    avatar_val = body.avatar.strip()

    # --- 乐观并发校验：全局头像是全员共享资产，任何"基于陈旧值"的写入都必须被拒绝 ---
    current_avatar = ""
    try:
        current_avatar = _decode_redis_text(await redis.get(GLOBAL_AGENT_AVATAR_KEY))
    except Exception as e:
        logger.warning("Failed to read global agent avatar before update: %s", e)

    if body.base_avatar is not None and body.base_avatar.strip() != current_avatar:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "AI 助手头像已被其他管理员更新，请刷新后再试",
                "agent_avatar": current_avatar,
            },
        )

    try:
        if avatar_val:
            await redis.set(GLOBAL_AGENT_AVATAR_KEY, avatar_val)
        else:
            await redis.delete(GLOBAL_AGENT_AVATAR_KEY)
    except Exception as e:
        logger.error("Failed to save global agent avatar to Redis: %s", e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="保存 AI 头像偏好失败",
        ) from e

    # 不再把头像写回用户个人偏好键：全局键是唯一权威源，个人副本只会成为倒灌隐患。
    return {"code": 0, "data": {"agent_avatar": avatar_val}, "message": "AI 头像偏好已保存"}


@router.post(
    "/agent-avatar/upload",
    response_model=Dict[str, Any],
    summary="上传自定义 AI 助手头像图片到公共 branding 目录（仅管理员可用）",
)
async def upload_agent_avatar(
    file: UploadFile = File(...),
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    if user_info.get("role") != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="只有管理员才能上传 AI 助手头像",
        )

    content_type = (file.content_type or "").lower()
    ext = resolve_avatar_extension(content_type, file.filename)
    if not ext:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="仅支持 PNG、JPEG、WebP、SVG、GIF 格式图片",
        )

    data = await file.read()
    if len(data) > MAX_AVATAR_BYTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="头像图片不能超过 2MB",
        )

    # 全局头像只有一个主体，因此按 `agent_avatar*` 清理历史旧文件即可（该通配仅作用于
    # avatars/ 目录；智能体头像在独立子目录、独立前缀，不会被这里误删）。
    avatar_url = save_avatar_file(
        data,
        ext,
        directory=BRANDING_AVATARS_DIR,
        public_prefix=BRANDING_AVATARS_URL,
        prefix="agent_avatar",
        cleanup_glob="agent_avatar*",
    )
    return {
        "code": 0,
        "data": {"avatar_url": avatar_url},
        "message": "AI 头像上传成功",
    }


