from fastapi import APIRouter, Body, Depends, Query, HTTPException, status, Request
from pydantic import BaseModel, Field, field_validator
from typing import Any, Dict, Optional, List
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, delete, func, desc, or_, exists
from sqlalchemy.orm import selectinload
from app.core.dependencies import (
    require_admin,
    require_any_permission,
    require_api_key,
    require_permission,
)
from app.core.orm import get_db_session
from app.services.auth_service import AuthService
from app.models.user import (
    AUTH_SOURCE_SSO,
    USER_STATUS_DISABLED,
    USER_STATUS_ENABLED,
    USER_STATUS_PENDING_REVIEW,
    User,
)
from app.schemas.permission import UserPermissionsResponse, PermissionUpdate
from app.services.permission_service import PermissionService, PermissionVersionConflict
from app.models.agent import AIAgent
from app.models.permission import ResourcePermission, Role, UserRoleRelation
from app.models.wechat_binding import WechatBinding
from app.models.department import Department, UserDepartment
from app.services.department_service import DepartmentService, subtree_like_prefix
from app.services.sso_user import LaplacePortalApiClient
from app.services.db_connection_service import DbConnectionService
import json
import logging
import asyncio

logger = logging.getLogger(__name__)

# Admin-only router
router = APIRouter()

# Request/Response Models
class AgentRestrictionUpdate(BaseModel):
    """智能体级「功能限定」的写入体。

    刻意用 schema 而不是裸 ``Dict``：这两个字段**逐项决定落库行**，而服务层是按
    ``for value in values`` 迭代的——直接传字符串会被按**字符**拆开，``"exec_command"``
    变成 e/x/c/_/o/m/a/n/d 九条单字符记录，HTTP 还返回 200，而原有禁用项已被 DELETE
    清空。把"必须是字符串数组"挡在入口，比事后靠日志发现垃圾数据便宜得多。
    """

    forbidden_tools: Optional[List[str]] = None
    forbidden_skills: Optional[List[str]] = None

    @field_validator("forbidden_tools", "forbidden_skills", mode="before")
    @classmethod
    def _must_be_list_or_none(cls, value: Any) -> Any:
        if value is None or isinstance(value, list):
            return value
        raise ValueError("必须是字符串数组或 null")

class CreateUserRequest(BaseModel):
    user_name: str
    real_name: Optional[str] = None
    role: str = "user"  # "admin" or "user"
    # 已废弃：dept_code / org_path 是主部门派生快照，只能由 DepartmentService 维护。
    # 字段保留是为了**显式拒绝**（400 + 指路），而不是让调用方以为写成功了。
    dept_code: Optional[str] = None
    org_path: Optional[str] = None
    extra_data: Optional[str] = None
    allowed_resources: Optional[list] = []
    role_ids: Optional[List[int]] = [] # Business Roles
    remark: Optional[str] = None
    email: Optional[str] = None

class SsoSyncRequest(BaseModel):
    usernames: List[str]
    role: str = "user"
    role_ids: Optional[List[int]] = []

class SetPasswordRequest(BaseModel):
    password: str = Field(..., min_length=8, max_length=32, description="新密码（须符合等保复杂度要求）")


class BatchSetPasswordRequest(BaseModel):
    """批量改密：同一个新密码作用到多个用户。

    长度上下限先由 Pydantic 拦（过短/超长直接 422）；字符类别、空白、是否包含
    用户名由端点内 ``AuthService.validate_password_complexity`` 逐用户判定——
    用户名这条必须逐人算：同一个密码包含 A 的用户名、对 B 却是合规的。
    """

    user_ids: List[int] = Field(..., description="目标用户 ID 列表")
    password: str = Field(
        ..., min_length=8, max_length=32, description="统一新密码（须符合等保复杂度要求）"
    )


class BatchResetPasswordRequest(BaseModel):
    """批量重置密码：密码由系统随机生成并逐封发到用户邮箱，管理员拿不到明文。"""

    user_ids: List[int] = Field(..., description="目标用户 ID 列表")

# ... existing code ...

@router.get("/sso-users")
async def get_sso_users(
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Fetch users from SSO and mark those already in local DB.
    """
    from app.services.config_service import ConfigService
    if await ConfigService.get("yovole_sso_enabled") != "true":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="SSO 统一认证登录已被禁用"
        )
    try:
        # 1. Get all users from SSO
        # 同步 requests 必须丢进线程池：它一旦阻塞，卡住的是整个 uvicorn 事件循环，
        # 所有接口（含数据库查询）都会一起无响应，看起来就像「数据库挂了」。
        sso_users = await asyncio.to_thread(LaplacePortalApiClient.get_all_users)
        
        # 2. Get all existing usernames from local DB
        stmt = select(User.user_name)
        result = await db.execute(stmt)
        existing_usernames = set(result.scalars().all())
        
        # 3. Mark synced status
        items = []
        for user in sso_users:
            items.append({
                **user,
                "is_synced": user["code"] in existing_usernames
            })
            
        return {"items": items}
    except Exception as e:
        logger.error(f"Failed to fetch SSO users: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/sso-sync")
async def sync_sso_users(
    request: SsoSyncRequest,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Bulk sync selected users from SSO to local DB with role assignment.
    """
    from app.services.config_service import ConfigService
    if await ConfigService.get("yovole_sso_enabled") != "true":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="SSO 统一认证登录已被禁用"
        )
    if not request.usernames:
        return {"message": "No users selected"}
        
    try:
        # 1. Get SSO data to fetch real names/emails
        # 同上：把同步 HTTP 调用移出事件循环线程。
        sso_users = await asyncio.to_thread(LaplacePortalApiClient.get_all_users)
        sso_map = {u["code"]: u for u in sso_users}
        
        # 2. Filter out already existing users
        stmt = select(User.user_name).where(User.user_name.in_(request.usernames))
        existing = set((await db.execute(stmt)).scalars().all())
        
        to_sync = [u for u in request.usernames if u not in existing]
        
        count = 0
        service = PermissionService(db)
        
        for username in to_sync:
            sso_data = sso_map.get(username)
            if not sso_data:
                continue
                
            # Create user and generate API Key
            await AuthService.generate_api_key(
                user_name=username,
                real_name=sso_data.get("name"),
                role=request.role,
                remark=f"SSO Sync: {sso_data.get('department')} / {sso_data.get('position')}",
                # 记真实来源。此前不传 → 一律落 local，
                # 用户列表的「SSO」徽章成了死分支、来源列显示错。
                auth_source=AUTH_SOURCE_SSO,
                db=db
            )
            
            # Find newly created user
            res = await db.execute(select(User).where(User.user_name == username))
            new_user = res.scalar_one()
            
            # Assign Business Roles
            if request.role_ids:
                await service.update_user_roles(new_user.id, request.role_ids)
                
            count += 1
            
        return {"message": f"Successfully synced {count} users", "count": count}
    except Exception as e:
        logger.error(f"SSO Sync Error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# --- LDAP 用户同步 ---

async def _assert_sync_enabled() -> None:
    """同步总开关关闭时，手动同步与归位也必须拒绝。

    前端已经把按钮禁用了，但接口能被直接调 —— 关掉同步之后还能绕过去建号，
    「关闭」这个动作就没有意义了。
    """
    from app.services.ldap_config import load_ldap_config

    cfg = await load_ldap_config()
    if not cfg.enabled:
        raise HTTPException(status_code=403, detail="LDAP 登录已关闭")
    if not cfg.sync_enabled:
        raise HTTPException(status_code=403, detail="LDAP 用户同步已关闭，请先在同步设置里启用")


class LdapSyncRequest(BaseModel):
    mode: str = Field("create", description="create / refresh")
    user_names: List[str] = Field(default_factory=list, description="为空表示全量")
    role: str = Field("user", description="系统身份，固定 user")
    role_ids: Optional[List[int]] = Field(default=None, description="业务角色 ID 列表")
    dry_run: bool = False


class LdapSyncConfigRequest(BaseModel):
    """同步抽屉保存的配置。

    刻意**不含** user_filter / 连接信息 —— 那些在参数页维护，同一份配置只留一个写入口。
    """

    enabled: bool = Field(True, description="同步总开关；关闭时立即移除已注册的定时任务")
    schedule: str = Field("off", description="off/hourly/daily/weekly")
    scope: str = Field("both", description="both/create_only/refresh_only")
    initial_status: str = Field("enabled", description="enabled/pending：同步建号的初始状态")
    # None = 不改动（不能默认成 []，否则「只发 schedule」的 PUT 会静默清空已配好的默认角色）
    default_business_roles: Optional[List[int]] = Field(
        None, description="同步建号时分配的业务角色 ID；None 表示不改动"
    )
    attr_map: Optional[Dict[str, Any]] = Field(None, description="字段映射；None 表示不改动")


@router.get("/ldap-users", summary="列出目录用户（管理员）")
async def list_ldap_users(
    # 纯读接口，两个入口都要能调：
    #   用户管理 › 同步 LDAP 用户（element:user:edit）
    #   参数设置 › 登录选项 › 预览可登录用户（element:system:config_save）
    # 只挂 user:edit 的话，只有配置权限的管理员点「预览」会 403，
    # 而那正是他刚填完连接信息、最需要确认「目录里到底有谁」的时刻。
    admin: dict = Depends(
        require_any_permission(
            ("element", "element:user:edit"),
            ("element", "element:system:config_save"),
        )
    ),
    db: AsyncSession = Depends(get_db_session),
):
    """列目录里的人，并标出「已在平台开通」。

    与登录用同一份连接配置，但检索条件更宽：不以单个用户名为条件，
    而是列出根 OU 下所有启用的人。
    """
    from app.services.ldap_config import load_ldap_config
    from app.services.ldap_service import LIST_USERS_LIMIT, LdapService, map_user_fields

    cfg = await load_ldap_config()
    if not cfg.enabled:
        raise HTTPException(status_code=403, detail="LDAP 登录已关闭")

    from app.services.ldap_service import LdapError

    try:
        users, truncated = await LdapService.list_users(cfg)
    except LdapError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"读取目录失败（{exc.reason}）：{exc.detail or exc}",
        )
    mapped: List[Dict[str, Any]] = []
    unmappable = 0
    for user in users:
        fields = map_user_fields(cfg, user)
        if not fields["user_name"]:
            # 不静默丢弃：目录里明明有这个人，只是字段映射没取到登录名。
            # 直接 `continue` 会让预览显示「目录共 0 人」，而试算人数那边是 16 ——
            # 两个数对不上，管理员根本不知道是映射配错了。
            unmappable += 1
            continue
        mapped.append({**fields, "dn": user.dn, "disabled_in_dir": user.is_disabled()})

    names = [item["user_name"] for item in mapped]
    existing: set[str] = set()
    if names:
        rows = (
            await db.execute(
                select(func.lower(User.user_name)).where(
                    func.lower(User.user_name).in_(names)
                )
            )
        ).scalars().all()
        existing = {r.lower() for r in rows if r}

    for item in mapped:
        item["is_synced"] = item["user_name"] in existing

    return {
        "status": "success",
        "data": {
            "items": mapped,
            "total": len(mapped),
            "unsynced": sum(1 for item in mapped if not item["is_synced"]),
            # 检索到但映射不出登录名的对象数：非 0 说明字段映射的 user_name
            # 指向了本目录不存在的属性，需要人去看一眼
            "unmappable": unmappable,
            "scanned": len(users),
            "truncated": truncated,
            "directory_limit": LIST_USERS_LIMIT,
            "search_attr": cfg.search_attr(),
        },
    }


@router.post("/ldap-sync", summary="同步目录用户（管理员）")
async def ldap_sync_users(
    body: LdapSyncRequest,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
):
    from app.services.ldap_service import LdapError

    # 手动同步必须明确指定人名：空列表会被 sync 解释成「该侧全量」，
    # 等于管理员点一下「同步」就把目录里所有人建进平台。
    if not body.user_names:
        raise HTTPException(
            status_code=400,
            detail="请先勾选要同步的用户；未选择时不会执行任何同步",
        )
    await _assert_sync_enabled()

    try:
        # 操作人必须由调用方传入：_run_ldap_sync 是独立函数，
        # 那里没有 admin（它不在依赖注入链上），直接引用会 NameError。
        return await _run_ldap_sync(body, operator=str(admin.get("user_name") or ""))
    except LdapError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"同步失败（{exc.reason}）：{exc.detail or exc}",
        )


async def _run_ldap_sync(
    body: "LdapSyncRequest", operator: str = ""
) -> Dict[str, Any]:
    from app.services.ldap_sync_service import LdapSyncService

    # ⚠️ 另一侧必须显式传 []（= 该侧不处理），绝不能省略。
    #
    # sync() 的三态语义是 None=该侧全量、[]=不处理、[..]=指定名单。只传被勾选的那一侧、
    # 另一侧省略成 None，就会被解释成「另一侧全量」：手动只勾 1 个人、mode=create，
    # 实际会把目录里所有未开通的人全部建号（mode=refresh 也一样建号）。
    # 定时任务传参是对的（显式 None/[]），只有这里曾经漏了。
    if body.mode == "create":
        result = await LdapSyncService.sync(
            create_names=body.user_names,
            refresh_names=[],
            role_ids=body.role_ids,
            dry_run=body.dry_run,
            trigger="manual",
            operator=operator,
        )
    elif body.mode == "refresh":
        result = await LdapSyncService.sync(
            create_names=[],
            refresh_names=body.user_names,
            role_ids=body.role_ids,
            dry_run=body.dry_run,
            trigger="manual",
            operator=operator,
        )
    else:
        raise HTTPException(status_code=400, detail="mode 只支持 create / refresh")
    return {"status": "success", "data": result}


@router.post("/ldap-sync/retag-legacy", summary="存量账号来源归位（管理员）")
async def ldap_retag_legacy(
    body: Dict[str, Any] = Body(default_factory=dict),
    admin: dict = Depends(require_permission("element", "element:user:edit")),
):
    """把「目录里存在且本地已开通」的 local 账号的来源标成 ldap。

    默认 dry_run=True：一次会改一批账号的来源字段，先出名单让人确认。

    注意它**只改来源标记**，不封本地密码通道（本地密码与目录密码是两条独立
    通道）。要让某人彻底登不进来，请禁用该本地账号。
    """
    from app.services.ldap_service import LdapError
    from app.services.ldap_sync_service import LdapSyncService

    # 归位属于同步能力的一部分：同步总开关关掉后同样要拒绝
    await _assert_sync_enabled()

    try:
        result = await LdapSyncService.retag_legacy(
            dry_run=bool(body.get("dry_run", True))
        )
    except LdapError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"读取目录失败（{exc.reason}）：{exc.detail or exc}",
        )
    return {"status": "success", "data": result}


@router.get("/ldap-sync-status", summary="目录同步状态摘要（参数页）")
async def get_ldap_sync_status(
    admin: dict = Depends(
        require_any_permission(
            ("element", "element:system:config_save"),
            ("element", "element:user:edit"),
        )
    ),
):
    """参数页「登录选项」里那条摘要：开没开、会不会自己跑、下次几点、上次跑成什么样。

    只读配置 + 一条最近日志，不发任何目录请求 —— 打开参数页不该因为目录不可达而卡住。
    """
    from app.services.ldap_config import load_ldap_config
    from app.services.sync_log_service import SyncLogService

    cfg = await load_ldap_config()
    last = await SyncLogService.latest("ldap")
    return {"status": "success", "data": _ldap_sync_state(cfg, last)}


def _ldap_sync_state(cfg, last) -> Dict[str, Any]:
    """把 LDAP 配置折算成摘要条需要的状态（纯函数，便于两个接口共用）。"""
    from app.services.sync_log_service import SyncLogService

    # 登录总开关关着时同步一定不跑（连不上目录），前端据此显示「原因：LDAP 登录已关闭」
    runnable = bool(cfg.enabled and cfg.sync_enabled)
    scheduled = runnable and cfg.sync_schedule != "off"

    if not runnable:
        state = "disabled"
    elif scheduled:
        state = "scheduled"
    else:
        state = "manual"

    return {
        "state": state,
        "login_enabled": bool(cfg.enabled),
        "sync_enabled": bool(cfg.sync_enabled),
        "schedule": cfg.sync_schedule,
        "schedule_label": SyncLogService.schedule_label(cfg.sync_schedule),
        # 只有真正会跑时才给下次时间，避免「关了还显示下次几点」
        "next_run_at": SyncLogService.next_run_at(cfg.sync_schedule) if scheduled else None,
        "last": last,
    }


@router.get("/sync-statuses", summary="两侧同步状态（菜单标志用）")
async def get_sync_statuses(
    admin: dict = Depends(require_permission("element", "element:user:edit")),
):
    """一次返回 LDAP 与第三方的同步状态。

    用户管理页的「更多」菜单据此标出「哪个同步真的会自己跑」——
    否则要看一眼是否开了定时，得点开抽屉再翻到定时那一段。
    """
    from app.services.ldap_config import load_ldap_config
    from app.services.sync_log_service import SyncLogService
    from app.services.user_sync_service import UserSyncService

    ldap_cfg = await load_ldap_config()
    ldap_last = await SyncLogService.latest("ldap")

    third_cfg = await UserSyncService.get_config()
    third_last = await SyncLogService.latest("third_party")
    third_scheduled = bool(third_cfg.enabled and third_cfg.schedule != "off")
    if not third_cfg.enabled:
        third_state = "disabled"
    elif third_scheduled:
        third_state = "scheduled"
    else:
        third_state = "manual"

    return {
        "status": "success",
        "data": {
            "ldap": _ldap_sync_state(ldap_cfg, ldap_last),
            "third_party": {
                "state": third_state,
                "sync_enabled": bool(third_cfg.enabled),
                "schedule": third_cfg.schedule,
                "schedule_label": SyncLogService.schedule_label(third_cfg.schedule),
                "next_run_at": SyncLogService.next_run_at(third_cfg.schedule)
                if third_scheduled
                else None,
                "last": third_last,
            },
        },
    }


@router.get("/sync-logs", summary="同步日志列表（管理员）")
async def list_sync_logs(
    source: str = "ldap",
    trigger: Optional[str] = None,
    only_failed: bool = False,
    days: Optional[int] = None,
    limit: int = 20,
    offset: int = 0,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
):
    """LDAP 与第三方同步共用这一个接口，按 source 区分。"""
    from app.services.sync_log_service import VALID_SOURCES, SyncLogService

    if source not in VALID_SOURCES:
        raise HTTPException(
            status_code=400, detail=f"source 仅支持：{'、'.join(VALID_SOURCES)}"
        )
    data = await SyncLogService.list_logs(
        source=source,
        trigger=trigger,
        only_failed=only_failed,
        days=days,
        limit=limit,
        offset=offset,
    )
    return {"status": "success", "data": data}


@router.get("/sync-logs/{log_id}", summary="同步日志明细（管理员）")
async def get_sync_log_detail(
    log_id: int,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
):
    """失败明细与跳过原因分组在单独的列里，点开某一行才读。"""
    from app.services.sync_log_service import SyncLogService

    data = await SyncLogService.get_detail(log_id)
    if data is None:
        raise HTTPException(status_code=404, detail="同步记录不存在")
    return {"status": "success", "data": data}


@router.get("/ldap-sync-config", summary="读取同步配置（管理员）")
async def get_ldap_sync_config(
    admin: dict = Depends(require_permission("element", "element:user:edit")),
):
    from app.services.ldap_config import load_ldap_config

    cfg = await load_ldap_config()
    return {
        "status": "success",
        "data": {
            "schedule": cfg.sync_schedule,
            "scope": cfg.sync_scope,
            "enabled": cfg.enabled,
            # 同步抽屉自己的总开关（与登录开关分开）
            "sync_enabled": cfg.sync_enabled,
            "initial_status": cfg.initial_status,
            "default_business_roles": cfg.default_business_roles,
            "attr_map": cfg.attr_map,
            # 以下三项只供抽屉顶部做只读摘要展示 —— 它们的编辑入口在参数页，
            # PUT 也不接收（同一份配置只留一个写入口，避免两处分叉）。
            "user_filter": cfg.user_filter,
            "server_url": cfg.server_url,
            "base_dn": cfg.base_dn,
            "bind_dn": cfg.bind_dn,
            "tls_verify": cfg.tls_verify,
        },
    }


@router.put("/ldap-sync-config", summary="保存同步配置并注册定时任务（管理员）")
async def save_ldap_sync_config(
    body: LdapSyncConfigRequest,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
):
    from app.services.config_service import ConfigService

    if body.schedule not in ("off", "hourly", "daily", "weekly"):
        raise HTTPException(status_code=400, detail="schedule 取值非法")
    if body.scope not in ("both", "create_only", "refresh_only"):
        raise HTTPException(status_code=400, detail="scope 取值非法")
    if body.initial_status not in ("enabled", "pending"):
        raise HTTPException(status_code=400, detail="initial_status 取值非法")
    for rid in body.default_business_roles or []:
        try:
            int(rid)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="default_business_roles 只能包含整数角色 ID")

    # ── 所有校验先在内存里做完，再写库 ──
    # 逐个写各自 commit，写一半失败会留下半套配置，而 reschedule 又没执行。
    role_ids: Optional[List[int]] = None
    if body.default_business_roles is not None:
        role_ids = [int(x) for x in body.default_business_roles]
        if role_ids:
            # 不存在的角色 ID 会让之后每一次建号都撞外键、被误报成「并发冲突」
            from app.core.orm import AsyncSessionLocal
            from app.models.permission import Role

            async with AsyncSessionLocal() as rs:
                exist = set(
                    (await rs.execute(select(Role.id).where(Role.id.in_(role_ids)))).scalars().all()
                )
            invalid = [rid for rid in role_ids if rid not in exist]
            if invalid:
                raise HTTPException(
                    status_code=400,
                    detail=f"业务角色不存在：{invalid}，请刷新后重选",
                )

    changed_by = admin.get("user_name") or "admin"
    writes = [
        ("ldap_sync_enabled", "true" if body.enabled else "false", "更新 LDAP 同步开关"),
        ("ldap_sync_schedule", body.schedule, "更新 LDAP 同步周期"),
        ("ldap_sync_scope", body.scope, "更新 LDAP 同步范围"),
        ("ldap_initial_status", body.initial_status, "更新同步建号初始状态"),
    ]
    if role_ids is not None:
        writes.append(
            ("ldap_default_business_roles", json.dumps(role_ids), "更新同步建号默认业务角色")
        )
    if body.attr_map is not None:
        writes.append(("ldap_attr_map", json.dumps(body.attr_map, ensure_ascii=False), "更新 LDAP 字段映射"))

    # 写库前把所有键先干跑一遍校验：任何一项不过就直接 400，
    # 不要出现「前 4 个键已落库、第 5 个被拒」的半套配置。
    from app.services.config_service import validate_config_update

    for key, value, _reason in writes:
        try:
            validate_config_update(key, value)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    for key, value, reason in writes:
        await ConfigService.set_config(key, value, category="login", changed_by=changed_by, change_reason=reason)

    from app.services.ai.scheduler_service import scheduler_service

    # 禁用时 reschedule 会直接把已注册的任务移除（enabled=false → 不注册 + remove_job）
    await scheduler_service.reschedule_ldap_user_sync()
    return {
        "status": "success",
        "data": {
            "enabled": body.enabled,
            "schedule": body.schedule,
            "scope": body.scope,
            "initial_status": body.initial_status,
            "default_business_roles": role_ids,
        },
    }


# --- 登录日志 ---

@router.get("/login-logs", summary="查询登录日志")
async def list_login_logs(
    user_name: Optional[str] = None,
    auth_method: Optional[str] = None,
    success: Optional[bool] = None,
    reason: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    cursor_id: Optional[int] = None,
    limit: int = 50,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
):
    """分页查询登录日志。游标分页，不用 OFFSET。"""
    from app.services.login_log_service import LoginLogService, _parse_datetime

    return {
        "status": "success",
        "data": await LoginLogService.query(
            user_name=user_name,
            auth_method=auth_method,
            success=success,
            reason=reason,
            start=_parse_datetime(start),
            end=_parse_datetime(end),
            cursor_id=cursor_id,
            limit=limit,
        ),
    }


@router.get("/login-logs/stats", summary="登录日志统计")
async def login_log_stats(
    start: Optional[str] = None,
    end: Optional[str] = None,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
):
    from app.services.login_log_service import LoginLogService, _parse_datetime

    return {
        "status": "success",
        "data": await LoginLogService.stats(
            start=_parse_datetime(start), end=_parse_datetime(end)
        ),
    }


@router.get("/login-logs/export", summary="导出登录日志 CSV")
async def export_login_logs(
    user_name: Optional[str] = None,
    auth_method: Optional[str] = None,
    success: Optional[bool] = None,
    reason: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
):
    """导出 CSV。上限 5 万行，超出只导出最新 5 万。"""
    import csv
    import io

    from fastapi.responses import StreamingResponse

    from app.services.login_log_service import LoginLogService, _parse_datetime

    rows: List[Dict[str, Any]] = []
    cursor = None
    while len(rows) < 50000:
        page = await LoginLogService.query(
            user_name=user_name,
            auth_method=auth_method,
            success=success,
            reason=reason,
            start=_parse_datetime(start),
            end=_parse_datetime(end),
            cursor_id=cursor,
            limit=200,
        )
        rows.extend(page["items"])
        cursor = page["next_cursor"]
        if not cursor:
            break

    buffer = io.StringIO()
    # BOM：Excel 双击打开 CSV 不乱码
    buffer.write("\ufeff")
    writer = csv.writer(buffer)
    writer.writerow(["时间", "用户", "方式", "结果", "原因", "IP", "客户端"])
    for row in rows:
        writer.writerow([
            row["created_at"] or "",
            row["user_name"],
            row["auth_method"],
            "成功" if row["success"] else "失败",
            row["reason"] or "",
            row["client_ip"] or "",
            row["user_agent"] or "",
        ])
    buffer.seek(0)
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="login-logs.csv"'},
    )


# --- Third-party user sync ---

from app.schemas.user_sync import (
    ThirdPartyUserSyncConfig,
    ThirdPartyUserSyncConfigUpdate,
    ThirdPartyUserSyncRunRequest,
    ThirdPartyUserSyncPreviewRequest,
)
from app.services.user_sync_service import UserSyncService


@router.get("/third-party-sync/config")
async def get_third_party_sync_config(
    admin: dict = Depends(require_permission("element", "element:user:edit")),
):
    config = await UserSyncService.get_config()
    return {"data": config.model_dump()}


@router.put("/third-party-sync/config")
async def update_third_party_sync_config(
    body: ThirdPartyUserSyncConfigUpdate,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
):
    try:
        saved = await UserSyncService.save_config(
            body,
            changed_by=admin.get("user_name", "admin"),
        )
        return {"message": "配置已保存", "data": saved.model_dump()}
    except Exception as e:
        logger.error(f"Save third-party sync config failed: {e}")
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/third-party-sync/datasources")
async def list_third_party_sync_datasources(
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session),
):
    configs = await DbConnectionService.list_configs(db)
    return {
        "items": [
            {
                "id": c.id,
                "name": c.name,
                "db_type": c.db_type,
                "database_name": c.database_name,
            }
            for c in configs
        ]
    }


@router.get("/third-party-sync/tables")
async def list_third_party_sync_tables(
    connection_config_id: int = Query(..., description="数据源配置 ID"),
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        tables = await UserSyncService.list_tables(db, connection_config_id)
        return {"items": tables}
    except Exception as e:
        logger.error(f"List third-party sync tables failed: {e}")
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/third-party-sync/columns")
async def list_third_party_sync_columns(
    connection_config_id: int = Query(..., description="数据源配置 ID"),
    table_name: str = Query(..., description="表名"),
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        columns = await UserSyncService.list_columns(db, connection_config_id, table_name)
        return {"items": columns}
    except Exception as e:
        logger.error(f"List third-party sync columns failed: {e}")
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/third-party-sync/preview")
async def preview_third_party_sync_users(
    request: ThirdPartyUserSyncPreviewRequest,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        cfg = request.config or await UserSyncService.get_config()
        items = await UserSyncService.preview_users(db, config=cfg)
        return {"items": items}
    except Exception as e:
        logger.error(f"Preview third-party sync users failed: {e}")
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/third-party-sync/preview")
async def preview_third_party_sync_users_saved(
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        items = await UserSyncService.preview_users(db)
        return {"items": items}
    except Exception as e:
        logger.error(f"Preview third-party sync users failed: {e}")
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/third-party-sync/run")
async def run_third_party_sync(
    request: ThirdPartyUserSyncRunRequest,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        cfg = request.config or await UserSyncService.get_config()
        result = await UserSyncService.run_sync(
            db,
            user_names=request.user_names,
            config=cfg,
            trigger="manual",
            operator=str(admin.get("user_name") or ""),
        )
        dept_note = ""
        if result.get("dept_linked"):
            dept_note += f"，关联部门 {result['dept_linked']} 人"
        if result.get("dept_skipped"):
            dept_note += f"，{result['dept_skipped']} 人部门编码未匹配"
        return {
            "message": (
                f"同步完成：新增 {result['created']} 人，更新 {result['updated']} 人，"
                f"失败 {result['failed']} 人{dept_note}"
            ),
            **result,
        }
    except Exception as e:
        logger.error(f"Third-party sync run failed: {e}")
        raise HTTPException(status_code=400, detail=str(e))

class SetUserDepartmentsRequest(BaseModel):
    """用户部门归属的整集提交：部门是用户属性，弹窗里就是"最终状态"。

    `dept_ids` 与 `dept_codes` 二选一：前端手上有 id，外部系统迁移只有编码。
    """
    dept_ids: List[int] = []
    dept_codes: List[str] = []
    primary_dept_id: Optional[int] = None
    primary_dept_code: Optional[str] = None


class UpdateUserRequest(BaseModel):
    real_name: Optional[str] = None
    role: Optional[str] = None
    # 已废弃：见 CreateUserRequest 的说明，收到即 400
    dept_code: Optional[str] = None
    org_path: Optional[str] = None
    extra_data: Optional[str] = None
    allowed_resources: Optional[list] = None
    role_ids: Optional[List[int]] = None # Business Roles
    remark: Optional[str] = None
    email: Optional[str] = None

class UpdateStatusRequest(BaseModel):
    status: int  # 0=disabled, 1=enabled, 2=pending_review
    # 审核通过时顺带分配业务角色；None = 不触碰角色，[] = 显式清空
    role_ids: Optional[List[int]] = None

class BatchUpdateStatusRequest(BaseModel):
    user_ids: List[int] = Field(..., description="目标用户 ID 列表")
    status: int = Field(..., description="状态 (1=启用, 0=禁用)")

# 单次批量操作的用户数上限，防止误操作与超长事务
BATCH_STATUS_MAX_USERS = 200


@router.get("/users/pending-count")
async def get_pending_user_count(
    admin: dict = Depends(require_permission("menu", "menu:system:users")),
    db: AsyncSession = Depends(get_db_session)
):
    """待审核账号数量，供用户管理页的「待审核」页签徽章展示。

    只读计数，权限与用户列表一致（menu:system:users）；审核动作本身仍受 element:user:edit 保护。
    与注册接口的「积压上限」兜底共用同一计数口径，避免徽章和门禁各算各的。
    """
    return {"count": await AuthService.count_pending_registrations(db=db)}


@router.get("/users/{user_id}/permissions", response_model=UserPermissionsResponse)
async def get_user_permissions(
    user_id: int,
    request: Request,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get user permissions. Admin only.
    """
    from app.core.v1_api_access import normalize_api_permission_ids

    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
        
    service = PermissionService(db)
    # 权限管理页要把版本带回给前端做乐观锁，其它调用方（登录/刷新）不需要
    response = await service.get_user_permissions(user_id, with_version=True)
    response.permissions.apis = normalize_api_permission_ids(
        request.app,
        response.permissions.apis or [],
    )
    # 禁用资源页要的是「用户直配」而不是这个并集：拿并集整份写回会把角色级禁用固化成
    # 用户级记录（角色侧取消后用户仍被禁）。apis 同样归一，保持两份结构可比。
    response.direct_permissions = await service.get_user_direct_permissions(user_id)
    response.direct_permissions.apis = normalize_api_permission_ids(
        request.app,
        response.direct_permissions.apis or [],
    )
    return response

@router.put("/users/{user_id}/permissions")
async def update_user_permissions(
    user_id: int,
    permissions: PermissionUpdate,
    request: Request,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Update user permissions. Admin only.
    """
    from app.core.v1_api_access import normalize_api_permission_ids

    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    permissions.apis = normalize_api_permission_ids(request.app, permissions.apis or [])

    service = PermissionService(db)
    try:
        await service.update_user_permissions(user_id, permissions)
    except PermissionVersionConflict as err:
        # 409 而不是 200：这次提交的内容基于过期快照，照写会删掉并发期间新增的
        # 授权（例如知识库页面的分配、访问申请审批通过）。让管理员刷新后重做。
        raise HTTPException(
            status_code=409,
            detail="该用户的权限刚被其他人修改，已取消本次保存。请关闭后重新打开以加载最新配置。",
        ) from err
    # 带回新版本：弹窗可能不关（例如随后的资料保存失败），此时若前端还拿着旧版本，
    # 下一次点保存会被自己的上一次提交判成"已被他人修改"。
    return {
        "message": "Permissions updated successfully",
        "permissions_version": await service.get_permission_version(user_id=user_id),
    }

@router.get("/users")
async def list_users(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=1000),
    search: Optional[str] = None,
    role: Optional[str] = None,
    status_filter: Optional[int] = Query(None, alias="status"),
    exclude_status: Optional[int] = Query(
        None,
        ge=0,
        description="排除某个状态的用户。用户列表用它排掉待审核（2），"
                    "使待审核账号只出现在「待审核」页签里",
    ),
    exclude_role_id: Optional[int] = Query(
        None,
        ge=1,
        description="排除已属于该角色的用户，用于角色「分配用户」弹窗的候选列表",
    ),
    dept_id: Optional[int] = Query(
        None,
        ge=1,
        description="按部门过滤：只看该部门的成员",
    ),
    include_sub: bool = Query(
        False,
        description="配合 dept_id 使用：是否包含子部门的成员（按物化路径前缀匹配）",
    ),
    exclude_dept_id: Optional[int] = Query(
        None,
        ge=1,
        description="排除已属于该部门的用户，用于部门「添加成员」弹窗的候选列表",
    ),
    unassigned_only: bool = Query(
        False,
        description="只返回尚未加入任何部门的用户，用于「添加成员」时优先分配新人",
    ),
    admin: dict = Depends(require_permission("menu", "menu:system:users")),
    db: AsyncSession = Depends(get_db_session)
):
    """
    List all users with pagination and filters.
    Admin only.
    """
    stmt = select(User).order_by(desc(User.created_at))
    
    if search:
        stmt = stmt.where(
            (User.user_name.like(f"%{search}%"))
            | (User.real_name.like(f"%{search}%"))
            | (User.email.like(f"%{search}%"))
        )
    if role and role in ["admin", "user"]:
        stmt = stmt.where(User.role == role)
    if status_filter is not None:
        stmt = stmt.where(User.status == status_filter)
    if exclude_status is not None:
        # 显式带上 NULL：status 列可空，而 SQL 里 `status != 2` 对 NULL 求值为 NULL
        # （不成立），只写 `!=` 会让历史 NULL 行从「全部」里凭空消失。
        stmt = stmt.where(
            or_(User.status != exclude_status, User.status.is_(None))
        )
    if exclude_role_id is not None:
        member_ids = select(UserRoleRelation.user_id).where(
            UserRoleRelation.role_id == exclude_role_id
        )
        stmt = stmt.where(~User.id.in_(member_ids))

    if exclude_dept_id is not None:
        dept_member_ids = select(UserDepartment.user_id).where(
            UserDepartment.dept_id == exclude_dept_id
        )
        stmt = stmt.where(~User.id.in_(dept_member_ids))

    if unassigned_only:
        # 「未分配部门」= 关系表里没有任何行。用 NOT EXISTS 而不是先取回全部 user_id
        # 再 NOT IN：关系表变大后后者会退化成物化临时表。
        stmt = stmt.where(
            ~exists(select(1).where(UserDepartment.user_id == User.id))
        )

    if dept_id is not None:
        dept = await db.get(Department, int(dept_id))
        if not dept:
            raise HTTPException(status_code=404, detail="部门不存在")
        # include_sub 用物化路径前缀，不做递归查询：子树在 path 上就是前缀关系
        if include_sub:
            dept_scope = select(Department.id).where(
                Department.path.like(subtree_like_prefix(dept.path))
            )
        else:
            dept_scope = select(Department.id).where(Department.id == int(dept.id))
        stmt = stmt.where(
            User.id.in_(
                select(UserDepartment.user_id).where(
                    UserDepartment.dept_id.in_(dept_scope)
                )
            )
        )
        
    # Count
    count_stmt = select(func.count()).select_from(stmt.subquery())
    total = (await db.execute(count_stmt)).scalar()
    
    # Page
    stmt = stmt.offset((page - 1) * size).limit(size)
    rows = (await db.execute(stmt)).scalars().all()

    # 本页用户的微信绑定情况：一次 IN 查询，不要逐行查
    page_user_ids = [row.id for row in rows]
    bound_user_ids: set = set()
    if page_user_ids:
        bound_rows = await db.execute(
            select(WechatBinding.user_id)
            .where(WechatBinding.user_id.in_(page_user_ids))
            .distinct()
        )
        bound_user_ids = {r[0] for r in bound_rows.all()}

    # 本页用户的部门归属：一次 IN 查询，禁止逐行查（与 role_names 同处理）
    dept_map: dict = {}
    if page_user_ids:
        dept_rows = await db.execute(
            select(
                UserDepartment.user_id,
                UserDepartment.dept_id,
                UserDepartment.is_primary,
                Department.name,
            )
            .join(Department, Department.id == UserDepartment.dept_id)
            .where(UserDepartment.user_id.in_(page_user_ids))
            .order_by(Department.path.asc())
        )
        for uid, dept_pk, is_primary, dept_name in dept_rows.all():
            entry = dept_map.setdefault(
                int(uid),
                {"ids": [], "names": [], "primary_id": None, "primary_name": None},
            )
            entry["ids"].append(int(dept_pk))
            entry["names"].append(dept_name)
            if int(is_primary or 0) == 1:
                entry["primary_id"] = int(dept_pk)
                entry["primary_name"] = dept_name

    items = []
    for row in rows:
        role_ids = [r.id for r in row.roles] if row.roles else []
        role_names = [r.name for r in row.roles] if row.roles else []
        
        items.append({
            "id": row.id,
            "user_name": row.user_name,
            "real_name": row.real_name,
            "email": row.email or "",
            "role": row.role,
            "dept_code": row.dept_code,
            "org_path": row.org_path,
            "dept_ids": dept_map.get(row.id, {}).get("ids", []),
            "dept_names": dept_map.get(row.id, {}).get("names", []),
            "primary_dept_id": dept_map.get(row.id, {}).get("primary_id"),
            "primary_dept_name": dept_map.get(row.id, {}).get("primary_name"),
            "extra_data": row.extra_data,
            "role_ids": role_ids,
            "role_names": role_names,
            # 账号来源：前端据此显示 LDAP/SSO/本地徽章，并提示「密码在目录里」
            "auth_source": getattr(row, "auth_source", "local") or "local",
            "remark": row.remark,
            "status": row.status,
            "two_factor_enabled": bool(row.two_factor_enabled),
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            "last_login_at": row.last_login_at.strftime("%Y-%m-%d %H:%M:%S") if row.last_login_at else None,
            "wechat_bound": row.id in bound_user_ids,
            "allowed_resources": []
        })

    return {
        "total": total,
        "page": page,
        "size": size,
        "items": items
    }

# ---------------------------------------------------------------------------
# 微信绑定（小程序微端，见 spec §7.6）
# ---------------------------------------------------------------------------

def mask_openid(value: Optional[str]) -> Optional[str]:
    """openid/unionid 脱敏：保留首 6 尾 4，中间以 **** 代替。

    它不是凭证（拿它无法登录），但能关联到具体微信用户，列表页没必要裸奔；
    需要明文排查时走 /wechat-bindings/{id}/identity。
    """
    if not value:
        return value
    if len(value) <= 12:
        return value[:3] + "****"
    return f"{value[:6]}****{value[-4:]}"


@router.get("/wechat-bindings")
async def list_wechat_bindings(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    search: Optional[str] = None,
    appid: Optional[str] = None,
    admin: dict = Depends(require_permission("menu", "menu:system:users")),
    db: AsyncSession = Depends(get_db_session),
):
    """微信身份绑定记录列表。

    一行 = 一条绑定记录，而不是一行一个用户：同一账号将来可能挂多个微信身份
    （多小程序 / 网站应用），按绑定行展示才不会丢信息。
    """
    stmt = (
        select(WechatBinding, User)
        .join(User, User.id == WechatBinding.user_id)
        .order_by(desc(WechatBinding.last_login_at), desc(WechatBinding.id))
    )

    if appid:
        stmt = stmt.where(WechatBinding.appid == appid)
    if search:
        stmt = stmt.where(
            (User.user_name.like(f"%{search}%")) | (User.real_name.like(f"%{search}%"))
        )

    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar()

    rows = (await db.execute(stmt.offset((page - 1) * size).limit(size))).all()

    items = []
    for binding, user in rows:
        items.append({
            "id": binding.id,
            "user_id": user.id,
            "user_name": user.user_name,
            "real_name": user.real_name,
            "appid": binding.appid,
            "openid_masked": mask_openid(binding.openid),
            "unionid_masked": mask_openid(binding.unionid),
            "created_at": binding.created_at.strftime("%Y-%m-%d %H:%M:%S") if binding.created_at else None,
            "last_login_at": binding.last_login_at.strftime("%Y-%m-%d %H:%M:%S") if binding.last_login_at else None,
        })

    return {"total": total, "page": page, "size": size, "items": items}


@router.get("/wechat-bindings/{binding_id}/identity")
async def get_wechat_binding_identity(
    binding_id: int,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session),
):
    """取单条绑定的完整 openid/unionid，供对照云函数日志排查。

    单独成接口、且权限升到编辑级，而不是给列表加 include_raw 参数——
    后者一次请求就把整页明文全下发，脱敏等于白做。
    """
    binding = await db.get(WechatBinding, binding_id)
    if binding is None:
        raise HTTPException(status_code=404, detail="绑定记录不存在")

    logger.info(
        "管理员读取微信绑定明文身份: binding_id=%s user_id=%s operator=%s",
        binding_id, binding.user_id, admin.get("user_name"),
    )
    return {"openid": binding.openid, "unionid": binding.unionid}

@router.post("/users")
async def create_user(
    request: CreateUserRequest,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Create a new user with API key.
    Admin only.
    """
    # 快照只能由部门归属派生：直接写会让 users.dept_code 与关系表分叉
    if request.dept_code is not None or request.org_path is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="dept_code / org_path 已由主部门自动派生，请先创建用户，"
                   "再用 PUT /management/users/{user_id}/departments 设置部门归属",
        )

    # Validate role
    if request.role not in ["admin", "user"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Role must be 'admin' or 'user'"
        )
    
    # Check duplicate
    existing = await db.execute(select(User).where(User.user_name == request.user_name))
    if existing.scalar_one_or_none():
         raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username already exists"
        )

    raw_email = (getattr(request, "email", None) or "").strip()
    try:
        email = AuthService.normalize_email(raw_email, strict=True) if raw_email else None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if email and await AuthService.is_user_email_taken(email, db=db):
        raise HTTPException(status_code=400, detail="该邮箱已被其他账号使用")

    try:
        # Generate API key (Delegates to AuthService which uses ORM now)
        api_key = await AuthService.generate_api_key(
            request.user_name,
            real_name=request.real_name,
            role=request.role,
            remark=request.remark,
            # 部门快照不在这里传：上面已经对 request.dept_code / org_path 显式 400，
            # 传入恒为 None 的死参数只会让人误以为建号时能设部门。
            extra_data=request.extra_data,
            email=email,
            db=db # Pass session!
        )
        
        # Fetch back user to return consistent structure
        result = await db.execute(select(User).options(selectinload(User.roles)).where(User.user_name == request.user_name))
        user = result.scalar_one()
        
        # Assign Business Roles
        if request.role_ids:
            service = PermissionService(db)
            await service.update_user_roles(user.id, request.role_ids)
            # Refresh to get roles
            await db.refresh(user)

        # Re-fetch for roles if refreshed (or construct response manually)
        role_ids = request.role_ids or []
        
        return {
            "id": user.id,
            "user_name": user.user_name,
            "real_name": user.real_name,
            "role": user.role,
            "dept_code": user.dept_code,
            "org_path": user.org_path,
            "extra_data": user.extra_data,
            "role_ids": role_ids,
            "remark": user.remark,
            "status": user.status,
            "created_at": user.created_at.isoformat() if user.created_at else None,
            "api_key": api_key, # Explicit return
            "allowed_resources": request.allowed_resources or []
        }

    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )

@router.put("/users/{user_id}")
async def update_user(
    user_id: int,
    request: UpdateUserRequest,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Update user role and permissions.
    """
    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
        
    if request.dept_code is not None or request.org_path is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="dept_code / org_path 已由主部门自动派生，"
                   "请改用 PUT /management/users/{user_id}/departments 设置部门归属",
        )

    if request.role is not None:
        if request.role not in ["admin", "user"]:
             raise HTTPException(status_code=400, detail="Invalid role")
        user.role = request.role
    
    if request.real_name is not None:
        user.real_name = request.real_name
        
    if request.extra_data is not None:
        user.extra_data = request.extra_data
        
    if request.remark is not None:
        user.remark = request.remark

    # 邮箱：用 email_provided 而不是 `if email:` 判定，否则管理员把邮箱清空
    # （传空串）时会被静默忽略，永远清不掉。语义：null / 字段缺省 = 不修改，
    # 空串或纯空白 = 清空。
    email_provided = getattr(request, "email", None) is not None
    if email_provided:
        raw_email = (request.email or "").strip()
        try:
            email = AuthService.normalize_email(raw_email, strict=True) if raw_email else None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        # 排除自己：否则「不改邮箱直接保存」会被判成与本人重复
        if email and await AuthService.is_user_email_taken(
            email, exclude_user_id=user_id, db=db
        ):
            raise HTTPException(status_code=400, detail="该邮箱已被其他账号使用")
        user.email = email

    # Update Business Roles
    if request.role_ids is not None:
        service = PermissionService(db)
        await service.update_user_roles(user_id, request.role_ids)
        
    try:
        await db.commit()
        # Reload user with roles
        result = await db.execute(
            select(User).options(selectinload(User.roles)).where(User.id == user_id)
        )
        user = result.scalar_one()
    except Exception as e:
        await db.rollback()
        logger.error(f"Failed to commit user update: {e}")
        raise HTTPException(status_code=500, detail=f"Database update failed: {str(e)}")

    # Cache Invalidation：系统角色 / 业务角色 / 权限变更后同时清权限缓存与 auth:api_key 缓存
    try:
        service = PermissionService(db)
        await service.invalidate_cached_permissions_for_users([user_id])
    except Exception as e:
        logger.error(f"Failed to clear permission/auth cache for user {user_id}: {e}")
    
    role_ids = [r.id for r in user.roles]
    role_names = [r.name for r in user.roles]

    return {
        "id": user.id,
        "user_name": user.user_name,
        "real_name": user.real_name,
        "role": user.role,
        "dept_code": user.dept_code,
        "org_path": user.org_path,
        "extra_data": user.extra_data,
        "role_ids": role_ids,
        "role_names": role_names,
        "remark": user.remark,
        "status": user.status,
        "created_at": user.created_at.isoformat() if user.created_at else None,
        "updated_at": user.updated_at.isoformat() if user.updated_at else None,
        "allowed_resources": []
    }


async def _send_review_result_mail(user: User, approved: bool):
    """审核结果通知，返回 (sent, error)。

    强制走**全局** SMTP（已决策）：这是系统发给用户的通知，若走用户个人配置，
    用户把个人 SMTP 关掉或填错就永远收不到审核结果——而这恰恰是他能否登录的前提。
    """
    from starlette.concurrency import run_in_threadpool

    from app.services.email_delivery_service import (
        EmailDeliveryService, build_review_mail,
    )

    if not (user.email or "").strip():
        return False, "该用户未填写邮箱"

    settings = await EmailDeliveryService.load_global_smtp_settings()
    if settings is None:
        return False, "平台邮件服务未启用或配置不完整"

    subject, body = build_review_mail(user.user_name, approved, settings.sender_name)
    ok, message = await run_in_threadpool(
        EmailDeliveryService.send_mail, settings, [user.email], subject, body
    )
    if not ok:
        logger.warning("审核结果邮件发送失败: user=%s reason=%s", user.user_name, message)
    return ok, (None if ok else message)


async def _send_password_reset_mail(
    user: User, password: str, settings: Any
) -> tuple[bool, str | None]:
    """把系统生成的临时密码发到用户邮箱，返回 (sent, error)。

    强制走**全局** SMTP（与审核结果邮件同因）：这封邮件决定用户还能不能登录，
    走个人 SMTP 配置的话，配置错的人就永久收不到。``settings`` 由调用方查一次
    传进来——批量 200 人时不必每人再查一遍平台配置。
    """
    from starlette.concurrency import run_in_threadpool

    from app.services.app_public_url_service import get_app_public_url
    from app.services.email_delivery_service import (
        EmailDeliveryService, build_password_reset_mail,
    )

    if not (user.email or "").strip():
        return False, "该用户未填写邮箱"

    platform_url = await get_app_public_url()
    subject, body = build_password_reset_mail(
        user.user_name, password, settings.sender_name, platform_url or ""
    )
    ok, message = await run_in_threadpool(
        EmailDeliveryService.send_mail, settings, [user.email], subject, body
    )
    if not ok:
        # 只记用户名与原因，绝不把明文密码写进日志
        logger.warning("重置密码邮件发送失败: user=%s reason=%s", user.user_name, message)
    return ok, (None if ok else message)


@router.put("/users/{user_id}/departments")
async def set_user_departments(
    user_id: int,
    request: SetUserDepartmentsRequest,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session),
):
    """整集保存用户部门归属。

    users.dept_code / org_path 是主部门快照，只能由 DepartmentService 统一维护；
    接口层不得直接改这两列，否则快照会与 is_primary 关系脱节，行级过滤随之失效。
    """
    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")

    if request.dept_ids and request.dept_codes:
        raise HTTPException(status_code=400, detail="dept_ids 与 dept_codes 只能给一种")

    service = DepartmentService(db)
    dept_ids = [int(i) for i in request.dept_ids]
    if request.dept_codes:
        dept_ids = []
        for code in request.dept_codes:
            dept = await service.get_by_code(code)
            if dept is None:
                raise HTTPException(status_code=400, detail=f"部门编码 {code} 不存在")
            dept_ids.append(int(dept.id))

    primary_dept_id = request.primary_dept_id
    if request.primary_dept_code:
        primary = await service.get_by_code(request.primary_dept_code)
        if primary is None:
            raise HTTPException(
                status_code=400, detail=f"主部门编码 {request.primary_dept_code} 不存在"
            )
        primary_dept_id = int(primary.id)

    try:
        await service.set_user_departments(user_id, dept_ids, primary_dept_id)
        await db.commit()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    from app.services.fs_share_access import invalidate_user_acl_snapshots

    await invalidate_user_acl_snapshots([user_id])

    return {
        "ok": True,
        "dept_ids": dept_ids,
        "primary_dept_id": primary_dept_id,
    }


@router.patch("/users/{user_id}/status")
async def update_user_status(
    user_id: int,
    request: UpdateStatusRequest,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session)
):
    """
    更新用户状态（启用 / 禁用 / 待审核），并可在审核通过时顺带分配业务角色。
    """
    if request.status not in (0, 1, 2):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="status must be 0 (disabled), 1 (enabled) or 2 (pending_review)",
        )

    current_user_id = admin.get("user_id")
    try:
        current_user_id = int(current_user_id) if current_user_id else None
    except (ValueError, TypeError):
        logger.warning(f"Failed to convert current_user_id to int: {current_user_id}")
    
    if user_id == current_user_id and request.status == 0:
        raise HTTPException(status_code=403, detail="Cannot disable yourself")

    # 角色存在性必须在改状态之前校验：否则状态已提交、角色写入却因外键失败，
    # 请求以 500 收场，管理员会看到「审核失败」但实际上账号已经启用。
    role_ids = request.role_ids
    if role_ids is not None:
        from app.models.permission import Role

        requested = list(dict.fromkeys(int(rid) for rid in role_ids))
        if requested:
            found = (
                await db.execute(select(Role.id).where(Role.id.in_(requested)))
            ).scalars().all()
            if set(found) != set(requested):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="包含不存在的业务角色，请刷新后重试",
                )
        role_ids = requested

    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # 记录审核前的状态：只有「待审核 → 启用/禁用」才是审核动作。
    # 用它区分审核与日常启停，避免管理员事后启停账号时给用户发骚扰邮件，
    # 而且不需要额外字段或动作类型参数。
    was_pending = user.status == USER_STATUS_PENDING_REVIEW

    user.status = request.status
    await db.commit()

    # 审核通过时顺带分配业务角色：role_ids=None 表示不触碰，[] 表示清空
    if request.status == 1 and role_ids is not None:
        try:
            await PermissionService(db).update_user_roles(user_id, role_ids)
        except Exception as e:
            logger.error(f"Failed to update roles for user {user_id}: {e}")
            raise HTTPException(status_code=500, detail="业务角色分配失败，请重试")
    
    # Security: Clear Redis cache to force re-authentication
    try:
        await AuthService.invalidate_user_auth_cache(
            user_id, db=db, api_key_hash=user.api_key_hash, revoke_sessions=True
        )
        await PermissionService(db).invalidate_cached_permissions_for_users([user_id])
    except Exception as e:
        logger.error(f"Failed to clear user cache: {e}")

    # 审核结果通知：尽力而为，绝不影响审核结果本身。
    # 放在所有可能抛错的动作之后，避免角色分配失败（500）时用户却已收到「已通过」邮件。
    email_sent = False
    email_error: Optional[str] = None
    if was_pending and user.status in (USER_STATUS_ENABLED, USER_STATUS_DISABLED):
        email_sent, email_error = await _send_review_result_mail(
            user, approved=(user.status == USER_STATUS_ENABLED)
        )

    return {
        "message": "User status updated successfully",
        "email_sent": email_sent,
        "email_error": email_error,
    }


class NotifyReviewMailRequest(BaseModel):
    # 显式传事件而不是从当前状态推断：重发往往发生在用户状态已被改动之后，
    # 从状态推断会发出与实际审核决定不符的文案。
    approved: bool


@router.post(
    "/users/{user_id}/notify-review-mail",
    dependencies=[Depends(require_permission("element", "element:user:edit"))],
)
async def notify_review_mail(
    user_id: int,
    request: NotifyReviewMailRequest,
    db: AsyncSession = Depends(get_db_session),
):
    """重发审核结果邮件。"""
    target = await db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    if target.status == USER_STATUS_PENDING_REVIEW:
        raise HTTPException(status_code=400, detail="该用户仍在待审核状态，无需重发通知")

    sent, error = await _send_review_result_mail(target, approved=request.approved)
    return {"ok": sent, "message": "已发送" if sent else (error or "发送失败")}


@router.patch("/users/batch-status")
async def batch_update_user_status(
    request: BatchUpdateStatusRequest,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session)
):
    """
    批量启用 / 禁用用户。

    约定：
    - 批量禁用时自动跳过当前登录账号，计入 skipped_self（其余目标照常执行）；
    - 不存在的用户 ID 计入 not_found；
    - 状态落库后清除认证与权限缓存，禁用立即生效（已登录会话被踢下线）。
    """
    if request.status not in (0, 1):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="status must be 0 (disabled) or 1 (enabled)"
        )

    # 去重并保持顺序，避免重复 ID 造成计数错乱
    target_ids = list(dict.fromkeys(request.user_ids or []))
    if not target_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="user_ids cannot be empty"
        )
    if len(target_ids) > BATCH_STATUS_MAX_USERS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Too many users in one request (max {BATCH_STATUS_MAX_USERS})"
        )

    current_user_id = admin.get("user_id")
    try:
        current_user_id = int(current_user_id) if current_user_id else None
    except (ValueError, TypeError):
        logger.warning(f"Failed to convert current_user_id to int: {current_user_id}")
        current_user_id = None

    # 安全规则：禁止批量禁用自己，但不因此中断整批操作
    skipped_self = 0
    if request.status == 0 and current_user_id is not None and current_user_id in target_ids:
        target_ids = [uid for uid in target_ids if uid != current_user_id]
        skipped_self = 1

    if not target_ids:
        return {"updated": 0, "skipped_self": skipped_self, "not_found": 0, "updated_ids": []}

    result = await db.execute(select(User).where(User.id.in_(target_ids)))
    users = result.scalars().all()
    found_ids = {u.id for u in users}
    not_found = sum(1 for uid in target_ids if uid not in found_ids)

    if not users:
        return {
            "updated": 0,
            "skipped_self": skipped_self,
            "not_found": not_found,
            "updated_ids": []
        }

    # 提交前快照 id / api_key_hash，清缓存阶段不再依赖 ORM 提交后状态
    targets = [(user.id, user.api_key_hash) for user in users]

    for user in users:
        user.status = request.status
    await db.commit()

    updated_ids = [uid for uid, _ in targets]

    # Security: Clear Redis cache to force re-authentication
    try:
        from app.services.auth_service import AuthService
        from app.services.permission_service import PermissionService

        for uid, api_key_hash in targets:
            await AuthService.invalidate_user_auth_cache(
                uid, db=db, api_key_hash=api_key_hash, revoke_sessions=True
            )
        await PermissionService(db).invalidate_cached_permissions_for_users(updated_ids)
    except Exception as e:
        logger.error(f"Failed to clear user cache in batch: {e}")

    logger.info(
        "Batch user status updated to %s by %s: updated=%s, skipped_self=%s, not_found=%s",
        request.status,
        admin.get("user_name"),
        len(updated_ids),
        skipped_self,
        not_found,
    )

    return {
        "updated": len(updated_ids),
        "skipped_self": skipped_self,
        "not_found": not_found,
        "updated_ids": updated_ids
    }

@router.get("/api-key/{user_id}")
async def get_user_api_key(
    user_id: int,
    current_user: dict = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get decrypted API Key.
    """
    current_user_id = current_user.get("user_id")
    current_role = current_user.get("role")
    
    try:
        current_user_id = int(current_user_id) if current_user_id else None
    except (ValueError, TypeError):
        logger.warning(f"Failed to convert current_user_id to int: {current_user_id}")
    
    if current_role != "admin" and user_id != current_user_id:
        service = PermissionService(db)
        can_view = await service.check_permission(
            int(current_user_id), "element", "element:user:view_key"
        )
        if not can_view:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Missing permission element:user:view_key",
            )
        
    api_key = await AuthService.get_decrypted_api_key(user_id, db=db)
    
    if not api_key:
        raise HTTPException(status_code=404, detail="API Key not found or decryption failed")
        
    return {
        "user_id": user_id,
        "api_key": api_key
    }

@router.delete("/users/{user_id}")
async def delete_user(
    user_id: int,
    admin: dict = Depends(require_permission("element", "element:user:delete")),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Delete a user.
    """
    current_user_id = admin.get("user_id")
    try:
        current_user_id = int(current_user_id) if current_user_id else None
    except (ValueError, TypeError):
        logger.warning(f"Failed to convert current_user_id to int: {current_user_id}")
    
    if user_id == current_user_id:
        raise HTTPException(status_code=403, detail="Cannot delete yourself")
        
    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
        
    if user.role == "admin" and user.user_name == "admin":
         raise HTTPException(status_code=403, detail="Cannot delete system admin")
         
    # Store hash for cache clearing
    api_key_hash = user.api_key_hash
         
    # 1. Clean up non-relationship data (permissions and scheduled tasks)
    from app.models.task import AgentScheduledTask
    
    # 先记下任务 ID，删完库里的行后同步摘除调度器 Job，避免留下到点空跑的僵尸调度
    task_ids = list(
        (await db.execute(
            select(AgentScheduledTask.id).where(AgentScheduledTask.user_id == user_id)
        )).scalars().all()
    )

    await db.execute(delete(ResourcePermission).where(ResourcePermission.user_id == user_id))
    await db.execute(delete(AgentScheduledTask).where(AgentScheduledTask.user_id == user_id))
    
    # 2. Use ORM relationship to clean up UserRoleRelation
    # This avoids StaleDataError because SQLAlchemy will track the deletion
    user.roles = []
    await db.flush()

    # 部门两张表同样没有外键（用户决策），必须显式清理，否则留下悬挂归属
    await db.execute(delete(UserDepartment).where(UserDepartment.user_id == user_id))

    # 兜底再按 user_id 显式删一次：上面依赖 roles 集合已被完整加载，而 MySQL 侧这张表
    # 没有外键约束（见 db-prod/V27），漏删就会留下指向不存在用户的悬挂行——
    # 线上出现过「角色列表显示 1 人、点开抽屉 0 位成员」正是这类数据。
    await db.execute(delete(UserRoleRelation).where(UserRoleRelation.user_id == user_id))

    # 技能分享：两个方向都要清（他分享出去的、别人分享给他的）。
    # skill_shares 与部门两张表同一惯例——数据库层不建物理外键，漏删只会留下悬挂行；
    # 但 PENDING 分享还占着一份快照目录，必须先把磁盘上的东西回收，再删数据库记录。
    from app.models.skill_share import SkillShare
    from app.services.skill_share_service import remove_share_snapshot

    share_scope = or_(
        SkillShare.source_user_id == user_id,
        SkillShare.target_user_id == user_id,
    )
    share_rows = (await db.execute(select(SkillShare).where(share_scope))).scalars().all()
    share_snapshots_to_remove = [
        share_row.snapshot_path for share_row in share_rows if share_row.snapshot_path
    ]
    await db.execute(delete(SkillShare).where(share_scope))

    # 个人 MCP 分享：同样两个方向都清。payload 只是数据库里的 JSON 快照，
    # 没有磁盘目录要回收，直接删行即可。
    from app.models.mcp_share import McpServerShare

    mcp_share_scope = or_(
        McpServerShare.source_user_id == user_id,
        McpServerShare.target_user_id == user_id,
    )
    await db.execute(delete(McpServerShare).where(mcp_share_scope))

    # 工作台视图分享：同样两个方向都清。删除发送人时连同其批次一起删；删除接收人时
    # 只删自己的接收行，并仅清理因此失去全部接收人的批次，避免影响同批次的其他接收人。
    from app.models.portal_notification import PortalNotification
    from app.models.workbench_view_share import (
        PortalWorkbenchViewShare,
        PortalWorkbenchViewShareRecipient,
    )

    sent_share_ids = list(
        (
            await db.execute(
                select(PortalWorkbenchViewShare.id).where(
                    PortalWorkbenchViewShare.source_user_id == user_id
                )
            )
        )
        .scalars()
        .all()
    )
    received_share_ids = list(
        (
            await db.execute(
                select(PortalWorkbenchViewShareRecipient.share_id).where(
                    PortalWorkbenchViewShareRecipient.target_user_id == user_id
                )
            )
        )
        .scalars()
        .all()
    )

    await db.execute(
        delete(PortalWorkbenchViewShareRecipient).where(
            PortalWorkbenchViewShareRecipient.target_user_id == user_id
        )
    )
    await db.execute(
        delete(PortalWorkbenchViewShareRecipient).where(
            PortalWorkbenchViewShareRecipient.share_id.in_(
                select(PortalWorkbenchViewShare.id).where(
                    PortalWorkbenchViewShare.source_user_id == user_id
                )
            )
        )
    )
    await db.execute(
        delete(PortalWorkbenchViewShare).where(
            PortalWorkbenchViewShare.source_user_id == user_id
        )
    )
    orphan_share_ids: list[str] = []
    if received_share_ids:
        orphan_share_ids = list(
            (
                await db.execute(
                    select(PortalWorkbenchViewShare.id).where(
                        PortalWorkbenchViewShare.id.in_(received_share_ids),
                        ~select(PortalWorkbenchViewShareRecipient.id)
                        .where(
                            PortalWorkbenchViewShareRecipient.share_id
                            == PortalWorkbenchViewShare.id
                        )
                        .exists(),
                    )
                )
            )
            .scalars()
            .all()
        )
        if orphan_share_ids:
            await db.execute(
                delete(PortalWorkbenchViewShare).where(
                    PortalWorkbenchViewShare.id.in_(orphan_share_ids)
                )
            )

    # 分享批次被删后，双方站内通知会变成点不开的死链。只删指向已删批次的分享通知；
    # 删除人自己收到的通知仍由后面的按 user_id 清理兜底。
    affected_share_ids = list(dict.fromkeys([*sent_share_ids, *orphan_share_ids]))
    if affected_share_ids:
        await db.execute(
            delete(PortalNotification).where(
                PortalNotification.resource_type == "workbench_view_share",
                PortalNotification.resource_id.in_(affected_share_ids),
            )
        )

    # 会话在线分享、文件在线分享与智能体分享请求同样不建物理外键（见各模型注释），
    # 删除用户时必须一并清理，否则离职/已删账号发出的「永久有效」公开分享链接会继续在公网存活。
    # 注意 ConversationShare / FileShare 的 owner_user_id 为 VARCHAR(64)，必须传 str(user_id)。
    from app.models.agent_share import AgentShareRequest
    from app.models.conversation_share import ConversationShare
    from app.models.file_share import FileShare

    user_id_str = str(user_id)
    await db.execute(
        delete(ConversationShare).where(ConversationShare.owner_user_id == user_id_str)
    )
    await db.execute(delete(FileShare).where(FileShare.owner_user_id == user_id_str))
    await db.execute(
        delete(AgentShareRequest).where(
            or_(
                AgentShareRequest.owner_user_id == user_id,
                AgentShareRequest.recipient_user_id == user_id,
            )
        )
    )

    # 个人 MCP：孤儿的服务行没人能再访问（归属校验按 user_id 全挡），
    # 但 server_name 是全局唯一索引，名字会被永久占用，别人起同名直接 400。
    # 因此随用户一起清掉；工具缓存表没有级联外键，必须自己先删。
    from app.models.mcp import McpOutboundAuditLog, McpServer, McpToolCache

    owned_server_ids = list(
        (
            await db.execute(
                select(McpServer.id).where(
                    McpServer.scope == "personal",
                    McpServer.user_id == user_id,
                )
            )
        )
        .scalars()
        .all()
    )
    if owned_server_ids:
        await db.execute(
            delete(McpToolCache).where(McpToolCache.server_id.in_(owned_server_ids))
        )
        await db.execute(
            delete(McpOutboundAuditLog).where(
                McpOutboundAuditLog.server_id.in_(owned_server_ids)
            )
        )
        await db.execute(delete(McpServer).where(McpServer.id.in_(owned_server_ids)))

    # 发布谱系：这里沿用「下架」语义而不是物理删记录。
    # 删记录会毁掉审核轨迹（谁提交、谁审核、审核意见）并把 platform_skill_id（唯一索引）
    # 永远对不上历史引用；因此 V180/V81 把 source_user_id / submitted_by 改为可空，
    # 删除用户时：已发布的平台技能真的从公共库消失（删物化目录），记录只解绑作者。
    from datetime import datetime

    from app.models.skill_publication import SkillPublication, SkillPublicationVersion
    from app.services.skill_publication_service import (
        cleanup_publication_snapshot,
        remove_materialized_skill,
    )

    now = datetime.now()
    revoked_platform_skill_ids: list[str] = []
    pub_snapshots_to_remove: list[str] = []
    revoked_materialized_targets: list[tuple[str, str | None]] = []
    publication_rows = (
        await db.execute(
            select(SkillPublication)
            .where(SkillPublication.source_user_id == user_id)
            # 与并发审批/下架串行：不加行锁时两边可能各自基于旧状态写回，
            # 出现「刚被管理员下架的版本又被删除用户流程当成已发布」的半写结果。
            .with_for_update()
        )
    ).scalars().all()
    for publication in publication_rows:
        versions = (
            await db.execute(
                select(SkillPublicationVersion).where(
                    SkillPublicationVersion.publication_id == publication.id
                ).with_for_update()
            )
        ).scalars().all()
        recorded_materialized_path: str | None = None
        for version in versions:
            if version.status == "PENDING":
                # 作者没了，待审版本不会再有人接，直接按「撤销」收尾；磁盘快照待 db.commit() 后统一回收
                version.status = "WITHDRAWN"
                version.withdrawn_at = now
                if version.snapshot_path:
                    pub_snapshots_to_remove.append(version.snapshot_path)
            elif version.status == "APPROVED":
                # 保留 snapshot_path：与 revoke_published_version 一致，快照是物化来源
                if version.materialized_path and not recorded_materialized_path:
                    recorded_materialized_path = version.materialized_path
                version.status = "REVOKED"
                version.reviewed_at = now
                # 系统动作，不指向任何用户：历史读侧据此显示「系统」，
                # 而不是把原审核人误当成下架人
                version.reviewed_by = None
                version.materialized_path = None
                if not (version.review_comment or "").strip():
                    version.review_comment = "作者账号已删除，平台版本随之下架"
        # 在线判据是 current_version 非空（版本事实），不是会被「作者又提交了一版」
        # 改写的汇总 status。历史数据里存在 status=PENDING 但仍在线发布过的谱系；
        # 只看 status == PUBLISHED 会漏下架——目录删了、库里仍写着已发布。
        if publication.current_version is not None or publication.status == "PUBLISHED":
            if publication.platform_skill_id:
                revoked_materialized_targets.append(
                    (publication.platform_skill_id, recorded_materialized_path)
                )
                revoked_platform_skill_ids.append(publication.platform_skill_id)
            publication.current_version = None
            publication.revoked_at = now
            # 本次是删除作者触发的系统下架，不指向任何用户（读侧显示「系统」）。
            publication.revoked_by = None
        if publication.status in {"PUBLISHED", "PENDING"}:
            publication.status = "UNPUBLISHED"
        if publication.revoked_by == user_id:
            # 已被其他管理员下架的历史记录必须保留下架人审计；只有下架人是
            # 即将被删除的本人时，才为外键约束解绑。这里必须是独立 if：
            # 重新提交后的记录可能 status=PENDING 但仍带着上一次自下架的 revoked_by，
            # 若用 elif 会被上面的状态归一分支跳过，留下悬空外键。
            publication.revoked_by = None
        publication.source_user_id = None
        publication.updated_at = now

    # 他给别人留下的审核 / 撤销痕迹：只解绑，不动别人的发布记录
    await db.execute(
        update(SkillPublicationVersion)
        .where(SkillPublicationVersion.submitted_by == user_id)
        .values(submitted_by=None)
    )
    await db.execute(
        update(SkillPublicationVersion)
        .where(SkillPublicationVersion.reviewed_by == user_id)
        .values(reviewed_by=None)
    )
    await db.execute(
        update(SkillPublicationVersion)
        .where(SkillPublicationVersion.withdrawn_by == user_id)
        .values(withdrawn_by=None)
    )
    await db.execute(
        update(SkillPublication)
        .where(SkillPublication.revoked_by == user_id)
        .values(revoked_by=None)
    )

    # 团队空间：两张表同样不建物理外键。人删了但授权行留着，一旦自增 id 被复用，
    # 新用户会凭空继承旧授权（对团队文件是读甚至写）；他拥有的空间也会失去负责人。
    # 处置口径见 `fs_share_access.detach_user_from_fs_shares`（与技能发布谱系一致：
    # 有审计价值的只解绑，其余物理删，所有者置 0 表示无主待管理员接管）。
    from app.services.fs_share_access import (
        detach_user_from_fs_shares,
        invalidate_acl_snapshot,
    )

    _fs_acl_cleanup = await detach_user_from_fs_shares(db, user_id)

    # 报表运行记录与门户通知：user_id 外键在迁移里没有级联——portal_saved_report_runs
    # 两库都缺 ON DELETE CASCADE，portal_notifications 的 PG baseline 也缺；只要该用户
    # 被这两张表引用，DELETE ai_agent_users 就会直接撞外键 500。runs 还可能指向别人
    # 分享给该用户的报表（report_id 属于他人），不会随 owner 级联删除，必须按 user_id 清。
    from app.models.portal_notification import PortalNotification
    from app.models.saved_report import PortalSavedReportRun

    await db.execute(
        delete(PortalSavedReportRun).where(PortalSavedReportRun.user_id == user_id)
    )
    await db.execute(
        delete(PortalNotification).where(PortalNotification.user_id == user_id)
    )

    # 3. Finally delete the user
    await db.delete(user)
    await db.commit()

    # 磁盘清理一律延后至 db.commit() 成功后执行，防止删除用户事务回滚却已永久删掉线上技能与快照
    for snapshot_path in share_snapshots_to_remove:
        try:
            remove_share_snapshot(snapshot_path)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "[Users] 删除用户 %s 后回收分享快照 %s 失败: %s",
                user_id,
                snapshot_path,
                exc,
            )
    for snapshot_path in pub_snapshots_to_remove:
        try:
            cleanup_publication_snapshot(snapshot_path)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "[Users] 删除用户 %s 后回收待审快照 %s 失败: %s",
                user_id,
                snapshot_path,
                exc,
            )
    for platform_skill_id, recorded_materialized_path in revoked_materialized_targets:
        try:
            remove_materialized_skill(
                platform_skill_id=platform_skill_id,
                materialized_path=recorded_materialized_path,
            )
        except Exception as exc:  # 脏数据不能反过来让删用户失败
            logger.warning(
                "[Users] 删除用户 %s 后移除平台技能 %s 失败: %s",
                user_id,
                platform_skill_id,
                exc,
            )

    # 作者注销后，其发布的平台技能目录已物理删除；还要清理智能体白名单/会话挂载/
    # 凭据绑定等下游引用，并让发现缓存与发布谱系缓存立刻失效。必须放在 commit 之后：
    # remove_skill_references 内部会 commit（mark_platform_skill_publications_revoked），
    # 在用户删除事务中途调用会把半截删除提前落库。
    for platform_skill_id in dict.fromkeys(revoked_platform_skill_ids):
        try:
            from app.services.skill_rename_service import remove_skill_references

            report = await remove_skill_references(
                db, skill_id=platform_skill_id, scope="global", actor=admin
            )
            for warning in report.get("warnings") or []:
                logger.warning(
                    "[Users] 删除用户 %s 后平台技能 %s 引用清理警告: %s",
                    user_id,
                    platform_skill_id,
                    warning,
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "[Users] 删除用户 %s 后清理平台技能 %s 引用失败: %s",
                user_id,
                platform_skill_id,
                exc,
            )
    if revoked_platform_skill_ids:
        try:
            from app.services.ai.runtime.agentscope.workspace import (
                invalidate_skill_discovery_cache_globally,
            )

            await invalidate_skill_discovery_cache_globally(
                reason="delete_user_platform_skills"
            )
        except Exception:  # noqa: BLE001
            pass
        try:
            from app.services.skill_publication_service import (
                clear_published_skill_lineage_cache,
            )

            clear_published_skill_lineage_cache()
        except Exception:  # noqa: BLE001
            pass

    # 团队空间授权/所有者可能在上面被清掉：缓存代号必须**提交之后**才换代
    # （未提交时换代会让并发请求把「还没删掉的授权」以新版本号缓存住，撤权多锁一个 TTL）。
    if _fs_acl_cleanup.get("acl_changed"):
        await invalidate_acl_snapshot([user_id])
    
    # Remove scheduler jobs for the deleted tasks
    if task_ids:
        try:
            from app.services.ai.scheduler_service import scheduler_service
            for task_id in task_ids:
                await scheduler_service.remove_task(task_id)
        except Exception as e:
            logger.error(f"Failed to remove scheduler jobs for deleted user {user_id}: {e}")
    
    # Security: Clear Redis cache
    try:
        from app.services.auth_service import AuthService
        from app.services.permission_service import PermissionService
        await AuthService.invalidate_user_auth_cache(
            user_id, db=db, api_key_hash=api_key_hash, revoke_sessions=True
        )
        await PermissionService(db).invalidate_cached_permissions_for_users([user_id])
    except Exception as e:
        logger.error(f"Failed to clear user cache: {e}")
    
    return {"message": "User deleted successfully"}

@router.post("/users/{user_id}/reset-key")
async def reset_user_api_key(
    user_id: int,
    admin: dict = Depends(require_permission("element", "element:user:reset_key")),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Reset user API Key.
    """
    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
        
    new_api_key = await AuthService.reset_api_key(user_id, db=db)
    
    if not new_api_key:
        raise HTTPException(status_code=500, detail="Failed to reset API Key")

    # 换掉凭据不等于吊销会话：会话令牌是独立于 api_key_hash 的 Redis 键，不按 user_id
    # 成批吊销的话，「管理员重置 Key」之后对方手里的会话仍然有效，重置等于没重置。
    # （用户自助重置是唯一例外：它刻意不退出现有会话，见 auth.py 对应端点的说明。）
    try:
        await AuthService.invalidate_user_auth_cache(user_id, revoke_sessions=True)
    except Exception as e:
        logger.error(f"Failed to revoke sessions after API Key reset for user {user_id}: {e}")
        
    return {
        "message": "API Key reset successfully",
        "user_id": user_id,
        "api_key": new_api_key
    }

@router.post("/users/{user_id}/set-password")
async def set_user_password(
    user_id: int,
    request: SetPasswordRequest,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session)
):
    """
    管理员为指定用户设置/重置登录密码。
    """
    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # 校验密码复杂度（等保要求）
    valid, msg = AuthService.validate_password_complexity(request.password, username=user.user_name)
    if not valid:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=msg)

    # bcrypt 限制密码长度为 72 字节
    password_bytes = request.password.encode('utf-8')
    if len(password_bytes) > 72:
        password = password_bytes[:72].decode('utf-8', errors='ignore')
    else:
        password = request.password

    success = await AuthService.set_user_password(user_id, password, db=db)
    if not success:
        raise HTTPException(status_code=500, detail="密码设置失败")

    # 代设/重置密码后必须吊销该用户全部会话：与用户自助改密同口径（见 auth.py 的
    # change_password）。否则「管理员发现账号被盗 → 改密码」之后，对方手里的会话
    # 依然有效，改密等于没改。长时效 API Key 不在会话索引里，不受影响。
    try:
        await AuthService.revoke_sessions_for_user(user_id)
    except Exception as exc:
        logger.warning("代设密码后吊销会话失败 user_id=%s: %s", user_id, exc)

    return {"status": "success", "message": "密码设置成功", "user_id": user_id}

@router.post("/users/batch-set-password")
async def batch_set_user_password(
    request: BatchSetPasswordRequest,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session)
):
    """
    批量修改多个用户的登录密码（统一新密码）。

    约定与 ``batch-status`` 一致：
    - 去重保序；空列表 / 超过上限直接 400；
    - 自动跳过当前登录账号并计入 skipped_self——否则管理员会把自己踢下线；
    - 不存在的 ID 计入 not_found；
    - 「密码不能包含用户名」逐用户判定：撞上的用户计入 failed 并给出原因，其余
      照常改密。不能因为某个用户名叫得像密码片段就让整批失败；
    - 改密成功后吊销该用户全部会话，与单用户 set-password 同口径。
    """
    target_ids = list(dict.fromkeys(request.user_ids or []))
    if not target_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="user_ids cannot be empty"
        )
    if len(target_ids) > BATCH_STATUS_MAX_USERS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Too many users in one request (max {BATCH_STATUS_MAX_USERS})"
        )

    # 与用户名无关的通用校验先做一次：不合规就不必查库、也不必逐个报同一句话。
    valid, msg = AuthService.validate_password_complexity(request.password)
    if not valid:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=msg)

    current_user_id = admin.get("user_id")
    try:
        current_user_id = int(current_user_id) if current_user_id else None
    except (ValueError, TypeError):
        logger.warning(f"Failed to convert current_user_id to int: {current_user_id}")
        current_user_id = None

    skipped_self = 0
    if current_user_id is not None and current_user_id in target_ids:
        target_ids = [uid for uid in target_ids if uid != current_user_id]
        skipped_self = 1

    if not target_ids:
        return {
            "updated": 0,
            "updated_ids": [],
            "failed": [],
            "skipped_self": skipped_self,
            "not_found": 0,
        }

    result = await db.execute(select(User).where(User.id.in_(target_ids)))
    users = result.scalars().all()
    found_ids = {u.id for u in users}
    not_found = sum(1 for uid in target_ids if uid not in found_ids)
    by_id = {u.id: u for u in users}

    updated_ids: List[int] = []
    failed: List[Dict[str, Any]] = []

    # 按请求顺序处理，失败明细的顺序与管理员勾选顺序一致
    for uid in target_ids:
        user = by_id.get(uid)
        if user is None:
            continue
        ok, reason = AuthService.validate_password_complexity(
            request.password, username=user.user_name
        )
        if not ok:
            failed.append({"user_id": uid, "user_name": user.user_name, "reason": reason})
            continue
        if not await AuthService.set_user_password(uid, request.password, db=db):
            failed.append(
                {"user_id": uid, "user_name": user.user_name, "reason": "密码写入失败"}
            )
            continue
        updated_ids.append(uid)
        try:
            await AuthService.revoke_sessions_for_user(uid)
        except Exception as exc:
            logger.warning("批量改密后吊销会话失败 user_id=%s: %s", uid, exc)

    if updated_ids:
        try:
            await PermissionService(db).invalidate_cached_permissions_for_users(updated_ids)
        except Exception as exc:
            logger.warning("批量改密后清理权限缓存失败: %s", exc)

    logger.info(
        "Batch password reset by %s: updated=%s, skipped_self=%s, not_found=%s, failed=%s",
        admin.get("user_name"),
        len(updated_ids),
        skipped_self,
        not_found,
        [(f["user_name"], f["reason"]) for f in failed],
    )

    return {
        "updated": len(updated_ids),
        "updated_ids": updated_ids,
        "failed": failed,
        "skipped_self": skipped_self,
        "not_found": not_found,
    }


@router.get("/users/mail-service-status")
async def get_mail_service_status(
    admin: dict = Depends(require_permission("element", "element:user:edit")),
):
    """「邮件重置密码」的可用性判定：平台全局 SMTP 是否配置完整。

    单独放一个轻量端点而不是塞进用户列表：这个状态只跟平台配置有关，与分页、
    筛选、关键字都无关，前端进页面取一次即可。
    """
    from app.services.email_delivery_service import EmailDeliveryService

    try:
        settings = await EmailDeliveryService.load_global_smtp_settings()
    except Exception as exc:
        logger.warning("查询平台邮件服务状态失败: %s", exc)
        return {"available": False, "reason": "平台邮件服务状态查询失败"}

    if settings is None:
        return {
            "available": False,
            "reason": "平台邮件服务未启用或配置不完整，无法通过邮件下发密码",
        }
    return {"available": True, "reason": ""}


@router.post("/users/batch-reset-password")
async def batch_reset_user_password(
    request: BatchResetPasswordRequest,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session)
):
    """
    批量重置密码：系统生成随机密码，逐封发到用户邮箱。

    三条硬约束：
    - 平台邮件服务未启用直接 400（前端按钮本来就是灰的，这里兜住绕过前端的调用）；
    - 没填邮箱的用户跳过并计入 skipped_no_email，不能因为一个人没邮箱让整批失败；
    - **先发信、后落库**：发信失败的用户保持原密码不变。反过来做的话，SMTP 抖一下
      就会留下「密码已改、邮件没收到」的账号——用户不知道新密码，管理员也不知道，
      这个账号等于废了。
    """
    target_ids = list(dict.fromkeys(request.user_ids or []))
    if not target_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="user_ids cannot be empty"
        )
    if len(target_ids) > BATCH_STATUS_MAX_USERS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Too many users in one request (max {BATCH_STATUS_MAX_USERS})"
        )

    from app.services.email_delivery_service import EmailDeliveryService

    smtp_settings = await EmailDeliveryService.load_global_smtp_settings()
    if smtp_settings is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="平台邮件服务未启用或配置不完整，无法通过邮件重置密码"
        )

    current_user_id = admin.get("user_id")
    try:
        current_user_id = int(current_user_id) if current_user_id else None
    except (ValueError, TypeError):
        logger.warning(f"Failed to convert current_user_id to int: {current_user_id}")
        current_user_id = None

    skipped_self = 0
    if current_user_id is not None and current_user_id in target_ids:
        target_ids = [uid for uid in target_ids if uid != current_user_id]
        skipped_self = 1

    if not target_ids:
        return {
            "reset": 0,
            "reset_ids": [],
            "skipped_self": skipped_self,
            "skipped_no_email": [],
            "not_found": 0,
            "failed": [],
        }

    result = await db.execute(select(User).where(User.id.in_(target_ids)))
    users = result.scalars().all()
    found_ids = {u.id for u in users}
    not_found = sum(1 for uid in target_ids if uid not in found_ids)
    by_id = {u.id: u for u in users}

    reset_ids: List[int] = []
    skipped_no_email: List[Dict[str, Any]] = []
    failed: List[Dict[str, Any]] = []

    for uid in target_ids:
        user = by_id.get(uid)
        if user is None:
            continue

        if not (user.email or "").strip():
            skipped_no_email.append({"user_id": uid, "user_name": user.user_name})
            continue

        try:
            new_password = AuthService.generate_compliant_password(
                username=user.user_name
            )
        except Exception as exc:
            failed.append({
                "user_id": uid,
                "user_name": user.user_name,
                "reason": f"随机密码生成失败：{exc}",
            })
            continue

        sent, error = await _send_password_reset_mail(user, new_password, smtp_settings)
        if not sent:
            failed.append({
                "user_id": uid,
                "user_name": user.user_name,
                "reason": error or "邮件发送失败",
            })
            continue

        if not await AuthService.set_user_password(uid, new_password, db=db):
            failed.append({
                "user_id": uid,
                "user_name": user.user_name,
                "reason": "密码写入失败（邮件已发出，请重试重置）",
            })
            continue

        reset_ids.append(uid)
        try:
            await AuthService.revoke_sessions_for_user(uid)
        except Exception as exc:
            logger.warning("批量重置密码后吊销会话失败 user_id=%s: %s", uid, exc)

    if reset_ids:
        try:
            await PermissionService(db).invalidate_cached_permissions_for_users(reset_ids)
        except Exception as exc:
            logger.warning("批量重置密码后清理权限缓存失败: %s", exc)

    logger.info(
        "Batch password reset by mail by %s: reset=%s, skipped_self=%s, "
        "skipped_no_email=%s, not_found=%s, failed=%s",
        admin.get("user_name"),
        len(reset_ids),
        skipped_self,
        [item["user_name"] for item in skipped_no_email],
        not_found,
        [(f["user_name"], f["reason"]) for f in failed],
    )

    return {
        "reset": len(reset_ids),
        "reset_ids": reset_ids,
        "skipped_self": skipped_self,
        "skipped_no_email": skipped_no_email,
        "not_found": not_found,
        "failed": failed,
    }


@router.post("/users/{user_id}/disable-2fa")
async def disable_user_two_factor(
    user_id: int,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session)
):
    """
    管理员强制关闭指定用户的两步验证 (2FA / TOTP)。
    """
    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    user.two_factor_enabled = 0
    user.two_factor_secret = None
    await db.commit()

    logger.info(f"Admin {admin.get('user_name')} disabled 2FA for user {user.user_name} (ID: {user_id})")
    return {"status": "success", "message": f"用户 {user.user_name} 的两步验证已成功关闭", "user_id": user_id}

@router.get("/resources/available")
async def get_available_resources(
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get all available resources for permission assignment.
    """
    from app.core.v1_api_access import get_assignable_v1_api_resources
    from app.services.metadata_service import MetadataService
    from app.models.agent import AIAgent
    
    # 1. Agents
    agent_stmt = select(AIAgent.id, AIAgent.name, AIAgent.display_name).where(
        AIAgent.is_enabled == True,
        AIAgent.is_system == True
    )
    agent_rows = (await db.execute(agent_stmt)).all()
    
    agents = [{"id": r.id, "name": r.display_name or r.name, "key": r.id} for r in agent_rows]
    
    # 2. Metadata Datasets
    meta_datasets = await MetadataService.get_datasets(db)
    datasets = [{"id": str(d.id), "name": d.display_name or d.name, "key": str(d.id)} for d in meta_datasets]
    
    # 3. APIs
    apis = get_assignable_v1_api_resources()

    return {
        "agents": agents,
        "metadata": datasets,
        "apis": apis
    }

# ---------------------------------------------------------------------------
# 智能体级资源限制（用户/角色 × 单个智能体的排除机制）
#
# 与全局禁用资源的关系：有效禁用 = 全局禁用 ∪ 该智能体的智能体级禁用。这里只读写
# 「智能体级」那一层（agent_id 等于目标值的行），绝不触碰全局行，也不动其它智能体的行。
# 详见 docs/superpowers/specs/2026-10-13-agent-scoped-resource-restrictions-design.md
# ---------------------------------------------------------------------------


@router.get("/agents/{agent_id}/restrictable-resources")
async def get_agent_restrictable_resources(
    agent_id: str,
    user_id: Optional[int] = Query(None, description="按用户视角回填 forbidden_globally"),
    role_id: Optional[int] = Query(None, description="按角色视角回填 forbidden_globally"),
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session),
):
    """该智能体**实际绑定**的可限制资源（内置工具 / MCP 分组 / 公共技能 / 个人技能）。

    候选不是"平台全部资源"而是这个智能体的绑定集合，管理员才能在其上做排除。
    每项带 ``forbidden_globally``：全局已禁的项在弹框里置灰只读（排除机制只增不减）。

    ``user_id`` / ``role_id`` 是**视角**参数，弹框要靠它算出"这个主体已经全局禁了哪些"。
    漏传时所有项都会被算成"未全局禁用"、全部可勾选，管理员会误以为能在智能体层面
    **放开**全局禁用（实际不会）——这是设计文档明确警告过的误用。所以这里不再静默接受：
    缺参数时记一条 warning，让这类调用在日志里可见，而不是安静地给出误导性结果。
    """
    if user_id is None and role_id is None:
        logger.warning(
            "[agent-scope] restrictable-resources called without user_id/role_id; "
            "forbidden_globally will be all-false and every item will look selectable"
        )
    from app.services.agent_scoped_restrictions import (
        build_restrictable_resources,
        list_personal_skill_metas,
    )

    agent = await db.get(AIAgent, agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")

    globally_tools: set[str] = set()
    globally_skills: set[str] = set()
    person: Optional[dict] = None
    if user_id is not None:
        person = (await db.execute(select(User).where(User.id == int(user_id)))).scalar_one_or_none()
    if person is not None:
        perms = await PermissionService(db).get_user_permissions(int(user_id))
        globally_tools = set(perms.permissions.forbidden_tools or [])
        globally_skills = set(perms.permissions.forbidden_skills or [])
    elif role_id is not None:
        role_perms = await PermissionService(db).get_role_permissions(int(role_id))
        globally_tools = set(role_perms.permissions.forbidden_tools or [])
        globally_skills = set(role_perms.permissions.forbidden_skills or [])

    # 个人技能必须按**目标**视角取：
    # - 配用户时看该用户自己的个人技能。传当前登录管理员会让管理员看到自己的私有技能，
    #   而目标用户真正拥有的技能一个都不显示；
    # - 配角色时角色没有个人技能（个人技能属于账号），必须传空——否则会把管理员的
    #   私有技能塞进角色的可限制清单，等于凭空给角色造出条目。
    personal_skill_owner: Optional[dict] = None
    if person is not None:
        personal_skill_owner = {"id": person.id, "user_name": person.user_name}

    try:
        return await build_restrictable_resources(
            db,
            agent_id=agent_id,
            globally_forbidden_tools=globally_tools,
            globally_forbidden_skills=globally_skills,
            personal_skills=list_personal_skill_metas(personal_skill_owner),
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except RuntimeError as exc:
        # 未迁移时 _supports_agent_scope 会抛 RuntimeError：给出可操作的提示而不是 500
        raise HTTPException(status_code=409, detail=str(exc))


@router.get("/users/{user_id}/agent-restrictions/{agent_id}")
async def get_user_agent_restrictions(
    user_id: int,
    agent_id: str,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session),
):
    """该用户在该智能体上的智能体级限制（不含全局项）。"""
    try:
        data = await PermissionService(db).get_agent_scoped_forbidden_ids(
            user_id=user_id, agent_id=agent_id
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {"agent_id": agent_id, **data}


@router.put("/users/{user_id}/agent-restrictions/{agent_id}")
async def update_user_agent_restrictions(
    user_id: int,
    agent_id: str,
    body: AgentRestrictionUpdate,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session),
):
    """覆盖式写入该用户的智能体级限制（只动该 agent 的行）。"""
    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    try:
        data = await PermissionService(db).update_agent_scoped_forbidden_ids(
            user_id=user_id,
            agent_id=agent_id,
            forbidden_tools=body.forbidden_tools,
            forbidden_skills=body.forbidden_skills,
        )
        # 服务层自己 commit（与其它 update_* 一致）——这里不再重复提交，
        # 否则会出现"提交两次"，且缓存失效发生在第一次提交之前。
    except RuntimeError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        await db.rollback()
        logger.exception("Failed to update agent restrictions for user %s", user_id)
        raise HTTPException(status_code=400, detail=f"Failed to save agent restrictions: {exc}")
    return {"agent_id": agent_id, **data}


@router.get("/roles/{role_id}/agent-restrictions/{agent_id}")
async def get_role_agent_restrictions(
    role_id: int,
    agent_id: str,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session),
):
    """该角色在该智能体上的智能体级限制（不含全局项）。"""
    try:
        data = await PermissionService(db).get_agent_scoped_forbidden_ids(
            role_id=role_id, agent_id=agent_id
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {"agent_id": agent_id, **data}


@router.put("/roles/{role_id}/agent-restrictions/{agent_id}")
async def update_role_agent_restrictions(
    role_id: int,
    agent_id: str,
    body: AgentRestrictionUpdate,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session),
):
    """覆盖式写入该角色的智能体级限制（只动该 agent 的行）。"""
    role = (await db.execute(select(Role).where(Role.id == role_id))).scalar_one_or_none()
    if not role:
        raise HTTPException(status_code=404, detail="Role not found")
    try:
        data = await PermissionService(db).update_agent_scoped_forbidden_ids(
            role_id=role_id,
            agent_id=agent_id,
            forbidden_tools=body.forbidden_tools,
            forbidden_skills=body.forbidden_skills,
        )
        # 同上：提交由服务层负责，避免二次提交与失效早于提交。
    except RuntimeError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        await db.rollback()
        logger.exception("Failed to update agent restrictions for role %s", role_id)
        raise HTTPException(status_code=400, detail=f"Failed to save agent restrictions: {exc}")
    return {"agent_id": agent_id, **data}


@router.get("/agent-restrictions/counts")
async def get_agent_restriction_counts(
    user_id: Optional[int] = Query(None),
    role_id: Optional[int] = Query(None),
    agent_ids: str = Query("", description="逗号分隔的智能体 id 列表"),
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session),
):
    """**一次**返回多个智能体的智能体级限制清单，供权限页卡片的角标取齐。

    为什么不返回「已禁数目」：角标口径必须与弹框完全一致——弹框会把**全局已禁用**的项
    排除在计数外（界面上它们置灰不可选），如果这里图省事返回一个 COUNT，两个数字就会
    对不上，管理员会看到"角标 3、打开只有 1 项"。所以这里返回与 GET 单智能体完全相同的
    清单结构，由前端复用同一个计数函数——顺便让弹框打开时直接命中缓存。

    逐个 GET 会让打开一次权限页发出 N 个请求（N = 已授权智能体数），因此用一次
    ``agent_id IN (...)`` 查询聚合。
    """
    ids = [item.strip() for item in (agent_ids or "").split(",") if item.strip()]
    if not ids:
        return {"restrictions": {}}
    if user_id is None and role_id is None:
        raise HTTPException(status_code=400, detail="user_id 或 role_id 必须提供一个")

    try:
        # 未迁移时没有作用域列：返回空清单（而不是报错让整个权限页打不开）
        if not await PermissionService(db)._supports_agent_scope():
            return {"restrictions": {agent_id: {"forbidden_tools": [], "forbidden_skills": []} for agent_id in ids}}
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    from sqlalchemy import text

    subject_column = "user_id" if user_id is not None else "role_id"
    subject_value = int(user_id if user_id is not None else role_id)
    placeholders = ", ".join(f":aid_{index}" for index in range(len(ids)))
    params = {f"aid_{index}": value for index, value in enumerate(ids)}
    params["subject"] = subject_value

    rows = (
        await db.execute(
            text(
                f"SELECT agent_id, resource_type, resource_id "
                f"FROM ai_agent_resource_permissions "
                f"WHERE {subject_column} = :subject AND agent_id IN ({placeholders}) "
                # TRUE 而非整型：PG 的 enabled 是 BOOLEAN，不接受整型字面量（MySQL 视 TRUE 为 1）
                f"AND enabled = TRUE "
                f"AND resource_type IN ('forbidden_tool', 'forbidden_skill')"
            ).bindparams(**params)
        )
    ).all()

    restrictions: Dict[str, Dict[str, List[str]]] = {
        agent_id: {"forbidden_tools": [], "forbidden_skills": []} for agent_id in ids
    }
    seen: Dict[str, Dict[str, set]] = {
        agent_id: {"forbidden_tools": set(), "forbidden_skills": set()} for agent_id in ids
    }
    for agent_id, resource_type, resource_id in rows:
        agent_key = str(agent_id)
        if agent_key not in restrictions:
            continue
        bucket = "forbidden_skills" if resource_type == "forbidden_skill" else "forbidden_tools"
        value = str(resource_id)
        if value in seen[agent_key][bucket]:
            continue
        seen[agent_key][bucket].add(value)
        restrictions[agent_key][bucket].append(value)
    return {"restrictions": restrictions}
