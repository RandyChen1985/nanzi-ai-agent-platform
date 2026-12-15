from fastapi import APIRouter, Depends, HTTPException, Request, status, Query
from typing import List, Optional, Dict, Any, Literal
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import String, cast, select, delete, update, func, case, or_, and_, desc
import uuid
import json
import re
import time
import logging
import secrets

from app.core.config import settings
from app.core.orm import get_db_session
from app.core.dependencies import (
    require_admin,
    require_any_permission,
    require_permission,
    require_api_key,
)
from app.models.mcp import (
    McpOutboundAuditLog,
    McpServer,
    McpToolCache,
    McpToolDefinitionChange,
)
from app.models.agent import AIAgent, AIAgentVersion
from app.services.ai.tools.tool_credentials import unresolved_credential_headers
from app.services.ai.tools.mcp_client import (
    McpClientService,
    McpCredentialDeniedError,
    McpSseSession,
    McpSyncGuardError,
)
from app.services.ai.tools.mcp_factory import McpToolFactory
from app.services.ai.tools.tool_compat import resolve_tool_invocation_result
from app.services.mcp.curl_snippet import build_mcp_curl_snippet
from app.services.mcp.mcp_auth_policy import (
    _check_header_context_placeholders,
    _parse_auth_headers,
    _register_credential_for_redaction,
    apply_header_context_params,
    build_mcp_user_assertion_headers,
    encrypt_mcp_auth_headers,
    generate_mcp_private_key_pem,
    looks_like_credential_header,
    mcp_auth_headers_configured,
    mcp_auth_headers_summary,
    resolve_mcp_auth_headers,
    validate_mcp_header_pair,
)
from app.services.mcp.stale_tool_cleanup import (
    cleanup_stale_tools,
    prune_agent_versions_by_names,
)
from app.services.mcp.tool_ref_health import configured_tool_names as _configured_tool_names
from app.utils.group_name import GROUP_NAME_MAX_LEN, normalize_group_name
from app.services.mcp.naming import validate_server_name_charset
from app.services.mcp.management_rate_limit import enforce_mcp_management_rate_limit
from app.services.mcp_share_service import (
    McpShareConflictError,
    McpShareNotFoundError,
    McpSharePermissionError,
    accept_share as accept_mcp_share,
    annotate_personal_servers,
    list_received_shares as list_received_mcp_shares,
    list_sent_shares as list_sent_mcp_shares,
    personal_server_name_prefix,
    reject_share as reject_mcp_share,
    search_share_targets,
    share_menu_counts as mcp_share_menu_counts,
    share_server as share_mcp_server,
    withdraw_share as withdraw_mcp_share,
)
from app.services.app_public_url_service import get_app_public_url
from app.services.mcp.echo_server import (
    ECHO_SERVER_ID,
    ECHO_SERVER_NAME,
    ECHO_TOOL_NAME,
    ECHO_TOOL_DESCRIPTION,
    build_echo_server_url,
    ECHO_SLOW_TOOL_DESCRIPTION,
    ECHO_SLOW_TOOL_NAME,
    echo_slow_tool_schema,
    personal_echo_slow_tool_name,
    ECHO_MAIL_TOOL_DESCRIPTION,
    ECHO_MAIL_TOOL_LOCAL_NAME,
    ECHO_MAIL_TOOL_NAME,
    send_mail_tool_schema,
    personal_echo_mail_tool_name,
    echo_tool_schema,
    personal_echo_server_id,
    personal_echo_tool_name,
    resolve_echo_base_url,
)
from app.utils.encryption import get_api_key_manager
from pydantic import BaseModel, Field, ConfigDict, field_validator, model_validator

logger = logging.getLogger(__name__)
router = APIRouter()


def _iso_utc(value: Any) -> Optional[str]:
    """MCP 出站审计时间统一按 UTC 存储；序列化时补时区，避免前端按本地时间解析。"""
    if value is None:
        return None
    from datetime import timezone

    if getattr(value, "tzinfo", None) is None:
        return value.replace(tzinfo=timezone.utc).isoformat()
    return value.astimezone(timezone.utc).isoformat()


def _clear_runtime_tool_cache() -> None:
    """Make MCP configuration changes effective without waiting for TTL."""
    from app.services.ai.tools.registry import ToolRegistry

    ToolRegistry.clear_db_tool_cache()

#: 凭据能喂的参数类型。标量都算：字符串原样给，数字和布尔由注入层按 schema
#: 转一次类型（见 injection.coerce_to_declared_type）。
CREDENTIAL_PARAM_TYPES = ("string", "integer", "number", "boolean")


def _unwrapped_param_type(spec: Any) -> Any:
    """解包 JSON Schema 参数类型（兼容 Pydantic v2 / FastMCP 的 anyOf / oneOf Optional）。"""
    if not isinstance(spec, dict):
        return None
    declared = spec.get("type")
    if declared is not None:
        return declared
    variants = spec.get("anyOf") or spec.get("oneOf")
    if isinstance(variants, list):
        non_null = [
            _unwrapped_param_type(v)
            for v in variants
            if isinstance(v, dict) and v.get("type") != "null"
        ]
        flat: list[str] = []
        for item in non_null:
            if isinstance(item, list):
                flat.extend(str(x) for x in item if x and x != "null")
            elif isinstance(item, str) and item != "null":
                flat.append(item)
        if flat:
            return flat[0] if len(flat) == 1 else flat
    return None


def accepts_credential_value(spec: Any) -> bool:
    """凭据值/上下文属性能否喂给这个参数。

    对象和数组仍然拒绝：凭据或用户上下文属性只应注入标量参数（字符串、数字、布尔），
    硬注入对象/数组只会在远端解析阶段失败，比「不让配」更难查。

    注意必须解包 Pydantic v2 / FastMCP 生成的 ``anyOf``/``oneOf``（如
    ``{"anyOf": [{"type": "object"}, {"type": "null"}]}``），否则顶层 ``type`` 为
    ``None`` 会被误判为「未声明类型」而放行。
    """
    declared = _unwrapped_param_type(spec)
    if isinstance(declared, list):
        return any(kind in CREDENTIAL_PARAM_TYPES for kind in declared)
    return declared is None or declared in CREDENTIAL_PARAM_TYPES


def _normalize_mcp_server_name(value: Any) -> str:
    """校验并返回展示名。

    工具标识是 ``server_name:tool_name``，服务名本身带冒号会让运行时按第一个冒号
    拆分时取错远端工具名。
    """
    text = str(value or "").strip()
    if not text:
        raise ValueError("服务显示名称不能为空")
    if ":" in text:
        raise ValueError("服务显示名称不能包含冒号（:）")
    return text


class McpServerBase(BaseModel):
    server_name: str = Field(..., max_length=100)
    sse_url: str = Field(..., max_length=2048)
    enabled_status: Optional[int] = 1
    scope: Optional[str] = "global"
    remark: Optional[str] = Field(default=None, max_length=500)
    credential_mode: Literal["static", "fixed_token_signed_user"] = "static"
    user_assertion_enabled: bool = False
    user_assertion_header: str = Field(default="X-Nanzi-User-Assertion", max_length=100)
    user_assertion_audience: Optional[str] = Field(default=None, max_length=255)
    user_assertion_key_id: Optional[str] = Field(default=None, max_length=100)
    user_assertion_issuer: Optional[str] = Field(default="nanzi-platform", max_length=255)
    # 业务分组：左栏页签与筛选用；空值表示「未分组」，不参与任何权限与出站判定
    group_name: Optional[str] = Field(default=None, max_length=GROUP_NAME_MAX_LEN)

    @field_validator("group_name", mode="before")
    @classmethod
    def validate_group_name(cls, value: Optional[str]) -> Optional[str]:
        return normalize_group_name(value)

    @field_validator("server_name")
    @classmethod
    def validate_server_name(cls, value: str) -> str:
        return _normalize_mcp_server_name(value)

    @field_validator("sse_url")
    @classmethod
    def validate_sse_url(cls, value: str) -> str:
        from app.services.mcp.url_policy import McpUrlPolicyError, validate_mcp_outbound_url

        try:
            return validate_mcp_outbound_url(value)
        except McpUrlPolicyError as exc:
            raise ValueError(str(exc)) from exc

    @field_validator("user_assertion_header")
    @classmethod
    def validate_user_assertion_header(cls, value: str) -> str:
        text = str(value or "").strip()
        if not text:
            raise ValueError("UserContext Header 不能为空")
        if text.lower() == "authorization":
            raise ValueError("UserContext Header 不能使用 Authorization")
        if any(ord(char) < 0x20 or ord(char) == 0x7F for char in text):
            raise ValueError("UserContext Header 包含非法字符")
        return text


class McpServerWrite(McpServerBase):
    """MCP Server 写入模型；fixed_token 只允许写入，不进入响应模型。"""

    auth_headers: Optional[str] = Field(default="{}", max_length=20000)
    fixed_token: Optional[str] = Field(default=None, max_length=4096, exclude=True)
    authorization_enabled: Optional[bool] = None
    auth_source: Optional[Literal["token", "credential"]] = Field(default=None, exclude=True)
    auth_headers_patch: Optional[Dict[str, Optional[str]]] = None

    @field_validator("scope", mode="before")
    @classmethod
    def _validate_scope(cls, value: Any) -> str:
        """``scope`` 必须归一成 ``global`` / ``personal`` 两个值之一。

        归属判定全是「精确等于」的写法（``scope == "global"`` / ``== "personal"``），
        一旦允许第三个取值落库，两道判定就都不命中 → 该行变成「任何登录用户都能
        改/删/同步」。大小写与首尾空格同样会绕过 ``scope == "global"`` 的管理员闸门，
        所以这里先 strip+lower 归一，再拒绝其它取值（422），而不是在读取侧猜。
        """
        if value is None:
            return "global"
        text = str(value).strip().lower()
        if not text:
            return "global"
        if text not in ("global", "personal"):
            raise ValueError("scope 只能是 global 或 personal")
        return text

    @model_validator(mode="after")
    def validate_user_assertion_config(self):
        if str(self.user_assertion_header or "").strip().lower() == "authorization":
            raise ValueError("UserContext Header 不能使用 Authorization")
        return self


class McpVerifyRequest(McpServerWrite):
    """连接测试请求；编辑态携带 server_id，用于复用已保存的凭据。

    探测不落库，展示名与探测结果无关：新建向导第 1 步还没有名字输入框（它在验证
    成功后的第 2 步），早期版本却沿用保存期的必填规则，导致「手动填地址 → 点连接
    并发现工具」100% 被全局 RequestValidationError 处理器翻成 400「参数校验失败」，
    连出站请求都没发出。这里把空串/空白视为"未填"；填了就照常校验，命名问题仍在
    第 1 步暴露，不必拖到第 2 步保存才报错。
    """

    server_id: Optional[str] = None
    server_name: Optional[str] = Field(default=None, max_length=100)
    pending_secret_bindings: Optional[Dict[str, Dict[str, Any]]] = Field(default=None, exclude=True)

    @field_validator("server_name")
    @classmethod
    def validate_server_name(cls, value: Optional[str]) -> Optional[str]:
        text = str(value or "").strip()
        if not text:
            return None
        return _normalize_mcp_server_name(text)


class McpServerGroupUpdateRequest(BaseModel):
    """只改业务分组的轻量请求。

    不复用 ``McpServerWrite``：那条路径要求回传 server_name / sse_url，还会因改名迁移
    智能体的工具名引用、因服务启用而触发一次远端 sync_tools。用户只是想归个类，
    不该顺手打一次外部服务。
    """

    group_name: Optional[str] = Field(default=None, max_length=GROUP_NAME_MAX_LEN)

    @field_validator("group_name", mode="before")
    @classmethod
    def validate_group_name(cls, value: Optional[str]) -> Optional[str]:
        return normalize_group_name(value)


def _normalized_remark(value: Optional[str]) -> Optional[str]:
    text = str(value or "").strip()
    return text[:500] if text else None

class McpServerResponse(McpServerBase):
    id: str
    auth_headers_configured: bool = False
    authorization_configured: bool = False
    masked_auth_headers: Dict[str, str] = Field(default_factory=dict)
    scope: str = "global"
    user_id: Optional[int] = None
    # 创建人展示：服务名里只放 base36(user_id) 编码，人可读的归属要由列表接口补出来，
    # 否则平台 MCP 视图里看到 priv-4y-hcp 根本不知道是谁建的。
    owner_user_name: Optional[str] = None
    owner_display_name: Optional[str] = None
    last_sync_at: Optional[Any] = None
    tool_count: int = 0
    published_tool_count: int = 0
    stale_tool_count: int = 0
    #: 定义探测（只读）的元数据：与 last_sync_at 分开，探测每天都跑且从不写业务字段。
    last_probe_at: Optional[Any] = None
    #: ok / changed / unreachable / needs_user / skipped_disabled
    last_probe_status: Optional[str] = None
    probe_failure_count: int = 0
    last_probe_error: Optional[str] = None
    #: 待确认的定义变更条数；卡片徽标、页签角标、服务级提示条都读这一个数
    pending_change_count: int = 0
    # 分享血缘：这条服务是不是从别人的分享安装来的、以及我把它分享出去过几次
    shared_from: Optional[Dict[str, Any]] = None
    share_count: int = 0

    @field_validator("probe_failure_count", "pending_change_count", mode="before")
    @classmethod
    def _null_counters_to_zero(cls, value: Any) -> Any:
        """计数器在「刚构造还没 flush」的对象上是 None（DB 默认值要到 flush 才落）。

        进度类字段不能因此让整个响应 500：语义上「没有失败次数」就是 0。前端也就
        不用在每个数字旁边写一遍 ``|| 0``。
        """
        return 0 if value is None else value

    model_config = ConfigDict(from_attributes=True)

class McpToolResponse(BaseModel):
    id: str
    server_id: str
    tool_name: str
    tool_description: Optional[str]
    parameter_schema: str
    is_published: bool
    is_available: bool = True
    #: 值由凭据中心提供的参数名（JSON 数组字符串）。前端据此在参数行上显示
    #: 「凭据」标记，并把槽位暴露给绑定面板。
    credential_params: Optional[str] = None
    #: 值由用户上下文属性自动注入的参数映射（JSON 对象字符串：参数名 -> {user.xxx}）。
    context_params: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)

class McpToolResponseWithUsage(McpToolResponse):
    usage_count: int = 0

    model_config = ConfigDict(from_attributes=True)


class McpAgentUsageItem(BaseModel):
    id: str
    name: str
    display_name: str
    is_enabled: bool
    active: bool
    version_count: int


class McpServerUsageResponse(BaseModel):
    server_id: str
    bound_agent_count: int
    active_agent_count: int
    bound_version_count: int
    agents: List[McpAgentUsageItem]


def _normalized_server_name(value: str) -> str:
    return str(value or "").strip()


def _default_user_assertion_audience(server_id: str) -> str:
    return f"mcp:{server_id}"


def _mcp_tool_payload_filter(server_name: str, tool_names: Any):
    """Agent 版本 tools 的 SQL 粗筛条件。

    正常 MCP 工具名是 ``server_name:tool``，一条前缀 LIKE 足够；但历史/测试数据里
    也可能存在不按前缀命名的缓存行，额外对这些名字逐个 LIKE，避免把真实引用漏掉。
    非前缀名字通常为 0，只有脏数据才会多几条条件。
    """
    prefix = f"{server_name}:"
    conditions = [cast(AIAgentVersion.tools, String).contains(prefix, autoescape=True)]
    extra_names = [
        str(name)
        for name in (tool_names or [])
        if name and not str(name).startswith(prefix)
    ][:100]
    for name in extra_names:
        conditions.append(
            cast(AIAgentVersion.tools, String).contains(name, autoescape=True)
        )
    return or_(*conditions)


def _rename_tool_reference(value: Any, old_prefix: str, new_prefix: str) -> Any:
    """Rename one MCP server prefix while preserving tool config shape.

    严格保留原始数据类型：只有当字符串本身是 JSON 数组/对象且内部确实命中旧前缀时才
    反序列化改写并序列化回字符串，绝不把普通标量字符串（如 ``"123"`` / ``"true"``）
    错转成 int/bool 写回数据库。
    """
    if isinstance(value, str):
        if value.startswith(f"{old_prefix}:"):
            return f"{new_prefix}{value[len(old_prefix):]}"
        stripped = value.strip()
        if not stripped or stripped[0] not in ("[", "{"):
            return value
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return value
        if not isinstance(parsed, (list, dict)):
            return value
        renamed = _rename_tool_reference(parsed, old_prefix, new_prefix)
        if renamed == parsed:
            return value
        return json.dumps(renamed, ensure_ascii=False)
    if isinstance(value, list):
        return [_rename_tool_reference(item, old_prefix, new_prefix) for item in value]
    if isinstance(value, dict):
        renamed = dict(value)
        if isinstance(renamed.get("name"), str):
            renamed["name"] = _rename_tool_reference(renamed["name"], old_prefix, new_prefix)
        return renamed
    return value


async def _migrate_server_name_references(
    db: AsyncSession,
    server_id: str,
    old_name: str,
    new_name: str,
    merged_tool_ids: list[str] | None = None,
) -> list[tuple[str, str]]:
    """Keep cached tools and all agent-version references valid after rename.

    ``merged_tool_ids`` 收集「改名后与已有同名缓存行合并、因此被删掉」的工具 id：
    这些行在会话（Redis）里还挂着，必须由调用方摘除，否则会出现「清单里有、
    调用时未注册」的幽灵工具。

    Returns:
        ［(tool_cache_id, new_tool_name)］：供调用方同步会话资源里的旧引用。
    """
    old_prefix = f"{old_name}:"
    new_prefix = f"{new_name}:"
    renamed_cache: list[tuple[str, str]] = []
    tool_result = await db.execute(
        select(McpToolCache).where(McpToolCache.server_id == server_id)
    )
    cached_tools = tool_result.scalars().all()
    cached_by_name = {tool.tool_name: tool for tool in cached_tools}
    for tool in cached_tools:
        if not tool.tool_name.startswith(old_prefix):
            continue
        renamed_name = f"{new_name}{tool.tool_name[len(old_name):]}"
        existing = cached_by_name.get(renamed_name)
        if existing is not None and existing is not tool:
            existing.is_published = bool(existing.is_published or tool.is_published)
            existing.is_available = bool(
                getattr(existing, "is_available", True) or getattr(tool, "is_available", True)
            )
            if not existing.tool_description:
                existing.tool_description = tool.tool_description
            if not existing.parameter_schema:
                existing.parameter_schema = tool.parameter_schema
            if not existing.credential_params and tool.credential_params:
                existing.credential_params = tool.credential_params
            if not existing.context_params and tool.context_params:
                existing.context_params = tool.context_params
            if merged_tool_ids is not None:
                # 被合并掉的那一行在会话里仍按 id 挂着，把 id 交给调用方摘除
                merged_tool_ids.append(str(tool.id))
            await db.delete(tool)
            continue
        cached_by_name.pop(tool.tool_name, None)
        tool.tool_name = renamed_name
        cached_by_name[renamed_name] = tool
        renamed_cache.append((tool.id, renamed_name))

    # 变更表里的工具名同样是 "{服务名}:{工具名}"：不改的话改名后历史待办会指向一个
    # 不存在的名字，而且「已忽略 tool_added/tool_removed」的止噪记忆也会失配，
    # 让确认过的事情重新冒出来。
    change_rows = (
        await db.execute(
            select(McpToolDefinitionChange).where(
                McpToolDefinitionChange.server_id == server_id
            )
        )
    ).scalars().all()
    for change in change_rows:
        if change.tool_name.startswith(old_prefix):
            change.tool_name = f"{new_name}{change.tool_name[len(old_name):]}"

    # 先按旧服务名前缀在 SQL 侧粗筛，再在 Python 侧精确改写，避免无条件全表扫描。
    version_result = await db.execute(
        select(AIAgentVersion.id, AIAgentVersion.tools).where(
            _mcp_tool_payload_filter(old_name, [tool.tool_name for tool in cached_tools])
        )
    )
    for version_id, tools_config in version_result.all():
        renamed_version_tools = _rename_tool_reference(tools_config, old_name, new_name)
        if renamed_version_tools != tools_config:
            await db.execute(
                update(AIAgentVersion)
                .where(AIAgentVersion.id == version_id)
                .values(tools=renamed_version_tools)
            )
    return renamed_cache


async def _sync_renamed_tools_to_conversations(
    renamed_tools: list[tuple[str, str]],
    *,
    owner_id: Optional[int],
) -> None:
    """服务改名后，把已挂载会话里的旧工具名按缓存 id 纠成新名。

    智能体版本里的引用由 ``_migrate_server_name_references`` 直接改写；会话资源存在
    Redis 里、按运行时注入，必须单独同步，否则用户会看到「清单里有、调用时未注册」。
    """
    if not renamed_tools:
        return
    from app.services.conversation_resource_service import ConversationResourceService

    for tool_id, new_name in renamed_tools:
        try:
            await ConversationResourceService.rewrite_mcp_tool_name(
                owner_id=owner_id,
                tool_id=tool_id,
                new_name=new_name,
            )
        except Exception:  # noqa: BLE001
            pass


def _ensure_known_server_scope(server: McpServer) -> None:
    """归属类型只允许 ``global`` / ``personal``，其它取值一律按无权处理。

    下面几处归属判定写的都是「精确等于」的两条黑名单；库里若存在第三种取值
    （历史行、或绕过写入校验的行），两条判定都不命中 → 静默放行，等于把这条服务
    交给任何登录用户。所以每个判定前先确认取值合法，fail-closed 而不是 fail-open。
    """
    if server.scope not in ("global", "personal"):
        raise HTTPException(status_code=403, detail="MCP 服务的归属类型不合法，请联系管理员")


def _ensure_server_control_access(server: McpServer, user: Dict) -> None:
    _ensure_known_server_scope(server)
    is_admin = user.get("role") == "admin"
    if server.scope == "global" and not is_admin:
        raise HTTPException(status_code=403, detail="只有系统管理员才能管理平台公共 MCP 服务")
    if server.scope == "personal" and server.user_id != _get_user_id(user) and not is_admin:
        raise HTTPException(status_code=403, detail="无法管理其他用户的私有 MCP 服务")


def _ensure_server_read_access(server: McpServer, user: Dict) -> None:
    """**只读**访问判定：平台服务对登录用户开放，个人服务仍限本人或管理员。

    刻意与 :func:`_ensure_server_control_access` 分开：后者同时守着执行、发布、
    凭据、同步、清理与日志，直接放开它会把写能力一起放出去。平台 MCP 页签现在
    对所有登录用户可见（只读模式），因此「看服务与工具清单」需要一道更松的闸门。
    """
    _ensure_known_server_scope(server)
    is_admin = user.get("role") == "admin"
    if server.scope == "personal" and server.user_id != _get_user_id(user) and not is_admin:
        raise HTTPException(status_code=403, detail="无法查看其他用户的私有 MCP 服务")


async def _find_server_with_name(
    db: AsyncSession,
    server_name: str,
    *,
    exclude_server_id: Optional[str] = None,
) -> Optional[McpServer]:
    """MCP display names are globally unique across public and personal scopes."""
    stmt = select(McpServer).where(
        func.lower(McpServer.server_name) == server_name.lower()
    ).limit(1)
    if exclude_server_id:
        stmt = stmt.where(McpServer.id != exclude_server_id)
    return (await db.execute(stmt)).scalar_one_or_none()


def _remove_header_case_insensitive(headers: Dict[str, str], target: str) -> None:
    for key in list(headers):
        if str(key).strip().casefold() == target.casefold():
            headers.pop(key, None)


def _set_header_case_insensitive(headers: Dict[str, str], key: str, value: str) -> None:
    _remove_header_case_insensitive(headers, key)
    headers[key] = value


def _apply_mcp_auth_update(
    server: McpServer,
    data: McpServerWrite,
    *,
    reset_credentials: bool = False,
) -> None:
    """应用认证更新；编辑界面只提交 Header 增量，避免回显或覆盖旧密钥。

    ``reset_credentials`` 仅用于显式重置凭据的场景（更新接口已不再因地址变更调用它）。
    非凭据类 Header（如 X-Tenant-Id）保留；凭据类 Header 与固定 Token 清空，除非本次
    请求显式重新提供。
    """
    has_patch = "auth_headers_patch" in data.model_fields_set
    has_authorization_control = (
        "authorization_enabled" in data.model_fields_set
        or data.fixed_token is not None
    )
    has_explicit_headers = "auth_headers" in data.model_fields_set

    if not has_patch and not has_authorization_control and not reset_credentials:
        if has_explicit_headers:
            try:
                server.auth_headers = encrypt_mcp_auth_headers(data.auth_headers)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return

    if reset_credentials:
        headers = {
            str(key): str(value)
            for key, value in resolve_mcp_auth_headers(server).items()
            if not looks_like_credential_header(key)
        }
        server.fixed_token_encrypted = None
        if has_explicit_headers:
            try:
                parsed_explicit = _parse_auth_headers(data.auth_headers or "{}")
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if parsed_explicit:
                headers = parsed_explicit
    else:
        headers = resolve_mcp_auth_headers(server)

    for key, value in (data.auth_headers_patch or {}).items():
        normalized_key = str(key).strip()
        if not normalized_key:
            continue
        if normalized_key.casefold() == "authorization":
            raise HTTPException(status_code=400, detail="Authorization 请通过独立开关配置")
        if value is None:
            _remove_header_case_insensitive(headers, normalized_key)
        else:
            try:
                clean_key, clean_val = validate_mcp_header_pair(normalized_key, str(value))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            _set_header_case_insensitive(headers, clean_key, clean_val)

    if data.authorization_enabled is False or data.auth_source == "credential":
        _remove_header_case_insensitive(headers, "Authorization")
        server.fixed_token_encrypted = None
    elif data.fixed_token is not None:
        token = str(data.fixed_token).strip()
        if not token:
            raise HTTPException(status_code=400, detail="Authorization Token 不能为空")
        # Token 里写 {user.xxx} 会变成 `Authorization: Bearer {user.id}`，取不到值时
        # 整条头被跳过，请求会以「未认证」身份发出去——必须在这里就拦掉。
        try:
            _check_header_context_placeholders("Authorization", token)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        server.fixed_token_encrypted = get_api_key_manager().encrypt_api_key(token)
        _remove_header_case_insensitive(headers, "Authorization")
    elif data.authorization_enabled is True and not any(
        str(key).strip().casefold() == "authorization" and str(value).strip()
        for key, value in headers.items()
    ):
        raise HTTPException(status_code=400, detail="开启 Authorization 后请输入 Token")

    if server.fixed_token_encrypted:
        _remove_header_case_insensitive(headers, "Authorization")
    try:
        # 这里是「把整份配置重新加密存回去」，属于搬运：本次 patch 的值在上面已经
        # 逐条严格校验过，不能因为库里某条**陈旧**值（如历史遗留的 `{user.`）就让
        # 用户连改个显示名都 400——那会让整个服务在界面上锁死。
        server.auth_headers = encrypt_mcp_auth_headers(headers, check_context=False)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


async def _load_verify_saved_server(
    db: AsyncSession,
    data: McpVerifyRequest,
    user: Dict,
) -> Optional[McpServer]:
    """编辑态探测的凭据来源；地址变更也沿用已保存凭据，避免用户重复输入 Token。"""
    server_id = str(data.server_id or "").strip()
    if not server_id:
        return None

    server = (
        await db.execute(select(McpServer).where(McpServer.id == server_id))
    ).scalar_one_or_none()
    if server is None:
        raise HTTPException(status_code=404, detail="Server not found")
    # 个人 MCP 凭据属于私密资产，与编辑/删除保持同一口径：即便是管理员也不能借
    # `/verify` 复用其他用户私有 MCP 中已保存的 Token（尤其在改目标地址时）。
    if server.scope == "personal" and server.user_id != _get_user_id(user):
        raise HTTPException(status_code=403, detail="无法使用其他用户的私有 MCP 凭据进行探测")
    _ensure_server_control_access(server, user)
    return server


def _url_origin(value: Optional[str]) -> str:
    """取 URL 的 scheme://host:port，用于判断「是不是同一个后端」。"""
    from urllib.parse import urlsplit

    try:
        parsed = urlsplit(str(value or "").strip())
    except ValueError:
        return ""
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def _build_verify_auth_headers(
    server: Optional[McpServer],
    data: McpVerifyRequest,
) -> Dict[str, str]:
    """构造探测请求的出站 Header；编辑态未改动的凭据沿用已保存配置。

    注意这是**刻意**的设计（见 tests/api/test_mcp_verify_saved_credentials.py）：
    改地址后仍复用已保存 Token，避免用户每次调地址都要重填凭据。代价是「地址写错一个
    字符，探测就会把 Token 发到别的服务器」——分享安装侧的口径相反（换源即丢凭据）。
    这里只补一条告警日志，方便排查「凭据被发到了哪里」，不改变产品行为。
    """
    if server is None:
        try:
            headers = _parse_auth_headers(data.auth_headers)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    else:
        submitted_origin = _url_origin(getattr(data, "sse_url", None))
        saved_origin = _url_origin(server.sse_url)
        if submitted_origin and submitted_origin != saved_origin:
            logger.info(
                "[MCP] Verify 目标源已变更（%s → %s），仍复用已保存凭据（产品口径）",
                saved_origin or "-",
                submitted_origin,
            )
        headers = resolve_mcp_auth_headers(server)
        if "auth_headers" in data.model_fields_set and data.auth_headers:
            try:
                parsed_extra = _parse_auth_headers(data.auth_headers)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            for k, v in parsed_extra.items():
                _set_header_case_insensitive(headers, k, v)

    for key, value in (data.auth_headers_patch or {}).items():
        normalized_key = str(key).strip()
        if not normalized_key:
            continue
        if normalized_key.casefold() == "authorization":
            raise HTTPException(status_code=400, detail="Authorization 请通过独立开关配置")
        if value is None:
            _remove_header_case_insensitive(headers, normalized_key)
        else:
            try:
                clean_key, clean_val = validate_mcp_header_pair(normalized_key, str(value))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            _set_header_case_insensitive(headers, clean_key, clean_val)

    if data.authorization_enabled is False:
        _remove_header_case_insensitive(headers, "Authorization")
    elif data.fixed_token:
        try:
            _check_header_context_placeholders("Authorization", str(data.fixed_token))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        _set_header_case_insensitive(headers, "Authorization", f"Bearer {data.fixed_token}")
    # 新建态或草稿 patch 新填的凭据头未经过 resolve_mcp_auth_headers，
    # 在此一并登记进脱敏池，防止连接失败异常把远端回显的密钥打进日志。
    for key, val in headers.items():
        if looks_like_credential_header(key):
            _register_credential_for_redaction(val)
    return headers


def _build_verify_user_assertion_headers(
    server: Optional[McpServer],
    data: McpVerifyRequest,
    user: Dict,
) -> Dict[str, str]:
    """编辑态探测时按已保存私钥签发用户断言，保持与真实调用一致。"""
    if not data.user_assertion_enabled:
        return {}
    if server is None or not bool(getattr(server, "user_assertion_enabled", False)):
        raise HTTPException(
            status_code=400,
            detail="开启用户身份传递后需先保存 MCP 生成签名密钥，保存后再测试连接",
        )

    try:
        return build_mcp_user_assertion_headers(
            server,
            user_info=_mcp_user_context(user),
            agent_info={"agent_id": "mcp-connection-test", "agent_name": "MCP 连接测试"},
            assertion_header=data.user_assertion_header,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"用户身份传递配置无效: {exc}")


async def _resolve_pending_verify_bindings(
    pending_bindings: Dict[str, Dict[str, Any]],
    *,
    headers: Dict[str, str],
    sse_url: Optional[str],
    user: Dict[str, Any],
    authorization_disabled: bool,
) -> None:
    """为探测请求解析向导/表单尚未落库的凭据草稿绑定。

    仍完整经过可见性/授权/场景(mcp)/域名白名单校验并登记脱敏池，禁止越权借探测外泄他人凭据。
    """
    from datetime import datetime
    from app.core.orm import AsyncSessionLocal
    from app.models.secret import UserSecret
    from app.services.secrets.injection import (
        _get_case_insensitive,
        _keep_auth_scheme,
        _render_reference,
        _set_case_insensitive,
        denial_hint,
        denial_text,
        host_of,
    )
    from app.services.secrets.policy import SCENE_MCP, SecretContext, evaluate_secret
    from app.services.secrets.redact import register_injected
    from app.services.secrets.resolver import SecretResolver, _to_record

    user_id = str(_get_user_id(user) or "").strip()
    dept_code = str(user.get("dept_code") or "").strip()
    if not user_id:
        raise HTTPException(status_code=400, detail="无法识别当前用户，无法解析凭据绑定")

    target_host = host_of(sse_url)
    now = datetime.utcnow()
    platform_script, platform_external, _ = await SecretResolver._platform_flags()

    async with AsyncSessionLocal() as session:
        user_script = await SecretResolver._user_allows_script_env(session, user_id)
        for slot, cfg in pending_bindings.items():
            if not isinstance(cfg, dict) or not str(slot).startswith("header:"):
                continue
            header_name = str(slot).partition(":")[2].strip()
            if not header_name:
                continue
            if authorization_disabled and header_name.casefold() == "authorization":
                continue
            secret_id = str(cfg.get("secret_id") or "").strip()
            if not secret_id:
                continue
            value_path = str(cfg.get("value_path") or "").strip()

            row = await session.get(UserSecret, secret_id)
            if row is None:
                raise HTTPException(status_code=400, detail=f"请求头 {header_name} 绑定的凭据不存在或无权使用")
            record = _to_record(row)
            if not record.is_system and record.owner_id != user_id:
                raise HTTPException(status_code=400, detail=f"请求头 {header_name} 绑定的凭据不存在或无权使用")
            if record.is_system:
                granted = await SecretResolver._has_grant(session, record.id, user_id, dept_code or None, now)
                if not granted:
                    raise HTTPException(status_code=400, detail=f"请求头 {header_name} 的凭据尚未授权给你")

            context = SecretContext(
                user_id=user_id,
                scene=SCENE_MCP,
                target_host=target_host,
                dept_code=dept_code or None,
                allow_script_env=platform_script and user_script,
                allow_external_host=platform_external,
            )
            denial = evaluate_secret(record, context, now=now)
            if denial:
                reason = denial_text(denial)
                hint = denial_hint(denial)
                detail = f"请求头 {header_name} 的凭据不可用（{reason}）"
                if hint:
                    detail += f"。{hint}"
                raise HTTPException(status_code=400, detail=detail)

            ciphertext = SecretResolver._pick_ciphertext(row, now)
            if not ciphertext:
                raise HTTPException(status_code=400, detail=f"请求头 {header_name} 的凭据缺少可用密文")
            plain = SecretResolver._decrypt(ciphertext)
            register_injected(plain)

            orig = _get_case_insensitive(headers, header_name)
            denials: dict[str, str | None] = {}
            rendered = _render_reference(
                orig,
                plain,
                secret_key=record.secret_key,
                slot=slot,
                denials=denials,
                value_path=value_path,
                value_format=row.value_format or "text",
            )
            if rendered is None:
                # 回退按 value_path 取用（_render_reference 内已尝试；若存在拒绝说明直接报错）
                why = denials.get(slot) or "reference_unresolved"
                raise HTTPException(
                    status_code=400,
                    detail=f"请求头 {header_name} 解析凭据字段失败（{denial_text(why)}）",
                )
            if header_name.lower() == "authorization":
                rendered = _keep_auth_scheme(rendered, orig)
            _set_case_insensitive(headers, header_name, rendered)


# 连接测试是「新建」与「编辑」共用的第一步（向导第 1 步必须调它），所以 create / edit
# 任一权限即可；它只做探测、不落库，不构成写操作。
@router.post(
    "/verify",
    dependencies=[
        Depends(
            require_any_permission(
                ("element", "element:mcp_management:create"),
                ("element", "element:mcp_management:edit"),
            )
        )
    ],
)
async def verify_mcp_server(
    data: McpVerifyRequest,
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key)
):
    """Test connection and return discovered tools without saving"""
    # 管理员本身拥有全部 MCP 权限，限流主要拦普通角色的异常刷接口；同时避免运维脚本
    # / 批量诊断被误伤。
    if user.get("role") != "admin":
        await enforce_mcp_management_rate_limit(_get_user_id(user), "verify")
    saved_server = await _load_verify_saved_server(db, data, user)
    auth_headers = _build_verify_auth_headers(saved_server, data)
    auth_headers.update(_build_verify_user_assertion_headers(saved_server, data, user))

    # 1) 编辑态注入已持久化的凭据绑定（复用当前探测地址做域名白名单检验）
    if saved_server is not None:
        from types import SimpleNamespace
        from app.services.secrets.injection import apply_mcp_bindings, denial_hint, denial_text

        verify_target = SimpleNamespace(
            id=saved_server.id,
            server_name=data.server_name or saved_server.server_name,
            sse_url=data.sse_url or saved_server.sse_url,
        )
        # 用户若显式在表单传入固定 Token 测试或关闭 Authorization，保护 Authorization 不被旧绑定反向覆写
        explicit_auth_token = bool(data.fixed_token) and data.auth_source != "credential"
        saved_auth_header = next(
            (v for k, v in auth_headers.items() if str(k).strip().casefold() == "authorization"),
            None,
        )
        verify_denials: dict[str, str | None] = {}
        auth_headers = await apply_mcp_bindings(
            verify_target,
            auth_headers,
            user_info=_mcp_user_context(user),
            denials=verify_denials,
        )
        if data.authorization_enabled is False:
            _remove_header_case_insensitive(auth_headers, "Authorization")
            verify_denials.pop("header:Authorization", None)
        elif explicit_auth_token and saved_auth_header is not None:
            _set_header_case_insensitive(auth_headers, "Authorization", saved_auth_header)
            verify_denials.pop("header:Authorization", None)

        # 如果前端传了尚未保存的草稿绑定覆写某槽位，则先移除对应已保存拒因，交由下面草稿分支解析
        pending_slots = set((data.pending_secret_bindings or {}).keys())
        effective_denials = {k: v for k, v in verify_denials.items() if k not in pending_slots}
        if effective_denials:
            detail = "；".join(
                f"{slot.partition(':')[2] or slot}（{denial_text(why)}）"
                for slot, why in effective_denials.items()
            )
            hints: list[str] = []
            for why in effective_denials.values():
                hint = denial_hint(why)
                if hint and hint not in hints:
                    hints.append(hint)
            message = f"凭据不可用（{detail}）"
            if hints:
                message += "。" + "；".join(hints)
            raise HTTPException(status_code=400, detail=message)

    # 2) 注入向导/编辑草稿中的未保存凭据绑定
    if data.pending_secret_bindings:
        await _resolve_pending_verify_bindings(
            data.pending_secret_bindings,
            headers=auth_headers,
            sse_url=data.sse_url,
            user=user,
            authorization_disabled=data.authorization_enabled is False,
        )

    pending_refs = unresolved_credential_headers(auth_headers)
    if pending_refs:
        # 仍未解析的占位符（如手写未绑定的 ${secret:...} / ${CREDENTIAL:...}）在本地直接报错，避免原样外发
        raise HTTPException(
            status_code=400,
            detail=(
                "这些请求头里的凭据还没有被解析："
                + "、".join(pending_refs)
                + "。请在「来自凭据中心」选择并绑定对应凭据，或填入真实值后再测试。"
            ),
        )

    from app.services.mcp.outbound_host_guard import (
        guard_mcp_outbound_url_after_dns,
    )
    from app.services.mcp.url_policy import McpUrlPolicyError

    try:
        guarded_url = await guard_mcp_outbound_url_after_dns(data.sse_url)
    except McpUrlPolicyError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # 出站 Header 里的 {user.xxx} 上下文属性按探测发起人展开：探测有操作者身份，
    # 就用他自己的属性验证配置是否可用；他缺的扩展字段只跳过该 Header 并回传提示，
    # 不把「管理员没配这个字段」判成服务配置错误。
    context_headers_skipped: List[str] = []
    auth_headers = apply_header_context_params(
        auth_headers,
        user_info=_header_user_context(user),
        server_name=data.server_name or "",
        skipped=context_headers_skipped,
    )

    temp_id = f"verify_{uuid.uuid4().hex[:8]}"
    McpClientService._sessions[temp_id] = McpSseSession(temp_id, guarded_url, auth_headers)

    try:
        tools = await McpClientService.list_remote_tools(temp_id)
        return {
            "status": "success",
            "context_headers_skipped": context_headers_skipped,
            "tools": [
                {"name": t.name if hasattr(t, 'name') else t.get('name'),
                 "description": t.description if hasattr(t, 'description') else t.get('description')}
                for t in tools
            ]
        }
    except Exception as e:
        # 原始异常与 traceback 可能带凭据中心注入的 token 或内网响应，脱敏且不打原始堆栈。
        from app.services.secrets.redact import redact_value

        safe_err = str(redact_value(str(e), where="MCP 连接测试"))
        logger.warning(
            "MCP verify failed for %s: %s: %s",
            _url_origin(data.sse_url) or data.sse_url,
            type(e).__name__,
            safe_err,
        )
        # 跳过上下文 Header 恰恰是最常见的 401 诱因：探到了、跳了，却只报一句
        # 通用错误，用户会去改地址和 Token，永远想不到是自己缺属性值。
        skipped_note = ""
        if context_headers_skipped:
            skipped_note = (
                "。本次探测跳过了依赖用户上下文的 Header："
                + "、".join(context_headers_skipped)
                + "（当前账号没有对应属性值），这可能是认证失败的原因"
            )
        raise HTTPException(
            status_code=400,
            detail="连接失败：请检查服务地址、网络连通性与认证配置" + skipped_note,
        )
    finally:
        # 必须放在 finally：asyncio.CancelledError 等 BaseException 不会进 except Exception，
        # 不在此回收会把带明文凭据的临时会话永久留在 _sessions 中。
        session_mgr = McpClientService._sessions.pop(temp_id, None)
        if session_mgr is not None:
            try:
                await session_mgr.close()
            except Exception:  # noqa: BLE001
                pass

def _get_user_id(user: Dict) -> Optional[int]:
    val = user.get("user_id") if user.get("user_id") is not None else user.get("id")
    try:
        return int(val) if val is not None else None
    except Exception:
        return None


def _mcp_user_context(user: Dict) -> Dict[str, Any]:
    """只把断言需要的用户字段传给同步；绝不把 API Key 等敏感字段带进出站路径。"""
    fields = ("user_id", "user_name", "real_name", "dept_code", "org_path", "extra_data")
    return {key: user.get(key) for key in fields if user.get(key) is not None}


def _header_user_context(user: Dict) -> Dict[str, Any]:
    """展开出站 Header 里 ``{user.xxx}`` 用的用户上下文。

    字段集与 ``user_placeholders.resolve_user_variables`` 的白名单对齐——**含 email 与
    role**，但不带任何认证/会话元数据（api_key、session_id 之类）。

    刻意与 :func:`_mcp_user_context` 分开：那个只给「用户断言」用，字段更窄。拿它来
    展开 Header 会漏掉 email，而运行期 ``apply_header_context_params`` 还会兜底到
    ``current_user_info``（对话链路里存的是完整 user dict）——于是出现「探测/curl 示例
    说这个头会被跳过，真实调用却发出去了」的不一致。
    """
    fields = (
        "user_id",
        "user_name",
        "real_name",
        "email",
        "dept_code",
        "org_path",
        "role",
        "extra_data",
    )
    return {key: user.get(key) for key in fields if user.get(key) is not None}

@router.get("/servers", response_model=List[McpServerResponse])
async def list_mcp_servers(
    scope: str = Query("global"),
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key)
):
    """List MCP servers filtered by scope (global / personal). Personal servers are strictly isolated by current user.

    平台服务清单对所有登录用户开放（只读模式），非管理员看到的是**脱敏**视图：
    地址、鉴权 Header、创建人与探测错误原文不下发。写操作仍由
    ``element:mcp_management:*`` 与管理员身份共同约束。
    """
    if scope not in ("global", "personal"):
        raise HTTPException(status_code=400, detail="scope 只能是 global 或 personal")
    is_admin = user.get("role") == "admin"
    if scope == "personal":
        user_id = _get_user_id(user)
        stmt = select(McpServer).where(McpServer.scope == "personal", McpServer.user_id == user_id)
    else:
        stmt = select(McpServer).where(McpServer.scope == "global")

    result = await db.execute(stmt)
    servers = result.scalars().all()

    # 「我的 MCP」额外带上分享血缘：谁分享给我的、我分享出去过几次
    annotations: Dict[str, Any] = {"shared_from": {}, "share_counts": {}}
    if scope == "personal":
        annotations = await annotate_personal_servers(session=db, user=user)

    # 三个计数一次聚合，避免每服务 3 条 count 查询（N+1）；服务多时差距是数量级的。
    counts_by_server: Dict[str, Dict[str, int]] = {}
    server_ids = [server.id for server in servers]
    if server_ids:
        counts_stmt = (
            select(
                McpToolCache.server_id,
                func.sum(
                    case((McpToolCache.is_available.is_(True), 1), else_=0)
                ).label("available_count"),
                func.sum(
                    case((McpToolCache.is_available.is_(False), 1), else_=0)
                ).label("stale_count"),
                func.sum(
                    case(
                        (
                            and_(
                                McpToolCache.is_available.is_(True),
                                McpToolCache.is_published.is_(True),
                            ),
                            1,
                        ),
                        else_=0,
                    )
                ).label("published_count"),
            )
            .where(McpToolCache.server_id.in_(server_ids))
            .group_by(McpToolCache.server_id)
        )
        for row in (await db.execute(counts_stmt)).all():
            counts_by_server[str(row.server_id)] = {
                "available": int(row.available_count or 0),
                "stale": int(row.stale_count or 0),
                "published": int(row.published_count or 0),
            }

    # 待确认的定义变更数单独聚合：变更表是多行/工具的，塞进上面那条 counts 会把
    # 工具行数乘出来（一个工具改了两处，工具数就翻倍）。
    pending_changes_by_server: Dict[str, int] = {}
    if server_ids:
        change_counts_stmt = (
            select(McpToolDefinitionChange.server_id, func.count())
            .where(
                McpToolDefinitionChange.server_id.in_(server_ids),
                McpToolDefinitionChange.status == "pending",
            )
            .group_by(McpToolDefinitionChange.server_id)
        )
        for row in (await db.execute(change_counts_stmt)).all():
            pending_changes_by_server[str(row[0])] = int(row[1] or 0)

    owner_profiles = await _mcp_owner_profiles(db, {s.user_id for s in servers})
    res = []
    for s in servers:
        counts = counts_by_server.get(str(s.id), {"available": 0, "stale": 0, "published": 0})
        item = McpServerResponse.model_validate(s)
        item.share_count = int(annotations["share_counts"].get(s.id, 0))
        item.shared_from = annotations["shared_from"].get(s.id)
        item.auth_headers_configured = mcp_auth_headers_configured(s)
        item.authorization_configured, item.masked_auth_headers = mcp_auth_headers_summary(s)
        item.tool_count = counts["available"]
        item.published_tool_count = counts["published"]
        item.stale_tool_count = counts["stale"]
        item.pending_change_count = pending_changes_by_server.get(str(s.id), 0)
        owner_name, owner_display = owner_profiles.get(int(s.user_id), (None, None)) if s.user_id else (None, None)
        item.owner_user_name = owner_name
        item.owner_display_name = owner_display
        if not is_admin and s.scope == "global":
            _mask_platform_server_for_read_only(item)
        res.append(item)
    return res


def _mask_platform_server_for_read_only(item: McpServerResponse) -> None:
    """非管理员读平台 MCP 时的字段脱敏（只读模式）。

    平台服务清单现在对全部登录用户可见，但下面这些字段属于「运维/归属信息」：
    服务地址可能带内网拓扑甚至 URL 里的临时 token，鉴权 Header 名与创建人属于
    同事信息，探测错误原文是被截断的远端异常（可能含主机名）。只读用户只需要
    「平台上有哪些能力、哪些在跑」，这些一律不下发。

    保留布尔量（``auth_headers_configured`` / ``authorization_configured`` /
    ``user_assertion_enabled`` / ``credential_mode``）：它们只说明「怎么调」，
    不含机密，前端徽标与排查都要用。
    """
    item.sse_url = ""
    item.masked_auth_headers = {}
    item.owner_user_name = None
    item.owner_display_name = None
    item.last_probe_error = None
    # 用户身份断言的 header 名/受众/公钥标识/签发者属于配置细节；置空串而不是 None，
    # 与基础模型的必填 str 类型保持一致（赋值不触发校验，序列化也不会报错）。
    item.user_assertion_header = ""
    item.user_assertion_audience = None
    item.user_assertion_key_id = None
    item.user_assertion_issuer = None


async def _mcp_owner_profiles(
    db: AsyncSession, owner_ids: Any
) -> Dict[int, tuple[Optional[str], Optional[str]]]:
    """批量取创建人账号与显示名（(user_name, real_name or user_name)）。

    服务名里只有 base36(user_id) 编码，人可读的归属必须由接口补出来；列表每行都要用，
    所以一次 IN 查询而不是逐行查（N+1 在服务多时是数量级差距）。
    """
    ids = {int(uid) for uid in (owner_ids or ()) if uid}
    if not ids:
        return {}
    from app.models.user import User as PlatformUser

    rows = (
        await db.execute(
            select(PlatformUser.id, PlatformUser.user_name, PlatformUser.real_name).where(
                PlatformUser.id.in_(ids)
            )
        )
    ).all()
    return {
        int(uid): (uname, (real or uname))
        for uid, uname, real in rows
    }


async def _require_echo_scope_access(
    scope: str,
    user: Dict,
    db: AsyncSession,
) -> Optional[int]:
    """平台 Echo 仍限管理员；个人 Echo 与手动创建同权，统一走 create 码。"""
    if scope == "global":
        if user.get("role") != "admin":
            raise HTTPException(status_code=403, detail="只有系统管理员才能创建平台 Echo 测试 MCP")
        return None

    owner_id = _get_user_id(user)
    if owner_id is None:
        raise HTTPException(status_code=403, detail="无法识别当前用户，不能创建个人 Echo 测试 MCP")
    if user.get("role") == "admin":
        return owner_id

    from app.services.permission_service import PermissionService

    if not await PermissionService(db).check_permission(
        owner_id, "element", "element:mcp_management:create"
    ):
        raise HTTPException(status_code=403, detail="没有创建个人 MCP 服务的权限")
    return owner_id


async def _unique_personal_echo_name(
    db: AsyncSession,
    base_name: str,
    server_id: str,
) -> str:
    """显示名全局唯一：被同名服务占用时追加序号，最多 100 字符。"""
    candidate = base_name[:100]
    suffix = 1
    while await _find_server_with_name(db, candidate, exclude_server_id=server_id) is not None:
        suffix += 1
        candidate = f"{base_name[: 96 - len(str(suffix))]}-{suffix}"
    return candidate


@router.post("/servers/echo-test", response_model=McpServerResponse)
async def create_echo_test_mcp(
    request: Request,
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key),
    scope: str = Query("global", pattern="^(global|personal)$"),
):
    """幂等创建/恢复 Echo 测试 MCP；固定 Token 与签名私钥只加密保存，不返回前端。"""
    # 直接调用（测试/内部）时默认值还是 Query 对象，这里统一回落平台实例。
    scope = scope if isinstance(scope, str) and scope in ("global", "personal") else "global"
    owner_id = await _require_echo_scope_access(scope, user, db)
    is_personal = scope == "personal"
    server_id = personal_echo_server_id(owner_id) if is_personal else ECHO_SERVER_ID

    base_url = resolve_echo_base_url(str(request.base_url), await get_app_public_url())
    from app.services.mcp.url_policy import McpUrlPolicyError, validate_mcp_outbound_url

    try:
        echo_url = validate_mcp_outbound_url(build_echo_server_url(base_url, server_id))
    except McpUrlPolicyError as exc:
        raise HTTPException(status_code=400, detail=f"Echo 服务地址不合法: {exc}") from exc
    tool_id = (
        str(uuid.uuid5(uuid.NAMESPACE_URL, f"nanzi:mcp:echo:personal:{owner_id}:tool:echo"))
        if is_personal
        else str(uuid.uuid5(uuid.NAMESPACE_URL, "nanzi:mcp:echo:tool:echo"))
    )
    # 进度验收工具与 echo 同源派生：固定 id 保证重复创建不会插出重复行。
    slow_tool_id = (
        str(uuid.uuid5(uuid.NAMESPACE_URL, f"nanzi:mcp:echo:personal:{owner_id}:tool:echo_slow"))
        if is_personal
        else str(uuid.uuid5(uuid.NAMESPACE_URL, "nanzi:mcp:echo:tool:echo_slow"))
    )
    # 发信验收工具同理。它不在最初那批硬编码里，于是「新建 Echo → 只看到 2 个工具」
    # 一直存在：`send_mail` 只在有人手动点过「重新同步远端工具列表」之后才出现。
    mail_tool_id = (
        str(uuid.uuid5(uuid.NAMESPACE_URL, f"nanzi:mcp:echo:personal:{owner_id}:tool:send_mail"))
        if is_personal
        else str(uuid.uuid5(uuid.NAMESPACE_URL, "nanzi:mcp:echo:tool:send_mail"))
    )
    manager = get_api_key_manager()
    server = (
        await db.execute(select(McpServer).where(McpServer.id == server_id))
    ).scalar_one_or_none()

    if server is None:
        if is_personal:
            server_name = await _unique_personal_echo_name(
                db,
                # 与「我的 MCP」新建、接受分享共用同一份前缀规则：priv-<base36(user_id)>-
                f"{personal_server_name_prefix(owner_id)}echo",
                server_id,
            )
            remark = "个人 Echo 测试 MCP，用于验证本人调用链路的用户身份透传"
        else:
            server_name = ECHO_SERVER_NAME
            remark = "平台内置 Echo 测试 MCP，用于验证协议和用户身份透传"
        server = McpServer(
            id=server_id,
            server_name=server_name,
            remark=remark,
            sse_url=echo_url,
            auth_headers="{}",
            credential_mode="fixed_token_signed_user",
            fixed_token_encrypted=manager.encrypt_api_key(secrets.token_urlsafe(32)),
            user_assertion_enabled=True,
            user_assertion_header="X-Nanzi-User-Assertion",
            user_assertion_audience=f"mcp:{server_id}",
            user_assertion_key_id=f"echo-{uuid.uuid4().hex[:16]}",
            user_assertion_issuer="nanzi-platform",
            user_assertion_private_key_encrypted=manager.encrypt_api_key(
                generate_mcp_private_key_pem()
            ),
            enabled_status=1,
            scope=scope,
            user_id=owner_id,
        )
        db.add(server)
        tool_name = personal_echo_tool_name(server_name) if is_personal else ECHO_TOOL_NAME
        db.add(
            McpToolCache(
                id=tool_id,
                server_id=server_id,
                tool_name=tool_name,
                tool_description=ECHO_TOOL_DESCRIPTION,
                parameter_schema=echo_tool_schema(),
                is_published=True,
                is_available=True,
            )
        )
        # Echo 额外带一个「会逐步上报进度」的工具，用来零配置验收 MCP 进度流。
        # 平台与个人实例都要有：用户点哪个入口进来的都应该能验证，不该先分清两种 Echo。
        db.add(
            McpToolCache(
                id=slow_tool_id,
                server_id=server_id,
                tool_name=(
                    personal_echo_slow_tool_name(server_name)
                    if is_personal
                    else ECHO_SLOW_TOOL_NAME
                ),
                tool_description=ECHO_SLOW_TOOL_DESCRIPTION,
                parameter_schema=echo_slow_tool_schema(),
                is_published=True,
                is_available=True,
            )
        )
        # 发信验收工具。远端 echo 服务一直有它（`send_mail`），但这里只预置了
        # `echo` / `echo_slow` 两个，于是「刚建好的 Echo 只有 2 个工具、
        # 点一下「重新同步远端工具列表」才变成 3 个」——新建到手动同步之间，
        # 用户看到的清单是缺的，还会以为发信工具没做出来。
        # 预置成已发布：Echo 的全部工具都是「零配置就能用」的验收工具，
        # 漏一个不发，用户就得自己去发布一次。
        db.add(
            McpToolCache(
                id=mail_tool_id,
                server_id=server_id,
                tool_name=(
                    personal_echo_mail_tool_name(server_name)
                    if is_personal
                    else ECHO_MAIL_TOOL_NAME
                ),
                tool_description=ECHO_MAIL_TOOL_DESCRIPTION,
                parameter_schema=send_mail_tool_schema(),
                is_published=True,
                is_available=True,
            )
        )
    else:
        # 重新点击入口只恢复可用状态，不轮换既有的 Token / 私钥。
        if not is_personal:
            server.server_name = ECHO_SERVER_NAME
            server.remark = "平台内置 Echo 测试 MCP，用于验证协议和用户身份透传"
        server.sse_url = echo_url
        server.auth_headers = "{}"
        server.credential_mode = "fixed_token_signed_user"
        server.user_assertion_enabled = True
        server.user_assertion_header = "X-Nanzi-User-Assertion"
        server.user_assertion_audience = server.user_assertion_audience or f"mcp:{server_id}"
        server.user_assertion_key_id = server.user_assertion_key_id or f"echo-{uuid.uuid4().hex[:16]}"
        server.user_assertion_issuer = "nanzi-platform"
        server.enabled_status = 1
        server.scope = scope
        server.user_id = owner_id
        if not server.fixed_token_encrypted:
            server.fixed_token_encrypted = manager.encrypt_api_key(secrets.token_urlsafe(32))
        if not server.user_assertion_private_key_encrypted:
            server.user_assertion_private_key_encrypted = manager.encrypt_api_key(
                generate_mcp_private_key_pem()
            )

        tool_name = personal_echo_tool_name(server.server_name) if is_personal else ECHO_TOOL_NAME
        tool = (
            await db.execute(
                select(McpToolCache).where(
                    McpToolCache.server_id == server_id,
                    McpToolCache.tool_name == tool_name,
                )
            )
        ).scalar_one_or_none()
        if tool is None:
            # 任何一次改名（编辑平台 Echo、迁移历史个人 Echo）都会让工具标识与常量对不上。
            # tool_id 是这个实例的稳定标识：先按它兜底改名，避免同主键重复插入报 500。
            stale_tool = (
                await db.execute(
                    select(McpToolCache).where(
                        McpToolCache.server_id == server_id,
                        McpToolCache.id == tool_id,
                    )
                )
            ).scalar_one_or_none()
            if stale_tool is not None:
                stale_tool.tool_name = tool_name
                tool = stale_tool
                try:
                    from app.services.conversation_resource_service import (
                        ConversationResourceService,
                    )

                    await ConversationResourceService.rewrite_mcp_tool_name(
                        owner_id=owner_id,
                        tool_id=stale_tool.id,
                        new_name=tool_name,
                    )
                except Exception:  # noqa: BLE001
                    pass
        if tool is None and is_personal:
            # 兼容旧数据：上一版个人 Echo 复用了平台 Echo 的工具名，这里就地改名，
            # 否则平台/个人两个 Echo 同时存在时按名称查询会命中多行。
            legacy_tool = (
                await db.execute(
                    select(McpToolCache).where(
                        McpToolCache.server_id == server_id,
                        McpToolCache.tool_name == ECHO_TOOL_NAME,
                    )
                )
            ).scalar_one_or_none()
            if legacy_tool is not None:
                legacy_tool.tool_name = tool_name
                tool = legacy_tool
                # 已挂载的会话里存的是旧工具名，按工具缓存 id 精确纠名，用户不必重新勾选。
                try:
                    from app.services.conversation_resource_service import (
                        ConversationResourceService,
                    )

                    await ConversationResourceService.rewrite_mcp_tool_name(
                        owner_id=owner_id,
                        tool_id=legacy_tool.id,
                        new_name=tool_name,
                    )
                except Exception:  # noqa: BLE001
                    pass
        if tool is None:
            db.add(
                McpToolCache(
                    id=tool_id,
                    server_id=server_id,
                    tool_name=tool_name,
                    tool_description=ECHO_TOOL_DESCRIPTION,
                    parameter_schema=echo_tool_schema(),
                    is_published=True,
                    is_available=True,
                )
            )
        else:
            tool.tool_description = ECHO_TOOL_DESCRIPTION
            tool.parameter_schema = echo_tool_schema()
            tool.is_published = True
            tool.is_available = True

        # 幂等补齐：老环境重新点一次「创建 Echo 测试 MCP」就能拿到进度测试工具。
        slow_tool_name = (
            personal_echo_slow_tool_name(server.server_name)
            if is_personal
            else ECHO_SLOW_TOOL_NAME
        )
        slow_tool = (
            await db.execute(
                select(McpToolCache).where(
                    McpToolCache.server_id == server_id,
                    McpToolCache.tool_name == slow_tool_name,
                )
            )
        ).scalar_one_or_none()
        if slow_tool is None:
            # 与 echo 同一处理：服务被改过名之后，工具行还挂在固定主键上、名字是旧的。
            # 只按名字查不到就新增，会撞主键直接 500。先按 tool_id 认领回来改名。
            slow_stale = (
                await db.execute(
                    select(McpToolCache).where(
                        McpToolCache.server_id == server_id,
                        McpToolCache.id == slow_tool_id,
                    )
                )
            ).scalar_one_or_none()
            if slow_stale is not None:
                slow_stale.tool_name = slow_tool_name
                slow_tool = slow_stale
        if slow_tool is None:
            db.add(
                McpToolCache(
                    id=slow_tool_id,
                    server_id=server_id,
                    tool_name=slow_tool_name,
                    tool_description=ECHO_SLOW_TOOL_DESCRIPTION,
                    parameter_schema=echo_slow_tool_schema(),
                    is_published=True,
                    is_available=True,
                )
            )
        else:
            slow_tool.tool_description = ECHO_SLOW_TOOL_DESCRIPTION
            slow_tool.parameter_schema = echo_slow_tool_schema()
            slow_tool.is_published = True
            slow_tool.is_available = True

        # 同一个幂等补齐：老环境（Echo 只有 2 个工具时建的）重新点一次入口就能
        # 拿到发信工具，不用先去别处手动同步。
        mail_tool_name = (
            personal_echo_mail_tool_name(server.server_name)
            if is_personal
            else ECHO_MAIL_TOOL_NAME
        )
        mail_tool = (
            await db.execute(
                select(McpToolCache).where(
                    McpToolCache.server_id == server_id,
                    McpToolCache.tool_name == mail_tool_name,
                )
            )
        ).scalar_one_or_none()
        if mail_tool is None:
            # 与上面两个同一处理：服务改过名之后，工具行还挂在固定主键上、名字是旧的。
            mail_stale = (
                await db.execute(
                    select(McpToolCache).where(
                        McpToolCache.server_id == server_id,
                        McpToolCache.id == mail_tool_id,
                    )
                )
            ).scalar_one_or_none()
            if mail_stale is not None:
                mail_stale.tool_name = mail_tool_name
                mail_tool = mail_stale
        if mail_tool is None:
            db.add(
                McpToolCache(
                    id=mail_tool_id,
                    server_id=server_id,
                    tool_name=mail_tool_name,
                    tool_description=ECHO_MAIL_TOOL_DESCRIPTION,
                    parameter_schema=send_mail_tool_schema(),
                    is_published=True,
                    is_available=True,
                )
            )
        else:
            mail_tool.tool_description = ECHO_MAIL_TOOL_DESCRIPTION
            mail_tool.parameter_schema = send_mail_tool_schema()
            mail_tool.is_published = True
            mail_tool.is_available = True

    await db.commit()
    _clear_runtime_tool_cache()
    response = McpServerResponse.model_validate(server)
    # 三个工具：echo + echo_slow（进度验收）+ send_mail（发信验收）。
    # 这个数写死是有意的——Echo 是内置服务，清单由平台决定，与远端是否已同步无关。
    echo_tool_total = 3
    response.tool_count = echo_tool_total
    response.published_tool_count = echo_tool_total
    response.stale_tool_count = 0
    response.auth_headers_configured = mcp_auth_headers_configured(server)
    response.authorization_configured, response.masked_auth_headers = mcp_auth_headers_summary(server)
    return response

async def _server_response_with_counts(db: AsyncSession, server: McpServer) -> McpServerResponse:
    """把单条服务拼成与列表一致的响应（含三个工具计数）。

    分组更新只改一列，但前端拿返回值和列表项合并，计数必须照旧带上，
    否则卡片上的「已发布 N」会在改完分组后瞬间变成 0。
    """
    stmt = (
        select(
            func.sum(case((McpToolCache.is_available.is_(True), 1), else_=0)).label("available"),
            func.sum(case((McpToolCache.is_available.is_(False), 1), else_=0)).label("stale"),
            func.sum(
                case(
                    (
                        and_(
                            McpToolCache.is_available.is_(True),
                            McpToolCache.is_published.is_(True),
                        ),
                        1,
                    ),
                    else_=0,
                )
            ).label("published"),
        )
        .where(McpToolCache.server_id == server.id)
    )
    row = (await db.execute(stmt)).one()
    item = McpServerResponse.model_validate(server)
    item.tool_count = int(row.available or 0)
    item.stale_tool_count = int(row.stale or 0)
    item.published_tool_count = int(row.published or 0)
    # 待确认变更数同理：改分组/改配置只改一列，前端拿返回值合并列表项时，
    # 漏了它卡片上的紫色角标会瞬间消失，看起来像「刚探测过、已经没问题了」。
    pending_changes = (
        await db.execute(
            select(func.count())
            .select_from(McpToolDefinitionChange)
            .where(
                McpToolDefinitionChange.server_id == server.id,
                McpToolDefinitionChange.status == "pending",
            )
        )
    ).scalar()
    item.pending_change_count = int(pending_changes or 0)
    item.auth_headers_configured = mcp_auth_headers_configured(server)
    item.authorization_configured, item.masked_auth_headers = mcp_auth_headers_summary(server)
    return item


@router.put(
    "/servers/{server_id}/group",
    response_model=McpServerResponse,
    dependencies=[Depends(require_permission("element", "element:mcp_management:edit"))],
)
async def update_mcp_server_group(
    server_id: str,
    data: McpServerGroupUpdateRequest,
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key),
):
    """只改业务分组。

    刻意不复用 ``PUT /servers/{server_id}``：那条路会整表单覆盖、改名时迁移智能体的
    工具名引用、服务启用时还会触发一次远端 sync_tools。分组是纯导航字段，
    也不检查「服务是否可编辑」之外的东西——它不改变任何运行时行为。
    """
    server = (await db.execute(select(McpServer).where(McpServer.id == server_id))).scalar_one_or_none()
    if not server:
        raise HTTPException(status_code=404, detail="MCP 服务不存在")
    _ensure_known_server_scope(server)
    if server.scope == "global" and user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="只有系统管理员才能修改平台公共 MCP 服务的分组")
    if server.scope == "personal" and server.user_id != _get_user_id(user):
        raise HTTPException(status_code=403, detail="无法修改其他用户的私有 MCP 服务")

    server.group_name = normalize_group_name(data.group_name)
    await db.commit()
    await db.refresh(server)
    return await _server_response_with_counts(db, server)


@router.post("/servers", response_model=McpServerResponse, dependencies=[Depends(require_permission("element", "element:mcp_management:create"))])
async def create_mcp_server(
    data: McpServerWrite,
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key)
):
    is_admin = user.get("role") == "admin"
    target_scope = data.scope or "global"
    
    if target_scope == "global" and not is_admin:
        raise HTTPException(status_code=403, detail="只有系统管理员才能创建平台公共 MCP 服务")

    server_name = _normalized_server_name(data.server_name)
    if not server_name:
        raise HTTPException(status_code=400, detail="服务显示名称不能为空")
    # 新建一律要求 ASCII：名字会进「服务:工具」标识、探测地址与审计流水，
    # 中文/空格/全角在这些地方都要转义。存量名字不追溯（见 naming 模块说明）。
    try:
        server_name = validate_server_name_charset(server_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # The full tool identity is server_name:remote_tool_name, so the server
    # display name must be unique across all scopes.
    existing_name = await _find_server_with_name(db, server_name)
    if existing_name:
        raise HTTPException(status_code=400, detail=f"服务显示名称 '{server_name}' 已存在，请修改名称后保存")

    user_id = _get_user_id(user) if target_scope == "personal" else None
    server_id = str(uuid.uuid4())
    server_data = data.model_dump(exclude={"fixed_token", "authorization_enabled", "auth_headers_patch", "auth_source"})
    try:
        auth_headers = _parse_auth_headers(data.auth_headers)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    raw_authorization = next(
        (
            value
            for key, value in auth_headers.items()
            if str(key).strip().casefold() == "authorization"
        ),
        None,
    )
    if data.authorization_enabled is False or data.auth_source == "credential":
        _remove_header_case_insensitive(auth_headers, "Authorization")
    elif data.fixed_token:
        _remove_header_case_insensitive(auth_headers, "Authorization")
    elif data.authorization_enabled is True and not raw_authorization:
        raise HTTPException(status_code=400, detail="开启 Authorization 后请输入 Token")
    try:
        server_data["auth_headers"] = encrypt_mcp_auth_headers(auth_headers)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    server_data["server_name"] = server_name
    server_data["remark"] = _normalized_remark(data.remark)
    server_data["scope"] = target_scope
    server_data["user_id"] = user_id
    
    if data.fixed_token and data.authorization_enabled is not False and data.auth_source != "credential":
        server_data["fixed_token_encrypted"] = get_api_key_manager().encrypt_api_key(data.fixed_token)
    if data.user_assertion_enabled:
        server_data["user_assertion_audience"] = (
            data.user_assertion_audience or _default_user_assertion_audience(server_id)
        )
        server_data["user_assertion_issuer"] = "nanzi-platform"
        server_data["user_assertion_private_key_encrypted"] = get_api_key_manager().encrypt_api_key(
            generate_mcp_private_key_pem()
        )
        server_data["user_assertion_key_id"] = data.user_assertion_key_id or f"mcp-{uuid.uuid4().hex[:16]}"
    new_server = McpServer(id=server_id, **server_data)
    db.add(new_server)
    try:
        await db.commit()
    except Exception as e:
        await db.rollback()
        logger.error(f"Failed to commit new McpServer: {e}")
        raise HTTPException(status_code=400, detail="服务保存冲突，请检查服务名称是否重复")
    
    # Auto-sync tools immediately after creation
    try:
        await McpClientService.sync_tools(server_id, user_info=_mcp_user_context(user))
    except Exception as e:
        # 异常文本可能含凭据中心注入的 token 或内网响应体：本批已把 /sync、
        # /verify 的同类日志改成先脱敏再打，创建路径不能漏。
        from app.services.secrets.redact import redact_value

        logger.warning(
            "Initial sync failed for new server %s: %s",
            server_id,
            redact_value(str(e), where="MCP 新建后同步"),
        )

    tool_count = 0
    published_tool_count = 0
    stale_tool_count = 0
    owner_user_name = None
    owner_display_name = None
    if isinstance(db, AsyncSession):
        try:
            await db.refresh(new_server)
            synced_item = await _server_response_with_counts(db, new_server)
            tool_count = synced_item.tool_count
            published_tool_count = synced_item.published_tool_count
            stale_tool_count = synced_item.stale_tool_count
            owner_profiles = await _mcp_owner_profiles(
                db, {new_server.user_id} if new_server.user_id else set()
            )
            if new_server.user_id and int(new_server.user_id) in owner_profiles:
                owner_user_name, owner_display_name = owner_profiles[int(new_server.user_id)]
        except Exception as e:  # noqa: BLE001
            logger.debug("Refreshing newly created MCP server %s skipped: %s", server_id, e)

    authorization_configured, masked_auth_headers = mcp_auth_headers_summary(new_server)
    return {
        "server_name": server_name,
        "sse_url": data.sse_url,
        "enabled_status": data.enabled_status,
        "scope": target_scope,
        "user_id": user_id,
        "remark": server_data["remark"],
        "group_name": new_server.group_name,
        "credential_mode": data.credential_mode,
        "user_assertion_enabled": data.user_assertion_enabled,
        "user_assertion_header": data.user_assertion_header,
        "user_assertion_audience": server_data.get("user_assertion_audience"),
        "user_assertion_key_id": server_data.get("user_assertion_key_id"),
        "user_assertion_issuer": server_data.get("user_assertion_issuer"),
        "auth_headers_configured": mcp_auth_headers_configured(new_server),
        "authorization_configured": authorization_configured,
        "masked_auth_headers": masked_auth_headers,
        "id": server_id,
        "tool_count": tool_count,
        "published_tool_count": published_tool_count,
        "stale_tool_count": stale_tool_count,
        "last_sync_at": new_server.last_sync_at,
        "owner_user_name": owner_user_name,
        "owner_display_name": owner_display_name,
    }

@router.put("/servers/{server_id}", response_model=McpServerResponse, dependencies=[Depends(require_permission("element", "element:mcp_management:edit"))])
async def update_mcp_server(
    server_id: str,
    data: McpServerWrite,
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key)
):
    stmt = select(McpServer).where(McpServer.id == server_id)
    server = (await db.execute(stmt)).scalar_one_or_none()
    if not server: raise HTTPException(status_code=404, detail="Server not found")
    
    _ensure_known_server_scope(server)
    is_admin = user.get("role") == "admin"
    if server.scope == "global" and not is_admin:
        raise HTTPException(status_code=403, detail="只有系统管理员才能编辑平台公共 MCP 服务")
    if server.scope == "personal" and server.user_id != _get_user_id(user):
        raise HTTPException(status_code=403, detail="无法修改其他用户的私有 MCP 服务")

    server_name = _normalized_server_name(data.server_name)
    if not server_name:
        raise HTTPException(status_code=400, detail="服务显示名称不能为空")
    # 只在「名字确实被改动」时校验字符集：存量服务里有含空格/中文的历史名与平台 Echo
    # 的中文名，若无条件校验，改个备注都保存不了。
    if server.server_name != server_name:
        try:
            server_name = validate_server_name_charset(server_name, label="新的服务显示名称")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    duplicate_name = await _find_server_with_name(
        db,
        server_name,
        exclude_server_id=server_id,
    )
    if duplicate_name:
        raise HTTPException(status_code=400, detail=f"服务显示名称 '{server_name}' 已存在，请修改名称后保存")

    renamed_tools: list[tuple[str, str]] = []
    merged_tool_ids: list[str] = []
    rename_owner_id = server.user_id if server.scope == "personal" else None
    if server.server_name != server_name:
        renamed_tools = await _migrate_server_name_references(
            db, server_id, server.server_name, server_name, merged_tool_ids=merged_tool_ids
        )
    server.server_name = server_name
    server.sse_url = data.sse_url
    # 地址变更不再清空凭据：沿用已保存的 Token 与 Header；需要更换时在本次请求显式提供。
    _apply_mcp_auth_update(server, data)
    server.credential_mode = data.credential_mode
    server.user_assertion_enabled = data.user_assertion_enabled
    server.user_assertion_header = data.user_assertion_header
    if data.user_assertion_enabled:
        server.user_assertion_audience = (
            data.user_assertion_audience
            or server.user_assertion_audience
            or _default_user_assertion_audience(server_id)
        )
        server.user_assertion_key_id = data.user_assertion_key_id or server.user_assertion_key_id
        server.user_assertion_issuer = "nanzi-platform"
    else:
        server.user_assertion_audience = data.user_assertion_audience
        server.user_assertion_key_id = data.user_assertion_key_id
        server.user_assertion_issuer = data.user_assertion_issuer
    if data.user_assertion_enabled and not server.user_assertion_key_id:
        server.user_assertion_key_id = f"mcp-{uuid.uuid4().hex[:16]}"
    if data.user_assertion_enabled and not server.user_assertion_private_key_encrypted:
        server.user_assertion_private_key_encrypted = get_api_key_manager().encrypt_api_key(
            generate_mcp_private_key_pem()
        )
    server.enabled_status = data.enabled_status
    # 启用/禁用等局部更新可能不传 remark，避免误清空
    if "remark" in data.model_fields_set:
        server.remark = _normalized_remark(data.remark)
    # 分组同理：版本配置、凭据面板等表单根本不带 group_name，无条件赋值会悄悄清空分组
    if "group_name" in data.model_fields_set:
        server.group_name = data.group_name
    await db.commit()
    _clear_runtime_tool_cache()

    # 会话挂载（Redis）必须在 commit 之后同步：先改 Redis 再提交，一旦提交失败就会出现
    # 「库里还是旧名、会话里已经是新名」的错位，且刷新页面也无法自愈。
    if renamed_tools:
        try:
            await _sync_renamed_tools_to_conversations(
                renamed_tools,
                owner_id=rename_owner_id,
            )
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Syncing renamed tools to conversations failed for {server_id}: {e}")
    if merged_tool_ids:
        try:
            from app.services.conversation_resource_service import ConversationResourceService

            await ConversationResourceService.remove_mcp_tools(
                owner_id=rename_owner_id,
                tool_ids=merged_tool_ids,
            )
        except Exception as e:  # noqa: BLE001
            logger.warning(
                f"Removing merged tools from conversations failed for {server_id}: {e}"
            )

    # 会话在建立时缓存了 sse_url 与解密后的 Header，唯一兜底是 300s 空闲回收；
    # 改了地址 / Token / 断言配置后必须先淘汰，否则接下来的同步与调用还在用旧连接。
    try:
        await McpClientService.evict_session(server_id)
    except Exception as e:
        logger.warning(f"Evicting session failed during update for server {server_id}: {e}")

    # Only enabled servers should be synchronized. Syncing a disabled server
    # would mark it enabled again inside McpClientService.sync_tools().
    if server.enabled_status == 1:
        try:
            await McpClientService.sync_tools(server_id, user_info=_mcp_user_context(user))
        except Exception as e:
            from app.services.secrets.redact import redact_value

            logger.warning(
                "Sync failed during update for server %s: %s",
                server_id,
                redact_value(str(e), where="MCP 编辑后同步"),
            )
    
    # sync_tools 在独立会话中更新了 last_sync_at 与工具表；真实 AsyncSession 上先 refresh，
    # 兼容仅 mock execute/commit 的单元测试假对象，并保留 response_data 完整字段与计数查询。
    if isinstance(db, AsyncSession):
        try:
            await db.refresh(server)
        except Exception as e:  # noqa: BLE001
            logger.debug("Refreshing updated MCP server %s skipped: %s", server_id, e)

    # Return with updated counts
    count_stmt = select(func.count(McpToolCache.id)).where(McpToolCache.server_id == server_id)
    total = (await db.execute(count_stmt.where(McpToolCache.is_available == True))).scalar() or 0
    stale_stmt = select(func.count(McpToolCache.id)).where(
        McpToolCache.server_id == server_id,
        McpToolCache.is_available == False,
    )
    stale = (await db.execute(stale_stmt)).scalar() or 0
    pub_stmt = select(func.count(McpToolCache.id)).where(
        McpToolCache.server_id == server_id,
        McpToolCache.is_available == True,
        McpToolCache.is_published == True,
    )
    pub = (await db.execute(pub_stmt)).scalar() or 0

    response_data = data.model_dump(exclude={"fixed_token", "auth_headers", "auth_source"})
    response_data["server_name"] = server_name
    response_data["remark"] = server.remark
    response_data["user_assertion_audience"] = server.user_assertion_audience
    response_data["user_assertion_key_id"] = server.user_assertion_key_id
    response_data["user_assertion_issuer"] = server.user_assertion_issuer
    response_data["group_name"] = server.group_name
    response_data["auth_headers_configured"] = mcp_auth_headers_configured(server)
    response_data["authorization_configured"], response_data["masked_auth_headers"] = (
        mcp_auth_headers_summary(server)
    )
    pending_changes = (
        await db.execute(
            select(func.count())
            .select_from(McpToolDefinitionChange)
            .where(
                McpToolDefinitionChange.server_id == server_id,
                McpToolDefinitionChange.status == "pending",
            )
        )
    ).scalar()
    return {
        **response_data,
        "id": server_id,
        "scope": server.scope,
        "user_id": server.user_id,
        "tool_count": total,
        "published_tool_count": pub,
        "stale_tool_count": stale,
        "pending_change_count": int(pending_changes or 0),
        "last_sync_at": server.last_sync_at,
        "last_probe_at": server.last_probe_at,
        "last_probe_status": server.last_probe_status,
        "probe_failure_count": int(server.probe_failure_count or 0),
        "last_probe_error": server.last_probe_error,
    }

@router.delete("/servers/{server_id}", dependencies=[Depends(require_permission("element", "element:mcp_management:delete"))])
async def delete_mcp_server(
    server_id: str,
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key)
):
    stmt = select(McpServer).where(McpServer.id == server_id)
    server = (await db.execute(stmt)).scalar_one_or_none()
    if not server: raise HTTPException(status_code=404, detail="Server not found")

    is_admin = user.get("role") == "admin"
    _ensure_known_server_scope(server)
    if server.scope == "global" and not is_admin:
        raise HTTPException(status_code=403, detail="只有系统管理员才能删除平台公共 MCP 服务")
    if server.scope == "personal" and server.user_id != _get_user_id(user):
        raise HTTPException(status_code=403, detail="无法删除其他用户的私有 MCP 服务")

    # 先把该服务的工具名/工具 id 留下来：缓存行删除后，智能体版本里的旧引用就成了
    # 「运行时解析不到、UI 里也看不到」的幽灵配置，用户连取消勾选的入口都没有；
    # 会话资源里挂着的清单同理（Redis 侧，必须按 id 单独摘）。
    cached_rows = (
        await db.execute(
            select(McpToolCache.id, McpToolCache.tool_name).where(
                McpToolCache.server_id == server_id
            )
        )
    ).all()
    tool_names = {row[1] for row in cached_rows if row[1]}
    tool_ids = [row[0] for row in cached_rows if row[0]]

    # 1. Cascade delete associated tools first
    await db.execute(delete(McpToolCache).where(McpToolCache.server_id == server_id))
    
    # 2. Delete the server itself
    await db.execute(delete(McpServer).where(McpServer.id == server_id))

    # 2.1 凭据绑定是外部表、无外键，必须显式清（与工具/脚本删除同一口径）
    from app.services.secrets import center as secret_center

    await secret_center.detach_consumer(
        db, consumer_type="mcp_server", consumer_id=server_id
    )

    # 3. 同步剔除智能体版本里的死引用：与「清理远端已删除工具」同一口径，
    #    放在同一事务里，避免出现「服务没了、引用还在」的半成品状态。
    affected_agent_versions = await prune_agent_versions_by_names(db, tool_names)

    await db.commit()
    _clear_runtime_tool_cache()
    try:
        await McpClientService.evict_session(server_id)
    except Exception as e:
        logger.warning(f"Evicting session failed during delete for server {server_id}: {e}")

    # Redis 侧的会话挂载放在 commit 之后：库已经落定，摘除失败也只是「残留可重试」，
    # 提前摘除则可能在提交失败时把用户的挂载白丢一次。
    try:
        from app.services.conversation_resource_service import ConversationResourceService

        await ConversationResourceService.remove_mcp_tools(
            owner_id=server.user_id if server.scope == "personal" else None,
            tool_ids=tool_ids,
        )
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Purge conversation mounts failed for server {server_id}: {e}")

    return {
        "message": "Server and associated tools deleted",
        "removed_tool_names": sorted(tool_names),
        "affected_agent_versions": affected_agent_versions,
    }

@router.delete(
    "/servers/{server_id}/stale-tools",
    dependencies=[Depends(require_permission("element", "element:mcp_management:delete"))],
)
async def cleanup_mcp_server_stale_tools(
    server_id: str,
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key),
):
    """清理该服务下「远端已删除」的工具缓存，并从智能体版本里剔除死引用。

    与删除服务不同：这里不删服务本身，也不动出站调用审计（审计表对
    ``sys_mcp_servers`` 是 ``ondelete=CASCADE``，删服务会连带清空历史）。
    """
    server = (
        await db.execute(select(McpServer).where(McpServer.id == server_id))
    ).scalar_one_or_none()
    if not server:
        raise HTTPException(status_code=404, detail="Server not found")
    _ensure_server_control_access(server, user)

    result = await cleanup_stale_tools(
        db,
        server_id,
        owner_id=server.user_id if server.scope == "personal" else None,
    )
    if result["removed_count"] == 0:
        return {
            "status": "success",
            "message": "没有需要清理的远端已删除工具",
            **result,
        }

    _clear_runtime_tool_cache()
    message = f"已清理 {result['removed_count']} 个远端已删除的工具"
    if result["affected_agent_versions"]:
        message += f"，并从 {result['affected_agent_versions']} 个智能体版本配置中移除了对应引用"
    return {"status": "success", "message": message, **result}


@router.post("/servers/{server_id}/sync", dependencies=[Depends(require_permission("element", "element:mcp_management:sync"))])
async def sync_mcp_tools(
    server_id: str,
    force: bool = Query(False, description="远端返回 0 个工具时仍强制应用（需显式确认）"),
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key)
):
    stmt = select(McpServer).where(McpServer.id == server_id)
    server = (await db.execute(stmt)).scalar_one_or_none()
    if not server: raise HTTPException(status_code=404, detail="Server not found")

    is_admin = user.get("role") == "admin"
    _ensure_known_server_scope(server)
    if server.scope == "global" and not is_admin:
        raise HTTPException(status_code=403, detail="只有系统管理员才能同步平台公共 MCP 服务")
    if server.scope == "personal" and server.user_id != _get_user_id(user) and not is_admin:
        raise HTTPException(status_code=403, detail="无法同步其他用户的私有 MCP 服务")

    if user.get("role") != "admin":
        await enforce_mcp_management_rate_limit(_get_user_id(user), "sync")
    try:
        sync_result = await McpClientService.sync_tools(
            server_id, user_info=_mcp_user_context(user), force=force
        ) or {}
        _clear_runtime_tool_cache()
        stale_unpublished = int(sync_result.get("stale_unpublished", 0))
        return {
            "status": "success",
            "message": (
                f"工具同步成功，已标记 {int(sync_result.get('remote_deleted_count', 0))} 个远端已删除工具"
                if sync_result.get("remote_deleted_count")
                else "工具同步成功"
            ),
            "stale_unpublished": stale_unpublished,
            "remote_deleted_count": int(sync_result.get("remote_deleted_count", 0)),
        }
    except McpSyncGuardError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except McpCredentialDeniedError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as e:
        from app.services.secrets.redact import redact_value

        safe_err = str(redact_value(str(e), where="MCP 工具同步"))
        logger.warning(
            "MCP sync failed for server %s: %s: %s",
            server_id,
            type(e).__name__,
            safe_err,
        )
        raise HTTPException(
            status_code=502,
            detail="工具同步失败：请检查远端服务状态与认证配置",
        )

@router.get("/servers/{server_id}/usage", response_model=McpServerUsageResponse)
async def get_mcp_server_usage(
    server_id: str,
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key),
):
    server_stmt = select(McpServer).where(McpServer.id == server_id)
    server = (await db.execute(server_stmt)).scalar_one_or_none()
    if not server:
        raise HTTPException(status_code=404, detail="Server not found")

    # 公共服务的绑定智能体清单属于管理信息；与写操作同口径：公共仅 admin、个人仅 owner/admin。
    _ensure_server_control_access(server, user)

    tool_rows = (
        await db.execute(
            select(McpToolCache.tool_name, McpToolCache.is_published).where(
                McpToolCache.server_id == server_id
            )
        )
    ).all()
    all_tool_names = {row[0] for row in tool_rows if row[0]}
    published_tool_names = {row[0] for row in tool_rows if row[0] and row[1]}

    # tools 是 JSON；先在 SQL 侧按「服务名前缀」粗筛，避免把全平台所有版本配置
    # （可能很大）都拉进 Python 再过滤。CAST 成文本在 MySQL/PG 都可用，误匹配只多不少，
    # 后续 _configured_tool_names 仍会精确判定。
    version_rows = (
        await db.execute(
            select(AIAgentVersion, AIAgent)
            .join(AIAgent, AIAgent.id == AIAgentVersion.agent_id)
            .where(
                _mcp_tool_payload_filter(server.server_name, all_tool_names)
            )
        )
    ).all()

    usage_by_agent: Dict[str, Dict[str, Any]] = {}
    bound_version_count = 0
    for version, agent in version_rows:
        matched_tool_names = _configured_tool_names(version.tools) & all_tool_names
        if not matched_tool_names:
            continue

        bound_version_count += 1
        item = usage_by_agent.setdefault(
            agent.id,
            {
                "id": agent.id,
                "name": agent.name,
                "display_name": agent.display_name or agent.name,
                "is_enabled": bool(agent.is_enabled),
                "active": False,
                "version_count": 0,
            },
        )
        item["version_count"] += 1
        if (
            agent.is_enabled
            and str(version.status or "").upper() == "PUBLISHED"
            and matched_tool_names & published_tool_names
        ):
            item["active"] = True

    agents = sorted(
        usage_by_agent.values(),
        key=lambda item: (not item["active"], item["display_name"] or item["name"]),
    )
    return {
        "server_id": server_id,
        "bound_agent_count": len(agents),
        "active_agent_count": sum(1 for item in agents if item["active"]),
        "bound_version_count": bound_version_count,
        "agents": agents,
    }

@router.get("/servers/{server_id}/tools", response_model=List[McpToolResponseWithUsage])
async def list_mcp_server_tools(
    server_id: str,
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key)
):
    server_stmt = select(McpServer).where(McpServer.id == server_id)
    server = (await db.execute(server_stmt)).scalar_one_or_none()
    if not server:
        raise HTTPException(status_code=404, detail="Server not found")
    # 工具清单含参数 Schema 与发布状态：平台服务对登录用户只读开放（平台 MCP 页签
    # 对所有人可见），个人服务仍只给本人/管理员。执行与发布另有 element 码约束。
    _ensure_server_read_access(server, user)

    stmt = select(McpToolCache).where(McpToolCache.server_id == server_id)
    tools = (await db.execute(stmt)).scalars().all()
    
    v_stmt = select(AIAgentVersion.agent_id, AIAgentVersion.tools).where(
        _mcp_tool_payload_filter(
            server.server_name, [tool.tool_name for tool in tools]
        )
    )
    version_rows = (await db.execute(v_stmt)).all()

    # 徽标写的是“被智能体引用”，按 agent 去重；旧实现按版本计数，同一智能体多版本会虚高。
    usage_by_tool: Dict[str, set[str]] = {}
    for agent_id, tool_config in version_rows:
        for name in _configured_tool_names(tool_config):
            usage_by_tool.setdefault(name, set()).add(str(agent_id))

    res = []
    for t in tools:
        item = McpToolResponseWithUsage.model_validate(t)
        item.usage_count = len(usage_by_tool.get(t.tool_name, set()))
        res.append(item)
    return res

class ToolExecutionRequest(BaseModel):
    arguments: Dict[str, Any]

@router.post("/tools/{tool_id}/execute", dependencies=[Depends(require_permission("element", "element:mcp_management:execute"))])
async def execute_mcp_tool(
    tool_id: str,
    req: ToolExecutionRequest,
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key)
):
    stmt = select(McpToolCache).where(McpToolCache.id == tool_id)
    tool = (await db.execute(stmt)).scalar_one_or_none()
    if not tool: raise HTTPException(status_code=404, detail="Tool not found")

    server_stmt = select(McpServer).where(McpServer.id == tool.server_id)
    server = (await db.execute(server_stmt)).scalar_one_or_none()
    if not server:
        raise HTTPException(status_code=404, detail="Server not found")
    _ensure_server_control_access(server, user)
    if user.get("role") != "admin":
        await enforce_mcp_management_rate_limit(_get_user_id(user), "execute")
    if server.enabled_status != 1:
        raise HTTPException(status_code=409, detail="MCP 服务已禁用，无法执行工具")
    if not tool.is_available:
        raise HTTPException(status_code=409, detail="工具已被远端 MCP 服务删除，无法执行")
    if not tool.is_published:
        raise HTTPException(status_code=409, detail="工具尚未发布，无法执行")

    mcp_auth = {
        "user_assertion_sent": False,
        "header": None,
        "value_masked": None,
        "audience": None,
        "issuer": None,
        "key_id": None,
    }
    from app.utils.context import current_user_info

    # 非签名分支走 McpToolFactory（只读 AgentContext / current_user_info），不设这层
    # ContextVar 时 HTTP 测试台路由会让用户级绑定和 user.* 规则拿不到当前用户。
    user_ctx_token = current_user_info.set(user)
    try:
        # 凭据参数注入要在**两种分支之前**做：签名模式下走的是
        # `call_remote_tool`，它绕过了 McpToolFactory，不注入的话
        # 声明成凭据的参数永远是空的（测试台会看到 {"arguments": {}}）。
        from app.services.secrets.injection import (
            apply_mcp_arg_bindings,
            denial_hint,
            denial_text,
        )
        from app.services.secrets.locator import choice_field
        from app.services.ai.tools.mcp_factory import credential_param_names

        arguments = dict(req.arguments or {})
        arg_denials: dict[str, str | None] = {}
        arguments = await apply_mcp_arg_bindings(
            tool, arguments, user_info=user, denials=arg_denials
        )
        # 编号字段仅供凭据定位使用，绝不能传给远端 MCP，且需在两个分支前统一剥除
        for _name in credential_param_names(tool):
            arguments.pop(choice_field(_name), None)
        if arg_denials:
            # denials 存的是**原始 code**，必须过 denial_text()——直接拼进去
            # 会把 denied_by_host 这种内部常量抛到界面上。
            detail = "；".join(
                f"{slot.split(':')[-1]}（{denial_text(why)}）"
                for slot, why in arg_denials.items()
            )
            hints: list[str] = []
            for why in arg_denials.values():
                hint = denial_hint(why)
                if hint and hint not in hints:
                    hints.append(hint)
            message = f"凭据参数缺失（{detail}）"
            if hints:
                message += "。" + "；".join(hints)
            raise HTTPException(status_code=400, detail=message)

        # 上下文属性参数注入：与凭据参数同样在两种分支之前执行，缺值直接返回 400 明确提示。
        from app.services.ai.tools.mcp_factory import apply_mcp_context_params
        from app.services.ai.tools.user_placeholders import UserPlaceholderError

        try:
            arguments = apply_mcp_context_params(tool, arguments, user_info=user)
        except (UserPlaceholderError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        test_user_info = {
            key: user.get(key)
            for key in (
                "user_id",
                "user_name",
                "real_name",
                "email",
                "dept_code",
                "org_path",
                "extra_data",
            )
            if user.get(key) is not None
        }
        raw_tool_name = tool.tool_name.split(":", 1)[-1]
        signed_user_mode = bool(server.user_assertion_enabled)
        if signed_user_mode:
            result = await McpClientService.call_remote_tool(
                server_id=tool.server_id,
                tool_name=raw_tool_name,
                arguments=arguments,
                user_info=test_user_info,
                agent_info={
                    "agent_id": "mcp-tool-tester",
                    "agent_name": "MCP 工具测试台",
                },
                request_id=str(uuid.uuid4()),
            )
            mcp_auth = {
                "user_assertion_sent": True,
                "header": server.user_assertion_header or "X-Nanzi-User-Assertion",
                "value_masked": "********",
                "audience": server.user_assertion_audience,
                "issuer": server.user_assertion_issuer or "nanzi-platform",
                "key_id": server.user_assertion_key_id,
            }
        else:
            # 非签名分支同样走 call_remote_tool：前面已完成参数注入与 choice_field 剥离，
            # 避免经由 McpToolFactory 二次执行 apply_mcp_arg_bindings 产生双倍解密与双份流水
            result = await McpClientService.call_remote_tool(
                server_id=tool.server_id,
                tool_name=raw_tool_name,
                arguments=arguments,
                user_info=test_user_info,
                agent_info={
                    "agent_id": "mcp-tool-tester",
                    "agent_name": "MCP 工具测试台",
                },
                request_id=str(uuid.uuid4()),
            )
        return {"status": "success", "result": result, "mcp_auth": mcp_auth}
    except HTTPException:
        # 凭据缺失之类的 4xx 是**我们**给的结论，别被下面的兜底改成 502
        raise
    except Exception as e:
        # 远程执行失败必须是错误状态，不能 HTTP 200 返回 status=error：否则监控/调用方
        # 会把失败当成功。先脱敏再限长，避免敏感信息被截断或回传给前端。
        from app.services.secrets.redact import redact_value

        safe_error = str(redact_value(str(e), where="MCP工具执行异常"))
        # **不打堆栈**：``safe_error`` 已经把关键信息（类型 + 脱敏后的消息）给全了，
        # 而 ``exc_info=True`` 打的是原始异常对象的 traceback，最后一行是**未脱敏**
        # 的异常消息。凭据中心注入的 token 可能就在那句话里，等于把脱敏白做了。
        logger.warning(
            "MCP tool test execution failed for server %s tool %s: %s: %s",
            tool.server_id,
            tool.tool_name,
            type(e).__name__,
            safe_error,
        )
        raise HTTPException(
            status_code=502,
            detail=f"MCP 工具执行失败: {safe_error[:500]}",
        ) from e
    finally:
        current_user_info.reset(user_ctx_token)

@router.get("/tools/{tool_id}/curl")
async def get_mcp_tool_curl(
    tool_id: str,
    arguments: Optional[str] = Query(
        None,
        description="已填好的参数（JSON 文本），用于生成更贴近实际调用的请求体",
    ),
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key),
) -> Dict:
    """生成可直接复制执行的 curl 片段。

    只读：不发起任何远端调用，也不回显真实令牌与私钥——用户断言按调用实时签发，
    静态值抄出去必然过期，所以片段里只给占位符与说明。
    """
    stmt = select(McpToolCache).where(McpToolCache.id == tool_id)
    tool = (await db.execute(stmt)).scalar_one_or_none()
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found")

    server = (
        await db.execute(select(McpServer).where(McpServer.id == tool.server_id))
    ).scalar_one_or_none()
    if not server:
        raise HTTPException(status_code=404, detail="Server not found")
    _ensure_server_control_access(server, user)

    parsed_arguments: Dict[str, Any] = {}
    if arguments:
        try:
            candidate = json.loads(arguments)
        except json.JSONDecodeError as exc:
            raise HTTPException(
                status_code=400,
                detail=f"arguments 不是合法 JSON: {exc.msg}",
            ) from exc
        if isinstance(candidate, dict):
            parsed_arguments = candidate

    from app.services.ai.tools.mcp_factory import context_param_map

    ctx_params = context_param_map(tool)
    if ctx_params:
        for param_name, expr in ctx_params.items():
            parsed_arguments.setdefault(param_name, f"<CONTEXT:{expr}>")

    snippet = build_mcp_curl_snippet(
        server,
        str(tool.tool_name).split(":", 1)[-1],
        parsed_arguments,
        # 当前操作者的上下文：{user.xxx} 的 Header 展开后直接写进片段
        user_info=_header_user_context(user),
    )
    if ctx_params:
        ctx_summary = "、".join(f"{k}={v}" for k, v in ctx_params.items())
        snippet["notes"] = [
            *snippet.get("notes", []),
            f"上下文属性参数（{ctx_summary}）在此处以 <CONTEXT:...> 占位，平台实际调用时会按当前登录用户自动替换为真实值。",
        ]
    return snippet


class ToolCredentialParamsRequest(BaseModel):
    """声明工具上哪些参数的值由凭据中心提供。"""

    params: List[str] = Field(default_factory=list)


class ToolContextParamsRequest(BaseModel):
    """声明工具上哪些参数的值由用户上下文属性自动注入（参数名 -> ``{user.xxx}``）。"""

    params: Dict[str, str] = Field(default_factory=dict)


def validate_and_clean_context_params(
    tool: McpToolCache,
    mapping: Dict[str, Any],
    *,
    credential_names: Optional[set[str]] = None,
) -> Dict[str, str]:
    """校验并规范化 MCP 工具的 ``context_params`` 映射。

    与 ``_sync_mcp_credential_params`` 和 ``PUT /tools/{tool_id}/context-params`` 共用，
    确保两处校验口径完全一致：
    - 参数名必须存在于工具 ``parameter_schema.properties`` 中；
    - 目标参数类型必须为标量（字符串/数字/布尔）；
    - 属性表达式必须是单一的 ``{user.<key>}`` 且 ``<key>`` 不能是敏感字段；
    - 不能与 ``credential_names`` 重名（同一参数不可既走凭据又走上下文属性）。
    """
    from app.services.ai.tools.user_placeholders import parse_single_user_placeholder

    if not isinstance(mapping, dict):
        raise HTTPException(status_code=400, detail="上下文属性参数配置必须是对象（参数名 -> 属性变量）")

    try:
        schema = json.loads(tool.parameter_schema or "{}")
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=(
                f"工具 {getattr(tool, 'tool_name', getattr(tool, 'id', '?'))} 的参数定义读不出来"
                f"（{exc}），先同步一次工具再保存"
            ),
        ) from exc
    props: Dict[str, Any] = {}
    if isinstance(schema, dict):
        if isinstance(schema.get("properties"), dict):
            props = schema["properties"]
        else:
            _meta = {"type", "required", "$schema", "properties", "description", "title"}
            props = {
                str(k): v
                for k, v in schema.items()
                if isinstance(v, dict) and str(k) not in _meta
            }
    cred_set = credential_names or set()

    cleaned: Dict[str, str] = {}
    for raw_name, raw_expr in mapping.items():
        name = str(raw_name or "").strip()
        if not name:
            continue
        if name not in props:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"参数 {name} 不在工具 {getattr(tool, 'tool_name', getattr(tool, 'id', '?'))} "
                    "的参数定义里（远端可能改了参数名，请先同步工具）"
                ),
            )
        if name in cred_set:
            raise HTTPException(
                status_code=400,
                detail=f"参数 {name} 已配置为由凭据提供，不能同时设为上下文属性",
            )
        if not accepts_credential_value(props[name]):
            declared = _unwrapped_param_type(props[name])
            raise HTTPException(
                status_code=400,
                detail=(
                    f"参数 {name} 的类型是 {declared}，上下文属性只能注入字符串、数字、布尔类型参数。"
                    "对象/数组这类参数请让模型填写。"
                ),
            )
        attr_key = parse_single_user_placeholder(raw_expr)
        if not attr_key:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"参数 {name} 的上下文属性不合法（{raw_expr!r}）："
                    "必须选择单一的非敏感用户属性（如 {user.user_name}、{user.email}）"
                ),
            )
        cleaned[name] = f"{{user.{attr_key}}}"
    return cleaned


@router.put(
    "/tools/{tool_id}/context-params",
    dependencies=[Depends(require_permission("element", "element:mcp_management:publish"))],
)
async def set_tool_context_params(
    tool_id: str,
    payload: ToolContextParamsRequest,
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key),
) -> Dict:
    """设置 / 清空 MCP 工具的「上下文属性」自动注入参数映射。"""
    tool = (
        await db.execute(select(McpToolCache).where(McpToolCache.id == tool_id))
    ).scalar_one_or_none()
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found")

    server = (
        await db.execute(select(McpServer).where(McpServer.id == tool.server_id))
    ).scalar_one_or_none()
    if not server:
        raise HTTPException(status_code=404, detail="Server not found")
    _ensure_server_control_access(server, user)

    existing_creds: set[str] = set()
    try:
        parsed_creds = json.loads(tool.credential_params or "[]")
        if isinstance(parsed_creds, list):
            existing_creds = {str(x).strip() for x in parsed_creds if str(x).strip()}
    except ValueError:
        existing_creds = set()

    cleaned = validate_and_clean_context_params(
        tool,
        payload.params,
        credential_names=existing_creds,
    )

    await db.execute(
        update(McpToolCache)
        .where(McpToolCache.id == tool_id)
        .values(context_params=json.dumps(cleaned, ensure_ascii=False) if cleaned else None)
    )
    await db.commit()
    _clear_runtime_tool_cache()
    return {"status": "success", "context_params": cleaned}


@router.put(
    "/tools/{tool_id}/credential-params",
    dependencies=[Depends(require_permission("element", "element:mcp_management:publish"))],
)
async def set_tool_credential_params(
    tool_id: str,
    payload: ToolCredentialParamsRequest,
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key),
) -> Dict:
    """标记 / 取消标记「这个参数的值从凭据中心取」。

    标记后该参数从**模型可见**的参数列表里消失，运行时按
    ``arg:<短工具名>:<参数名>`` 槽位注入。所以只接受 schema 里真实存在的参数名，
    拼错一个就等于声明了一个永远不会被填的参数。
    """
    tool = (
        await db.execute(select(McpToolCache).where(McpToolCache.id == tool_id))
    ).scalar_one_or_none()
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found")

    server = (
        await db.execute(select(McpServer).where(McpServer.id == tool.server_id))
    ).scalar_one_or_none()
    if not server:
        raise HTTPException(status_code=404, detail="Server not found")
    _ensure_server_control_access(server, user)

    try:
        schema = json.loads(tool.parameter_schema or "{}")
    except ValueError:
        schema = {}
    props = (schema.get("properties") or {}) if isinstance(schema, dict) else {}

    cleaned: List[str] = []
    for name in payload.params:
        name = str(name or "").strip()
        if not name:
            continue
        if name not in props:
            raise HTTPException(
                status_code=400,
                detail=f"参数 {name} 不在这个工具的参数定义里（远端可能改了参数名，请先同步工具）",
            )
        if not accepts_credential_value(props[name]):
            declared = props[name].get("type") if isinstance(props[name], dict) else None
            raise HTTPException(
                status_code=400,
                detail=(
                    f"参数 {name} 的类型是 {declared}，凭据只能提供字符串、数字、布尔。"
                    "对象/数组这类参数请让模型填，或改由 MCP 服务端固定配置。"
                ),
            )
        if name not in cleaned:
            cleaned.append(name)

    # 保持互斥：本次声明为凭据的参数如果原本在 context_params 中，自动剔除
    next_context_params: Optional[str] = tool.context_params
    if cleaned and tool.context_params:
        try:
            parsed_ctx = json.loads(tool.context_params)
        except ValueError:
            parsed_ctx = {}
        if isinstance(parsed_ctx, dict):
            kept_ctx = {k: v for k, v in parsed_ctx.items() if k not in set(cleaned)}
            next_context_params = (
                json.dumps(kept_ctx, ensure_ascii=False) if kept_ctx else None
            )

    await db.execute(
        update(McpToolCache)
        .where(McpToolCache.id == tool_id)
        .values(
            credential_params=json.dumps(cleaned, ensure_ascii=False) if cleaned else None,
            context_params=next_context_params,
        )
    )
    await db.commit()
    # 工具定义变了（参数被剔除），运行时的工具缓存必须重建，否则模型还会看到旧 schema
    _clear_runtime_tool_cache()
    return {"status": "success", "credential_params": cleaned}


@router.put("/tools/{tool_id}/publish", dependencies=[Depends(require_permission("element", "element:mcp_management:publish"))])
async def toggle_tool_publish(
    tool_id: str,
    published: bool,
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key)
) -> Dict:
    tool_stmt = select(McpToolCache).where(McpToolCache.id == tool_id)
    tool = (await db.execute(tool_stmt)).scalar_one_or_none()
    if not tool: raise HTTPException(status_code=404, detail="Tool not found")

    server_stmt = select(McpServer).where(McpServer.id == tool.server_id)
    server = (await db.execute(server_stmt)).scalar_one_or_none()
    if not server:
        raise HTTPException(status_code=404, detail="Server not found")
    _ensure_server_control_access(server, user)
    if server.enabled_status != 1:
        raise HTTPException(status_code=409, detail="MCP 服务已禁用，无法修改工具发布状态")
    if not tool.is_available:
        raise HTTPException(status_code=409, detail="远端已删除的工具不能发布或下线")

    stmt = update(McpToolCache).where(McpToolCache.id == tool_id).values(is_published=published)
    await db.execute(stmt)
    await db.commit()
    _clear_runtime_tool_cache()
    return {"status": "success", "is_published": published}


@router.get("/servers/{server_id}/outbound-logs")
async def get_mcp_server_outbound_logs(
    server_id: str,
    tool_name: Optional[str] = None,
    status: Optional[str] = None,
    range: str = "7d",
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key),
) -> Dict[str, Any]:
    server_stmt = select(McpServer).where(McpServer.id == server_id)
    server = (await db.execute(server_stmt)).scalar_one_or_none()
    if not server:
        raise HTTPException(status_code=404, detail="Server not found")

    # 调用流水含工具入参/出参与调用人；公共服务的审计只给 admin，个人服务只给 owner/admin。
    _ensure_server_control_access(server, user)

    from datetime import datetime, timedelta
    now = datetime.utcnow()
    start_time: Optional[datetime]
    if range == "all":
        start_time = None
    elif range == "24h":
        start_time = now - timedelta(hours=24)
    elif range == "30d":
        start_time = now - timedelta(days=30)
    else:
        start_time = now - timedelta(days=7)

    base_filters = [McpOutboundAuditLog.server_id == server_id]
    if start_time is not None:
        base_filters.append(McpOutboundAuditLog.created_at >= start_time)

    filters = list(base_filters)
    if tool_name:
        # 与全平台日志同一口径：库里存的是裸工具名，但用户常按片段搜索，
        # 精确匹配会让「输一半」看起来像没日志。
        filters.append(McpOutboundAuditLog.tool_name.ilike(f"%{tool_name}%"))
    if status and status != "all":
        filters.append(McpOutboundAuditLog.status == status)

    # 聚合指标计算
    summary_stmt = select(
        func.count().label("total"),
        func.sum(case((McpOutboundAuditLog.status == "success", 1), else_=0)).label("success_count"),
        func.sum(case((McpOutboundAuditLog.status != "success", 1), else_=0)).label("failed_count"),
        func.avg(McpOutboundAuditLog.latency_ms).label("avg_latency"),
    ).where(*base_filters)

    summary_row = (await db.execute(summary_stmt)).one()
    total_calls = summary_row.total or 0
    success_calls = int(summary_row.success_count or 0)
    failed_calls = int(summary_row.failed_count or 0)
    avg_latency = round(float(summary_row.avg_latency or 0), 1)
    success_rate = round((success_calls / total_calls * 100), 1) if total_calls > 0 else 100.0

    # 分页流水查询
    count_stmt = select(func.count()).select_from(McpOutboundAuditLog).where(*filters)
    filtered_total = (await db.execute(count_stmt)).scalar() or 0

    logs_stmt = (
        select(McpOutboundAuditLog)
        .where(*filters)
        .order_by(McpOutboundAuditLog.created_at.desc())
        .offset((max(1, page) - 1) * page_size)
        .limit(page_size)
    )
    log_rows = (await db.execute(logs_stmt)).scalars().all()

    items = [
        {
            "id": log.id,
            "server_id": log.server_id,
            "server_name": log.server_name,
            "tool_name": log.tool_name,
            "agent_id": log.agent_id,
            "agent_name": log.agent_name,
            "user_id": log.user_id,
            "user_name": log.user_name,
            "trace_id": log.trace_id,
            "status": log.status,
            "latency_ms": log.latency_ms,
            "error_message": log.error_message,
            "tool_input": log.tool_input,
            "tool_output": log.tool_output,
            "created_at": _iso_utc(log.created_at),
        }
        for log in log_rows
    ]

    return {
        "items": items,
        "total": filtered_total,
        "page": page,
        "page_size": page_size,
        "summary": {
            "total_calls": total_calls,
            "success_calls": success_calls,
            "failed_calls": failed_calls,
            "success_rate": success_rate,
            "avg_latency_ms": avg_latency,
        },
    }


@router.get("/outbound-summary/mine")
async def get_my_mcp_outbound_summary(
    range: str = "7d",
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key),
) -> Dict[str, Any]:
    """「我的 MCP」调用概览：只统计本人名下的个人 MCP。

    全平台审计（``/outbound-logs``）只给管理员，因为里面混着别人的调用明细；
    普通用户需要的是「我的服务被调了多少次、哪个工具最热门、失败率多少」，
    这部分只按 ``user_id = 自己`` 聚合，不返回任何他人调用的明细行。
    """
    user_id = _get_user_id(user)
    window = range if range in {"24h", "7d", "30d"} else "7d"

    server_rows = (
        await db.execute(
            select(McpServer.id, McpServer.server_name).where(
                McpServer.scope == "personal",
                McpServer.user_id == user_id,
            )
        )
    ).all()
    server_names = {row.id: row.server_name for row in server_rows}
    server_ids = list(server_names)

    empty_summary = {
        "total_calls": 0,
        "success_calls": 0,
        "failed_calls": 0,
        "success_rate": 100.0,
        "avg_latency_ms": 0.0,
    }
    if not server_ids:
        return {
            "range": window,
            "summary": empty_summary,
            "servers": [],
            "tools": [],
            "daily": [],
        }

    from datetime import datetime, timedelta

    now = datetime.utcnow()
    if window == "24h":
        start_time = now - timedelta(hours=24)
    elif window == "30d":
        start_time = now - timedelta(days=30)
    else:
        start_time = now - timedelta(days=7)

    scope_filters = (
        McpOutboundAuditLog.server_id.in_(server_ids),
        McpOutboundAuditLog.created_at >= start_time,
    )

    summary_row = (
        await db.execute(
            select(
                func.count().label("total"),
                func.sum(case((McpOutboundAuditLog.status == "success", 1), else_=0)).label("success_count"),
                func.sum(case((McpOutboundAuditLog.status != "success", 1), else_=0)).label("failed_count"),
                func.avg(McpOutboundAuditLog.latency_ms).label("avg_latency"),
            ).where(*scope_filters)
        )
    ).one()

    total_calls = int(summary_row.total or 0)
    success_calls = int(summary_row.success_count or 0)
    failed_calls = int(summary_row.failed_count or 0)
    summary = {
        "total_calls": total_calls,
        "success_calls": success_calls,
        "failed_calls": failed_calls,
        "success_rate": round(success_calls / total_calls * 100, 1) if total_calls else 100.0,
        "avg_latency_ms": round(float(summary_row.avg_latency or 0), 1),
    }

    total_label = func.count().label("total_calls")
    per_server_rows = (
        await db.execute(
            select(
                McpOutboundAuditLog.server_id,
                total_label,
                func.sum(case((McpOutboundAuditLog.status != "success", 1), else_=0)).label("failed_calls"),
                func.max(McpOutboundAuditLog.created_at).label("last_called_at"),
            )
            .where(*scope_filters)
            .group_by(McpOutboundAuditLog.server_id)
            .order_by(desc(total_label))
            .limit(5)
        )
    ).all()
    servers = [
        {
            "server_id": row.server_id,
            "server_name": server_names.get(row.server_id) or "",
            "total_calls": int(row.total_calls or 0),
            "failed_calls": int(row.failed_calls or 0),
            "last_called_at": _iso_utc(row.last_called_at),
        }
        for row in per_server_rows
    ]

    tool_label = func.count().label("total_calls")
    per_tool_rows = (
        await db.execute(
            select(McpOutboundAuditLog.tool_name, tool_label)
            .where(*scope_filters)
            .group_by(McpOutboundAuditLog.tool_name)
            .order_by(desc(tool_label))
            .limit(5)
        )
    ).all()
    tools = [
        {"tool_name": row.tool_name, "total_calls": int(row.total_calls or 0)}
        for row in per_tool_rows
    ]

    # created_at 按 naive UTC 存储：直接 SQL func.date(created_at) 会按 UTC 切天，
    # 东八区 00:00~08:00 的调用会被算进昨天。改按**平台业务时区**切天
    # （兼容 MySQL/PG/SQLite，不用方言函数）。
    #
    # 不能用 ``datetime.now().astimezone()`` 拿宿主机时区：容器基础镜像是
    # python:3.11-slim，TZ 默认 UTC，那样等于没改。平台时区是系统配置里的单一来源
    # （platform_timezone，缺省 Asia/Shanghai），与调度、时间锚点同口径。
    from datetime import timezone
    from zoneinfo import ZoneInfo

    from app.services.platform_timezone import get_platform_timezone

    try:
        local_tz: Any = ZoneInfo(await get_platform_timezone())
    except Exception:  # noqa: BLE001 - 时区库缺失/配置异常时退回 UTC，不影响统计可用性
        local_tz = timezone.utc
    # 按窗口取 created_at：上限就是 range 的时间窗（最长 30 天），不放任全表。
    created_rows = (
        await db.execute(
            select(McpOutboundAuditLog.created_at).where(*scope_filters)
        )
    ).scalars().all()
    daily_counts: Dict[str, int] = {}
    for ts in created_rows:
        if ts is None:
            continue
        aware_utc = ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts.astimezone(timezone.utc)
        day_key = aware_utc.astimezone(local_tz).date().isoformat()
        daily_counts[day_key] = daily_counts.get(day_key, 0) + 1
    daily = [
        {"date": day_key, "total_calls": daily_counts[day_key]}
        for day_key in sorted(daily_counts)
    ]

    return {
        "range": window,
        "summary": summary,
        "servers": servers,
        "tools": tools,
        "daily": daily,
    }


@router.get("/outbound-logs")
async def get_all_mcp_outbound_logs(
    server_id: Optional[str] = None,
    tool_name: Optional[str] = None,
    status: Optional[str] = None,
    range: str = "7d",
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key),
) -> Dict[str, Any]:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="只有系统管理员可查看全平台 MCP 审计日志")

    # 获取所有 MCP servers 供下拉列表和范围筛选
    server_query = select(McpServer.id, McpServer.server_name).order_by(McpServer.server_name)
    server_rows = (await db.execute(server_query)).all()
    accessible_server_ids = [row.id for row in server_rows]
    server_options = [{"id": row.id, "server_name": row.server_name} for row in server_rows]

    if not accessible_server_ids:
        return {
            "items": [],
            "total": 0,
            "page": page,
            "page_size": page_size,
            "server_options": [],
            "summary": {
                "total_calls": 0,
                "success_calls": 0,
                "failed_calls": 0,
                "success_rate": 100.0,
                "avg_latency_ms": 0,
            },
        }

    from datetime import datetime, timedelta
    now = datetime.utcnow()
    if range == "24h":
        start_time = now - timedelta(hours=24)
    elif range == "30d":
        start_time = now - timedelta(days=30)
    else:
        start_time = now - timedelta(days=7)

    filters = [
        McpOutboundAuditLog.created_at >= start_time,
    ]
    if server_id:
        if server_id not in accessible_server_ids:
            raise HTTPException(status_code=403, detail="无权查看该 MCP 服务的调用日志")
        filters.append(McpOutboundAuditLog.server_id == server_id)
    else:
        filters.append(McpOutboundAuditLog.server_id.in_(accessible_server_ids))

    if tool_name:
        filters.append(McpOutboundAuditLog.tool_name.ilike(f"%{tool_name}%"))
    if status and status != "all":
        filters.append(McpOutboundAuditLog.status == status)

    # 聚合指标计算
    summary_filters = [
        McpOutboundAuditLog.created_at >= start_time,
    ]
    if server_id:
        summary_filters.append(McpOutboundAuditLog.server_id == server_id)
    else:
        summary_filters.append(McpOutboundAuditLog.server_id.in_(accessible_server_ids))

    summary_stmt = select(
        func.count().label("total"),
        func.sum(case((McpOutboundAuditLog.status == "success", 1), else_=0)).label("success_count"),
        func.sum(case((McpOutboundAuditLog.status != "success", 1), else_=0)).label("failed_count"),
        func.avg(McpOutboundAuditLog.latency_ms).label("avg_latency"),
    ).where(*summary_filters)

    summary_row = (await db.execute(summary_stmt)).one()
    total_calls = summary_row.total or 0
    success_calls = int(summary_row.success_count or 0)
    failed_calls = int(summary_row.failed_count or 0)
    avg_latency = round(float(summary_row.avg_latency or 0), 1)
    success_rate = round((success_calls / total_calls * 100), 1) if total_calls > 0 else 100.0

    # 分页流水查询
    count_stmt = select(func.count()).select_from(McpOutboundAuditLog).where(*filters)
    filtered_total = (await db.execute(count_stmt)).scalar() or 0

    logs_stmt = (
        select(McpOutboundAuditLog)
        .where(*filters)
        .order_by(McpOutboundAuditLog.created_at.desc())
        .offset((max(1, page) - 1) * page_size)
        .limit(page_size)
    )
    log_rows = (await db.execute(logs_stmt)).scalars().all()

    items = [
        {
            "id": log.id,
            "server_id": log.server_id,
            "server_name": log.server_name,
            "tool_name": log.tool_name,
            "agent_id": log.agent_id,
            "agent_name": log.agent_name,
            "user_id": log.user_id,
            "user_name": log.user_name,
            "trace_id": log.trace_id,
            "status": log.status,
            "latency_ms": log.latency_ms,
            "error_message": log.error_message,
            "tool_input": log.tool_input,
            "tool_output": log.tool_output,
            "created_at": _iso_utc(log.created_at),
        }
        for log in log_rows
    ]

    return {
        "items": items,
        "total": filtered_total,
        "page": page,
        "page_size": page_size,
        "server_options": server_options,
        "summary": {
            "total_calls": total_calls,
            "success_calls": success_calls,
            "failed_calls": failed_calls,
            "success_rate": success_rate,
            "avg_latency_ms": avg_latency,
        },
    }


# ---------------------------------------------------------------------------
# 个人 MCP 分享：搜索接收人 / 发送 / 收到的分享 / 我的分享
# ---------------------------------------------------------------------------

def _share_http_exception(exc: Exception) -> Optional[HTTPException]:
    """把域异常映射成 HTTP 错误；不是分享域异常时返回 None 交给调用方兜底。"""
    if isinstance(exc, McpShareNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, McpSharePermissionError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, McpShareConflictError):
        return HTTPException(status_code=409, detail=str(exc))
    return None


def _raise_if_share_error(exc: Exception) -> None:
    mapped = _share_http_exception(exc)
    if mapped is not None:
        raise mapped


class McpServerShareRequest(BaseModel):
    target_user_ids: List[int] = Field(default_factory=list)
    message: Optional[str] = None
    # 默认携带凭证：私有 MCP 没有 Token 就是连不上的空壳
    include_credentials: bool = True


class McpShareAcceptRequest(BaseModel):
    """安装向导里允许用户改的三项；不传则全部沿用分享快照。"""

    server_name: Optional[str] = None
    remark: Optional[str] = None
    sse_url: Optional[str] = None


@router.get("/share-targets", summary="搜索可分享的同事")
async def list_mcp_share_targets(
    keyword: str = Query(""),
    limit: int = Query(20),
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key),
):
    targets = await search_share_targets(
        db, user=user, keyword=keyword, limit=max(1, min(limit, 50))
    )
    return {"status": "success", "data": targets}


@router.post("/servers/{server_id}/shares", summary="把个人 MCP 分享给指定同事")
async def create_mcp_server_share(
    server_id: str,
    data: McpServerShareRequest,
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key),
):
    try:
        result = await share_mcp_server(
            db,
            user=user,
            server_id=server_id,
            target_user_ids=data.target_user_ids,
            message=data.message,
            include_credentials=data.include_credentials,
        )
        return {"status": "success", "data": result}
    except Exception as exc:
        _raise_if_share_error(exc)
        logger.error("[MCP] 分享失败 server=%s: %s", server_id, exc)
        raise HTTPException(status_code=500, detail="分享 MCP 失败")


@router.get("/shares/summary", summary="分享角标计数")
async def get_mcp_share_summary(
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key),
):
    data = await mcp_share_menu_counts(db, user=user)
    return {"status": "success", "data": data}


@router.get("/shares/sent", summary="我发出的 MCP 分享")
async def list_mcp_sent_shares(
    status: Optional[str] = Query(None),
    limit: int = Query(100),
    offset: int = Query(0),
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key),
):
    data = await list_sent_mcp_shares(
        db, user=user, status=status, limit=limit, offset=offset
    )
    return {"status": "success", "data": data}


@router.get("/shares/received", summary="我收到的 MCP 分享")
async def list_mcp_received_shares(
    status: str = Query("PENDING"),
    limit: int = Query(100),
    offset: int = Query(0),
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key),
):
    data = await list_received_mcp_shares(
        db, user=user, status=status, limit=limit, offset=offset
    )
    return {"status": "success", "data": data}


@router.post(
    "/shares/received/{share_id}/accept",
    summary="接受 MCP 分享并安装到我的 MCP",
    dependencies=[Depends(require_permission("element", "element:mcp_management:create"))],
)
async def accept_mcp_received_share(
    share_id: str,
    data: Optional[McpShareAcceptRequest] = None,
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key),
):
    overrides = data or McpShareAcceptRequest()
    try:
        result = await accept_mcp_share(
            db,
            user=user,
            share_id=share_id,
            server_name=overrides.server_name,
            remark=overrides.remark,
            sse_url=overrides.sse_url,
        )
        _clear_runtime_tool_cache()
        return {"status": "success", "data": result}
    except Exception as exc:
        _raise_if_share_error(exc)
        logger.error("[MCP] 接受分享失败 share=%s: %s", share_id, exc)
        raise HTTPException(status_code=500, detail="接受 MCP 分享失败")


@router.post("/shares/received/{share_id}/reject", summary="拒绝 MCP 分享")
async def reject_mcp_received_share(
    share_id: str,
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key),
):
    try:
        data = await reject_mcp_share(db, user=user, share_id=share_id)
        return {"status": "success", "data": data}
    except Exception as exc:
        _raise_if_share_error(exc)
        logger.error("[MCP] 拒绝分享失败 share=%s: %s", share_id, exc)
        raise HTTPException(status_code=500, detail="拒绝 MCP 分享失败")


@router.delete("/shares/sent/{share_id}", summary="撤回 MCP 分享")
async def withdraw_mcp_sent_share(
    share_id: str,
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_api_key),
):
    try:
        data = await withdraw_mcp_share(db, user=user, share_id=share_id)
        return {"status": "success", "data": data}
    except Exception as exc:
        _raise_if_share_error(exc)
        logger.error("[MCP] 撤回分享失败 share=%s: %s", share_id, exc)
        raise HTTPException(status_code=500, detail="撤回 MCP 分享失败")
