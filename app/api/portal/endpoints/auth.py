from fastapi import APIRouter, Depends, HTTPException, status, Response, Header, Request, BackgroundTasks, File, UploadFile
from fastapi.responses import JSONResponse
import logging
import re
from typing import Any, Dict, Optional
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession
from app.core import avatar_assets
from app.core.config import settings
from app.core.dependencies import (
    is_secure_request as _is_secure_request,
    require_any_permission,
    require_api_key,
    require_permission,
)
from app.core.orm import get_db_session
from app.core.redis import get_redis
from app.services.auth_service import AuthService, sso_login_capabilities
from app.services.login_log_service import LoginLogService

logger = logging.getLogger(__name__)

router = APIRouter()

# `_is_secure_request` 的实现已上移至 app/core/dependencies.py：`require_api_key` 在
# 续期会话 Cookie 时同样需要它，集中一处以免两边的 Cookie 属性判断发生漂移。


# 门户登录态 Cookie。名字刻意不叫 admin_token：它服务的是「门户前端」的登录态，
# 普通 user 角色同样使用，叫 admin_token 会让读者误以为是管理员专属。
PORTAL_SESSION_COOKIE_NAME = "portal_session"


#: 登录失败 reason 的统一词表。
#:
#: 之前 local / sso 直接把 service 的 status 原值（fail / error_not_found /
#: error_disabled）写进 reason，而前端「失败原因」下拉枚举的是
#: bad_credential / not_provisioned / account_disabled —— 两套词表对不上，
#: 于是「按原因筛选」永远筛不到本地与 SSO 的口令错误，列表里还直接显示原始码。
_LOGIN_REASON_ALIASES = {
    "fail": "bad_credential",
    "error_not_found": "not_provisioned",
    "error_disabled": "account_disabled",
}


def _login_reason(status: str) -> str:
    """把 service 的状态码折算成前端可筛选的 reason 词表。"""
    return _LOGIN_REASON_ALIASES.get(status, status)


def _client_ip(request: Request) -> str:
    """取真实客户端 IP，供登录日志使用。

    与失败锁定共用 AuthService.resolve_client_ip，避免「日志里是代理 IP、
    锁定判定用真实 IP」这种两处口径不一致。辅助函数自身不允许抛错 ——
    它只为记日志服务，不能反过来把登录弄挂。
    """
    try:
        raw = AuthService.resolve_client_ip(request) or ""
    except Exception:  # noqa: BLE001
        raw = request.client.host if request.client else ""

    # 只接受真正的 IP 形态。测试用的 ASGI transport 会把 request.client.host
    # 变成 MagicMock 对象，直接 str() 会把 "<MagicMock name='mock.client.host'...>"
    # 写进日志表 —— 界面上就会出现这种脏数据。代理返回异常字符串时同理。
    text = str(raw or "").strip()
    if not _IPV4_OR_V6_RE.match(text):
        return ""
    return text[:50]


#: 宽松的 IP 形态校验：v4 / v6 / 带端口的 v4。不追求严格，只挡掉非 IP 的脏值。
_IPV4_OR_V6_RE = re.compile(r"^(?:\d{1,3}(?:\.\d{1,3}){3}(?::\d{1,5})?|[0-9a-fA-F:]{2,45})$")


def _user_agent(request: Request) -> Optional[str]:
    raw = request.headers.get("user-agent")
    text = str(raw or "").strip()
    if not text:
        return None
    # 同样挡掉 mock / 异常对象：以 "<" 开头的都是对象 repr，不是真实 UA
    if text.startswith("<") or "MagicMock" in text:
        return None
    return text[:255]


async def _issue_portal_session_cookie(
    http_request: Request,
    response: Response,
    user_id: int,
    user: dict,
    db: AsyncSession,
    credential: str,
    *,
    prewarm_cache: bool = True,
) -> str:
    """下发门户登录态 cookie，并返回实际下发的凭据。

    PORTAL_SESSION_TOKEN_ENABLED 开启时改用不透明会话令牌，浏览器不再持有真实
    API Key；开关关闭或 Redis 不可用时自动回退到真实 API Key，保证登录始终可用。
    """
    session_token = None
    if settings.PORTAL_SESSION_TOKEN_ENABLED:
        session_token = await AuthService.create_portal_session(int(user_id), db=db)

    issued = session_token or credential
    response.set_cookie(
        key=PORTAL_SESSION_COOKIE_NAME,
        value=issued,
        httponly=True,
        max_age=86400,
        samesite="lax",
        secure=_is_secure_request(http_request),
    )

    # 会话令牌已在 create_portal_session 内写入认证缓存；真实 API Key 才需要预热
    if not session_token and prewarm_cache:
        await AuthService.register_online_state(credential, user)

    return issued


# 嵌入会话 Cookie：独立于 portal_session，避免顶掉用户自己的门户登录态。
EMBED_SESSION_COOKIE_NAME = "embed_session"
EMBED_SESSION_COOKIE_MAX_AGE = 86400


def _set_embed_session_cookie(
    http_request: Request,
    response: Response,
    session_token: str,
) -> None:
    """下发 embed_session（HttpOnly），使嵌入页刷新后无需再依赖 URL 里的长期 Key。

    独立于 portal_session：两者 path 均为 `/`，共用同名 Cookie 会互相覆盖，导致打开
    嵌入页时顶掉用户自己的门户登录态。

    SameSite 取 lax：同源嵌入（平台内 iframe）可正常携带；跨站第三方 iframe 需改为
    SameSite=None 且必须 HTTPS，属后续阶段。
    """
    response.set_cookie(
        key=EMBED_SESSION_COOKIE_NAME,
        value=session_token,
        httponly=True,
        max_age=EMBED_SESSION_COOKIE_MAX_AGE,
        samesite="lax",
        secure=_is_secure_request(http_request),
    )


class LoginRequest(BaseModel):
    api_key: Optional[str] = Field(None, description="API 密钥", json_schema_extra={"example": "S63B_..."})
    username: Optional[str] = Field(None, description="用户名")
    password: Optional[str] = Field(None, description="密码")
class SSOLoginRequest(BaseModel):
    username: str = Field(..., description="SSO 用户名")
    password: str = Field(..., description="SSO 密码")
    # 登录方式：local（门户本地密码）/ ad（域账号）。不传就用服务端 SSO_LOGIN_DEFAULT_TYPE，
    # 这样前端还没升级时行为不变。别名保留 portal-web 协议里的 camelCase 写法，
    # 两种 key 都能收；枚举校验放在 service 层（归一化逻辑和服务端默认值要在一起）。
    login_type: Optional[str] = Field(
        None, alias="loginType", description="登录方式：local / ad，缺省取服务端配置"
    )

    model_config = ConfigDict(populate_by_name=True)


#: 账号名规则：3–32 位，字母开头，仅允许字母/数字/下划线/中划线/点。
#: 比管理员「创建用户」更严（那边不做格式校验）；只约束自助注册，不影响存量账号。
USER_NAME_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9._-]{2,31}$")

#: 与 ai_agent_users.real_name(50) / remark(255) 的字段长度对齐
REAL_NAME_MAX_LENGTH = 50
REMARK_MAX_LENGTH = 255

REGISTER_SUCCESS_MESSAGE = "注册申请已提交，请等待管理员审核"
DUPLICATE_USER_NAME_MESSAGE = "该账号名已被占用，请更换后重试"
DUPLICATE_USER_EMAIL_MESSAGE = "该邮箱已被其他账号使用"
USER_NAME_FORMAT_MESSAGE = "账号名需为 3–32 位、以字母开头，仅可包含字母、数字、下划线、中划线与点"
USER_NAME_AVAILABLE_MESSAGE = "该账号名可以使用"
EMAIL_FORMAT_MESSAGE = "邮箱格式不正确，请检查后重试"
EMAIL_AVAILABLE_MESSAGE = "该邮箱可以使用"
EMAIL_UNCHANGED_MESSAGE = "与当前邮箱一致"


class RegisterRequest(BaseModel):
    user_name: str = Field(..., description="账号名（3–32 位，字母开头）")
    real_name: str = Field(..., description="用户姓名")
    email: Optional[str] = Field(None, description="邮箱，选填；填写后全局唯一")
    password: str = Field(..., description="登录密码（须符合等保复杂度要求）")
    remark: Optional[str] = Field(None, description="备注（可选，最多 255 字）")


async def _registration_enabled() -> bool:
    """注册功能是否开启。默认关闭：配置缺失即视为关闭。"""
    from app.services.config_service import (
        USER_REGISTRATION_ENABLED_KEY,
        ConfigService,
    )

    return await ConfigService.get(USER_REGISTRATION_ENABLED_KEY) == "true"


@router.get("/register/available", summary="预检注册账号名是否可用")
async def check_register_user_name(
    http_request: Request,
    user_name: str = "",
    db: AsyncSession = Depends(get_db_session),
):
    """账号名可用性预检，供注册表单边输边查。

    **安全取舍**：本接口是「账号名是否存在」的判定器，天然可被用于用户名枚举。
    三重对冲：① 仅当注册功能开启时才存在（关闭时返回 403，等于接口不存在）；
    ② 按 IP 走独立且更严的限流（60 次/小时，见 AuthService.REGISTER_CHECK_IP_LIMIT），
    靠它批量枚举在时间上不可行；③ 不作任何额外信息回显（不透露占用者的姓名、状态）。
    """
    if not await _registration_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="系统当前未开放账号注册，请联系管理员开通",
        )

    client_ip = AuthService.resolve_client_ip(http_request)
    if await AuthService.is_registration_check_rate_limited(client_ip):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="账号名校验过于频繁，请稍后再试",
        )

    normalized = (user_name or "").strip()
    if not USER_NAME_PATTERN.match(normalized):
        return {
            "status": "success",
            "data": {
                "available": False,
                "reason": "invalid",
                "message": USER_NAME_FORMAT_MESSAGE,
            },
        }

    if await AuthService.is_user_name_taken(normalized, db=db):
        return {
            "status": "success",
            "data": {
                "available": False,
                "reason": "taken",
                "message": DUPLICATE_USER_NAME_MESSAGE,
            },
        }

    return {
        "status": "success",
        "data": {
            "available": True,
            "reason": "ok",
            "message": USER_NAME_AVAILABLE_MESSAGE,
        },
    }


@router.post("/register", summary="提交账号注册申请")
async def register(
    http_request: Request,
    request: RegisterRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db_session),
):
    """自助注册：创建待审核账号，不返回任何身份信息。

    校验顺序即错误优先级：开关 → 限流 → 格式 → 等保 → 积压上限 → 重名 → 落库。
    """
    from sqlalchemy import select
    from sqlalchemy.exc import IntegrityError

    from app.models.user import (
        USER_STATUS_PENDING_REVIEW,
        User,
    )

    # 1. 开关：注册功能默认关闭，关闭时即便直接打接口也必须拒绝
    if not await _registration_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="系统当前未开放账号注册，请联系管理员开通",
        )

    user_name = (request.user_name or "").strip()
    real_name = (request.real_name or "").strip()
    remark = (request.remark or "").strip() or None

    # 邮箱选填。strict=True 让格式错误明确 400，而不是被静默丢弃——
    # 用户填了邮箱却因为格式问题没存上，会以为以后能收到通知。
    raw_email = (getattr(request, "email", None) or "").strip()
    try:
        email = AuthService.normalize_email(raw_email, strict=True) if raw_email else None
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    # 2. 限流：先于格式校验，避免绕过计数。
    #    来源维度只在「能确信该地址标识真实来源」时生效（见 resolve_rate_limit_source）：
    #    反代在异机/异 Pod 时 client.host 是反代自身，若照用会让全平台共用一个计数器，
    #    「5 次/小时」静默退化成「全平台每小时只能注册 5 个」。账号名维度始终生效。
    client_ip = AuthService.resolve_rate_limit_source(http_request)
    if await AuthService.is_registration_rate_limited(client_ip, user_name):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="注册申请提交过于频繁，请 1 小时后再试",
        )

    # 3. 格式
    if not USER_NAME_PATTERN.match(user_name):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=USER_NAME_FORMAT_MESSAGE,
        )
    if not real_name or len(real_name) > REAL_NAME_MAX_LENGTH:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"请填写用户姓名（不超过 {REAL_NAME_MAX_LENGTH} 字）",
        )
    if remark is not None and len(remark) > REMARK_MAX_LENGTH:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"备注不超过 {REMARK_MAX_LENGTH} 字",
        )

    # 4. 密码等保复杂度（与修改密码、管理员设密同一实现）
    valid, message = AuthService.validate_password_complexity(
        request.password, username=user_name
    )
    if not valid:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=message)

    # 5. 积压上限：与来源、请求头、部署拓扑都无关的兜底。
    #    前面的两个限流维度都可能因为来源判定失效而少一层，这一层保证「不管谁在刷，
    #    待审核队列都不会无限膨胀」——受伤的是管理员的审核负担和库表体积，不是某个用户。
    pending = await AuthService.count_pending_registrations(db=db)
    if pending >= AuthService.REGISTER_PENDING_LIMIT:
        logger.warning(
            "待审核申请已积压 %s 条（上限 %s），拒绝新注册申请",
            pending,
            AuthService.REGISTER_PENDING_LIMIT,
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="当前待审核的注册申请过多，请稍后重试或联系管理员先行处理",
        )

    # 6. 重名：与「账号名预检」共用同一判定，覆盖全部状态
    #    （禁用/待审核账号同样占用账号名），且大小写不敏感。
    if await AuthService.is_user_name_taken(user_name, db=db):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=DUPLICATE_USER_NAME_MESSAGE,
        )

    # 6.1 邮箱唯一性：与账号名同口径（任意状态都算占用，大小写不敏感）
    if email and await AuthService.is_user_email_taken(email, db=db):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=DUPLICATE_USER_EMAIL_MESSAGE,
        )

    # 6. 落库：待审核 + 预签发 API Key（审核通过后密码登录依赖它下发会话）
    try:
        await AuthService.generate_api_key(
            user_name,
            real_name=real_name,
            remark=remark,
            role="user",
            status=USER_STATUS_PENDING_REVIEW,
            email=email,
            db=db,
        )
    except IntegrityError as exc:
        # 并发下两个请求同时通过唯一性检查时由唯一索引兜底。
        # 必须先判断是哪个索引冲突：注册接口同时受账号名与邮箱两个唯一键约束，
        # 一律报「账号名已被占用」会让用户改错字段、反复试不通。
        await db.rollback()
        detail = (
            DUPLICATE_USER_EMAIL_MESSAGE
            if AuthService.is_email_unique_violation(exc)
            else DUPLICATE_USER_NAME_MESSAGE
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)

    user_id = (
        await db.execute(select(User.id).where(User.user_name == user_name))
    ).scalar_one()
    await AuthService.set_user_password(user_id, request.password, db=db)

    # 通知管理员：尽力而为，且走后台任务。
    # ① 必须传 None：绝不能把请求作用域的 session 带进后台任务 —— 响应返回后它已关闭，
    #    若恰好落在另一个事件循环上还会报 attached to a different loop；
    # ② 不 await：SMTP 是同步阻塞且有超时的，放响应前会把注册接口一起拖慢；
    # ③ 响应体保持不变：是否发出通知属于平台内部信息，不能回传给注册者。
    from app.services.email_delivery_service import EmailDeliveryService

    background_tasks.add_task(
        EmailDeliveryService.notify_admins_of_pending_registration, user_id, None
    )

    return {"status": "success", "message": REGISTER_SUCCESS_MESSAGE}

async def _ui_mode_payload(db: AsyncSession, user_id: int) -> dict:
    """登录 / me 响应里的界面模式字段。

    路由守卫与登录落地页读的是 localStorage 里的登录快照（同步、零请求），
    所以「被禁的模式 / 还能用的模式 / 是谁禁的」必须跟登录结果一起下发——
    否则被禁用专业模式的账号会先按本机缓存闪一次专业页面，再被纠正回来。
    """
    from app.services.ui_mode_policy import UI_MODES, UiModePolicy, effective_policy

    try:
        policy = await effective_policy(db, int(user_id))
    except Exception as e:  # noqa: BLE001 - 登录不能因为策略解析失败而失败
        logger.warning("Failed to resolve ui mode policy for user %s: %s", user_id, e)
        policy = UiModePolicy()

    return {
        "blocked_ui_modes": [mode for mode in UI_MODES if mode in policy.blocked],
        "ui_mode_allowed": [mode for mode in UI_MODES if mode not in policy.blocked],
        "ui_mode_blocked_by": policy.blocked_by,
    }


@router.post("/sso/login", summary="SSO 用户登录")
async def sso_login(
    http_request: Request,
    request: SSOLoginRequest, 
    response: Response,
    db: AsyncSession = Depends(get_db_session)
):
    """
    Yovole SSO 统一认证登录接口
    """
    from app.services.config_service import ConfigService
    if await ConfigService.get("yovole_sso_enabled") != "true":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="SSO 统一认证登录已被禁用"
        )

    # 两种登录方式都被管理员关掉时，整个接口对外关闭：前端已经禁用输入框了，
    # 这里再拦一道，避免直接 curl 接口还能拿到认证结果。
    if not sso_login_capabilities()["enabled_types"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="SSO 登录方式均已关闭，请联系管理员"
        )

    result = await AuthService.authenticate_sso_user(
        request.username, request.password, login_type=request.login_type, db=db
    )

    # 成功与失败都记（与本地登录同一口径），login_type 记录 SSO 子方式
    await LoginLogService.record(
        user_name=request.username,
        user_id=int(result["user"]["user_id"]) if result.get("user") else None,
        auth_method="sso",
        login_type=request.login_type or sso_login_capabilities()["default_type"],
        success=(result["status"] == "success"),
        reason=None if result["status"] == "success" else _login_reason(result["status"]),
        client_ip=_client_ip(http_request),
        user_agent=_user_agent(http_request),
    )

    if result["status"] == "success":
        user = result["user"]
        user_id = int(user["user_id"])
        api_key = await AuthService.get_decrypted_api_key(user_id, db=db)
        
        if not api_key:
             raise HTTPException(500, "User has no valid API Key for session")

        # 下发会话凭据（开关开启时为不透明会话令牌）
        api_key = await _issue_portal_session_cookie(
            http_request, response, user_id, user, db, api_key
        )
        # 记录用户登录时间
        await AuthService.record_user_login(user_id, db=db)

        # 聚合权限信息返回给前端
        from app.services.permission_service import PermissionService
        perm_service = PermissionService(db)
        perms_response = await perm_service.get_user_permissions(user_id)
        
        return {
            "status": "success",
            "data": {
                **user,
                "roles": list(perms_response.roles or []),
                "permissions": perms_response.permissions.model_dump(),
                **await _ui_mode_payload(db, user_id),
            }
        }
    elif result["status"] == "error_not_found":
         raise HTTPException(status_code=401, detail=result["message"])
    elif result["status"] == "error_disabled":
         raise HTTPException(status_code=403, detail=result["message"])
    else:
         raise HTTPException(status_code=401, detail=result["message"])

@router.post("/login", summary="用户登录")
async def login(
    http_request: Request,
    request: LoginRequest, 
    response: Response,
    db: AsyncSession = Depends(get_db_session)
):
    """
    用户登录接口 (支持 API Key 或 账号密码)
    """
    user = None
    
    # 1. API Key Login
    if request.api_key:
        user = await AuthService.verify_api_key(request.api_key, db=db)
        if not user:
            # 失败时拿不到用户名，只记 Key 前 16 位便于对账（绝不记完整 Key）
            await LoginLogService.record(
                user_name=(request.api_key or "")[:16] or "unknown",
                auth_method="apikey",
                success=False,
                reason="invalid_api_key",
                client_ip=_client_ip(http_request),
                user_agent=_user_agent(http_request),
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="无效的 API Key"
            )
        await LoginLogService.record(
            user_name=user.get("user_name") or "",
            user_id=int(user["user_id"]) if user.get("user_id") else None,
            auth_method="apikey",
            success=True,
            client_ip=_client_ip(http_request),
            user_agent=_user_agent(http_request),
        )
        api_key = request.api_key
        # 下发会话凭据（开关开启时为不透明会话令牌）；verify_api_key 已预热过缓存
        api_key = await _issue_portal_session_cookie(
            http_request,
            response,
            int(user["user_id"]),
            user,
            db,
            request.api_key,
            prewarm_cache=False,
        )
        await AuthService.record_user_login(int(user["user_id"]), db=db)

    # 2. Password Login
    elif request.username and request.password:
        # 在线暴力破解防护：失败次数达到阈值后在本窗口内直接拒绝
        if await AuthService.is_login_locked(request.username):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=(
                    "登录失败次数过多，请在 "
                    f"{AuthService.LOGIN_FAILURE_WINDOW_SECONDS // 60} 分钟后重试"
                ),
            )

        # 检查密码长度，bcrypt 限制密码长度为 72 字节
        password_bytes = request.password.encode('utf-8')
        if len(password_bytes) > 72:
            # 截断密码到 72 字节并解码回字符串
            password = password_bytes[:72].decode('utf-8', errors='ignore')
        else:
            password = request.password
        
        result = await AuthService.verify_user_password(request.username, password, db=db)
        if result["status"] == "fail":
            await AuthService.record_login_failure(request.username)
        # 成功与失败统一记一条，reason 直接落分支状态码
        # （fail → 折算成 bad_credential / pending_review / error_no_password …）
        await LoginLogService.record(
            user_name=request.username,
            user_id=int(result["user"]["user_id"]) if result.get("user") else None,
            auth_method="local",
            success=(result["status"] == "success"),
            reason=None if result["status"] == "success" else _login_reason(result["status"]),
            client_ip=_client_ip(http_request),
            user_agent=_user_agent(http_request),
        )
        if result["status"] == "success":
            await AuthService.clear_login_failures(request.username)
            user = result["user"]
            user_id = int(user["user_id"])

            # 2FA 检查：若开启了 Google 二次验证，不下发正式 Session Cookie，返回临时票据
            if user.get("two_factor_enabled"):
                two_factor_token = await AuthService.create_2fa_pending_token(user_id)
                return {
                    "status": "two_factor_required",
                    "data": {
                        "two_factor_required": True,
                        "two_factor_token": two_factor_token,
                        "user_name": user["user_name"],
                        "real_name": user.get("real_name") or user["user_name"]
                    }
                }

            api_key = await AuthService.get_decrypted_api_key(user_id, db=db)
            
            if not api_key:
                 raise HTTPException(500, "User has no valid API Key for session")

            # 下发会话凭据（开关开启时为不透明会话令牌）
            api_key = await _issue_portal_session_cookie(
                http_request, response, user_id, user, db, api_key
            )
            # 记录用户登录时间
            await AuthService.record_user_login(user_id, db=db)
        elif result["status"] == "error_no_password":
             raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, 
                detail=result["message"]
            )
        elif result["status"] == "pending_review":
             # 待审核是正常流程中的中间态，必须给出明确提示，
             # 否则申请人会误以为账号被拒而反复联系管理员。
             raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=result["message"]
            )
        else:
             raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=result["message"]
            )
    else:
        raise HTTPException(
            status_code=400,
            detail="必须提供 API Key 或 用户名/密码"
        )
    
    # 聚合权限信息返回给前端
    from app.services.permission_service import PermissionService
    user_id_int = int(user["user_id"])
    perm_service = PermissionService(db)
    perms_response = await perm_service.get_user_permissions(user_id_int)
    
    return {
        "status": "success",
        "data": {
            **user,
            "roles": list(perms_response.roles or []),
            "permissions": perms_response.permissions.model_dump(),
            **await _ui_mode_payload(db, user_id_int),
        }
    }

class TwoFactorLoginRequest(BaseModel):
    # OAuth2 登录的待验证票据只放在 HttpOnly Cookie 里，请求体允许留空；
    # 本地密码登录仍按原方式在请求体里传 two_factor_token。
    two_factor_token: str = Field("", description="两步验证临时凭证（OAuth2 流程可留空）")
    code: str = Field(..., description="Google 身份验证器 6 位动态验证码")

@router.post("/login/2fa", summary="两步验证二次登录")
async def two_factor_login(
    http_request: Request,
    request: TwoFactorLoginRequest,
    response: Response,
    db: AsyncSession = Depends(get_db_session)
):
    """
    两步验证登录接口 (使用 6 位 TOTP 动态码验证)
    """
    from app.services.ldap_config import BUILTIN_PROTECTED_USERS
    from app.services.oauth2_login import (
        OAUTH2_2FA_COOKIE_NAME,
        OAUTH2_2FA_COOKIE_PATH,
        OAuth2AuthError,
        OAuth2LoginService,
        consume_oauth2_pending_context,
    )

    def _oauth2_2fa_error_response(status_code: int, detail: str) -> JSONResponse:
        err_resp = JSONResponse(status_code=status_code, content={"detail": detail})
        err_resp.delete_cookie(
            OAUTH2_2FA_COOKIE_NAME,
            path=OAUTH2_2FA_COOKIE_PATH,
            secure=_is_secure_request(http_request),
            httponly=True,
            samesite="lax",
        )
        return err_resp

    provided_token = (request.two_factor_token or "").strip()
    pending_cookie = http_request.cookies.get(OAUTH2_2FA_COOKIE_NAME) or ""
    two_factor_token = provided_token or pending_cookie
    cookie_driven_oauth2 = bool(pending_cookie and not provided_token)
    user = await AuthService.verify_and_consume_2fa_pending_token(
        two_factor_token,
        request.code,
        db=db
    )
    if not user:
        # 2FA 失败也要留痕：走两步验证的登录若整段不记日志，
        # 审计里会出现「密码对了但没有登录记录」的空白段。
        await LoginLogService.record(
            # 票据里存着 user_id，尽量记真实登录名 —— 用固定占位会让
            # 「按用户名查登录轨迹」在这条断掉。
            user_name=(await AuthService.peek_2fa_pending_username(two_factor_token, db=db)) or "(2fa_pending)",
            auth_method="2fa",
            success=False,
            reason="2fa_failed",
            client_ip=_client_ip(http_request),
            user_agent=_user_agent(http_request),
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="动态验证码错误或已失效，请重新输入"
        )

    user_id = int(user["user_id"])
    user_name = (user.get("user_name") or "")[:64]
    # 不能只按「票据来自 Cookie 还是请求体」判定 OAuth2 流程：OAuth2 与本地 2FA
    # 共用 auth:2fa_pending 键空间，若有人把 Cookie 里的票据抄进请求体提交，
    # 这里按 Redis 中是否存在 auth:oauth2:2fa_context 强制识别，防止绕过保护账号检查与延迟绑定。
    oauth2_context = None
    try:
        oauth2_context = await consume_oauth2_pending_context(
            await get_redis(), two_factor_token
        )
    except Exception:  # noqa: BLE001 - Redis 异常仅对 Cookie 驱动的 OAuth2 fail-closed
        logger.warning("读取 OAuth2 2FA 待绑定上下文失败", exc_info=True)
        oauth2_context = None

    is_oauth2_two_factor = cookie_driven_oauth2 or (oauth2_context is not None)
    if is_oauth2_two_factor:
        # OAuth2 首次绑定延后到平台 2FA 成功：上下文必须存在且绑定在此时才提交。
        # 没有上下文时不能悄悄跳过，否则该身份以后每次都要重新过 2FA，却永远绑不上。
        if oauth2_context is None or int(oauth2_context.get("user_id") or 0) != user_id:
            await LoginLogService.record(
                user_name=user_name or "(2fa_pending)",
                user_id=user_id,
                auth_method="2fa",
                success=False,
                reason="oauth2_invalid_state",
                client_ip=_client_ip(http_request),
                user_agent=_user_agent(http_request),
            )
            return _oauth2_2fa_error_response(
                status.HTTP_401_UNAUTHORIZED,
                "OAuth2 两步验证状态已失效，请重新登录",
            )

        # 已有绑定的账号在进入 2FA 窗口期内若被提权为系统管理员，仍必须拦下。
        if (
            user_name.strip().lower() in BUILTIN_PROTECTED_USERS
            or str(user.get("role") or "").strip().lower() == "admin"
        ):
            await LoginLogService.record(
                user_name=user_name or "(2fa_pending)",
                user_id=user_id,
                auth_method="2fa",
                success=False,
                reason="protected_account",
                client_ip=_client_ip(http_request),
                user_agent=_user_agent(http_request),
            )
            return _oauth2_2fa_error_response(
                status.HTTP_403_FORBIDDEN,
                "该账号不支持 OAuth2 登录，请使用本地账号",
            )

        provider = str(oauth2_context.get("provider") or "")
        subject = str(oauth2_context.get("subject") or "")
        if provider and subject:
            try:
                await OAuth2LoginService.finalize_pending_binding(
                    db,
                    user_id=user_id,
                    provider=provider,
                    subject=subject,
                )
            except OAuth2AuthError as exc:
                logger.warning("OAuth2 2FA 绑定提交失败: %s", exc.reason)
                await LoginLogService.record(
                    user_name=user_name or "(2fa_pending)",
                    user_id=user_id,
                    auth_method="2fa",
                    success=False,
                    reason=exc.reason,
                    client_ip=_client_ip(http_request),
                    user_agent=_user_agent(http_request),
                )
                return _oauth2_2fa_error_response(
                    status.HTTP_409_CONFLICT,
                    "OAuth2 身份绑定失败，请重新登录",
                )

    await LoginLogService.record(
        user_name=user_name,
        user_id=user_id,
        auth_method="2fa",
        success=True,
        client_ip=_client_ip(http_request),
        user_agent=_user_agent(http_request),
    )
    if pending_cookie:
        # OAuth2 的临时票据只在 Cookie 中；验证成功后立即清理，避免重复提交。
        response.delete_cookie(
            OAUTH2_2FA_COOKIE_NAME,
            path=OAUTH2_2FA_COOKIE_PATH,
            secure=_is_secure_request(http_request),
            httponly=True,
            samesite="lax",
        )
    
    api_key = await AuthService.get_decrypted_api_key(user_id, db=db)
    if not api_key:
        raise HTTPException(500, "User has no valid API Key for session")

    # 下发会话凭据（开关开启时为不透明会话令牌）
    api_key = await _issue_portal_session_cookie(
        http_request, response, user_id, user, db, api_key
    )
    # 记录用户登录时间
    await AuthService.record_user_login(user_id, db=db)

    # 聚合权限信息返回给前端
    from app.services.permission_service import PermissionService
    perm_service = PermissionService(db)
    perms_response = await perm_service.get_user_permissions(user_id)

    return {
        "status": "success",
        "data": {
            **user,
            "roles": list(perms_response.roles or []),
            "permissions": perms_response.permissions.model_dump(),
            **await _ui_mode_payload(db, user_id),
        }
    }

@router.post("/ldap/test", summary="测试 LDAP 连接（管理员）")
async def ldap_test_connection(
    admin: dict = Depends(require_permission("element", "element:system:config_save")),
):
    """分步回报：解析地址 → 服务账号 bind → 根 DN 检索 → 统计用户数。

    在容器里执行，不是浏览器所在机器 —— 容器到目录的网络策略必须先通。
    """
    from app.services.ldap_config import load_ldap_config
    from app.services.ldap_service import LdapService

    cfg = await load_ldap_config()
    data = await LdapService.test_connection(cfg)
    return {"status": "success", "data": data}


class LdapAttributeValuesRequest(BaseModel):
    attr: str = Field(..., max_length=64, description="目录属性名，如 department")
    limit: int = Field(200, ge=1, le=1000, description="最多扫描多少条对象")


class LdapCountUsersRequest(BaseModel):
    filter: str = Field(..., max_length=1024, description="用于试算的过滤器（不含 {login}）")


@router.post("/ldap/attribute-values", summary="聚合目录属性的真实取值（管理员）")
async def ldap_attribute_values(
    request: LdapAttributeValuesRequest,
    admin: dict = Depends(
        require_any_permission(
            ("element", "element:system:config_save"),
            ("element", "element:user:edit"),
        )
    ),
):
    """某个属性在目录里的去重取值与计数 —— 给「过滤器向导」做下拉。

    让管理员从真实存在的值里选，而不是手打一个可能永远匹配不到的值。
    """
    from app.services.ldap_config import load_ldap_config
    from app.services.ldap_service import LdapError, LdapService

    cfg = await load_ldap_config()
    if not cfg.enabled:
        raise HTTPException(status_code=403, detail="LDAP 登录已关闭")
    missing = cfg.missing_required()
    if missing:
        raise HTTPException(status_code=503, detail=f"LDAP 连接配置未填完整：{', '.join(missing)}")

    try:
        data = await LdapService.attribute_values(cfg, request.attr, limit=request.limit)
    except LdapError as exc:
        raise HTTPException(status_code=503, detail=f"{exc.reason}: {exc.detail or exc}") from exc
    return {"status": "success", "data": data}


@router.get("/ldap/scope-count", summary="按当前配置的过滤器数可登录人数（管理员）")
async def ldap_scope_count(
    admin: dict = Depends(
        require_any_permission(
            ("element", "element:system:config_save"),
            ("element", "element:user:edit"),
        )
    ),
):
    """参数页过滤器行的「当前范围 N 人可登录」。

    用的是库里**已保存**的过滤器（剥掉 {login} 的范围部分），
    所以改完过滤器要先保存再看这个数。
    """
    from app.services.ldap_config import load_ldap_config
    from app.services.ldap_service import LdapError, LdapService

    cfg = await load_ldap_config()
    if not cfg.enabled:
        raise HTTPException(status_code=403, detail="LDAP 登录已关闭")
    missing = cfg.missing_required()
    if missing:
        raise HTTPException(status_code=503, detail=f"LDAP 连接配置未填完整：{', '.join(missing)}")

    try:
        data = await LdapService.count_scope(cfg)
    except LdapError as exc:
        raise HTTPException(status_code=503, detail=f"{exc.reason}: {exc.detail or exc}") from exc
    return {"status": "success", "data": data}


@router.post("/ldap/count-users", summary="按过滤器试算可登录人数（管理员）")
async def ldap_count_users(
    request: LdapCountUsersRequest,
    admin: dict = Depends(
        require_any_permission(
            ("element", "element:system:config_save"),
            ("element", "element:user:edit"),
        )
    ),
):
    """向导里「试算可登录人数」：配置还没保存也能立刻看到影响范围。"""
    from app.services.ldap_config import load_ldap_config
    from app.services.ldap_service import LdapError, LdapService

    cfg = await load_ldap_config()
    if not cfg.enabled:
        raise HTTPException(status_code=403, detail="LDAP 登录已关闭")
    missing = cfg.missing_required()
    if missing:
        raise HTTPException(status_code=503, detail=f"LDAP 连接配置未填完整：{', '.join(missing)}")

    try:
        data = await LdapService.count_by_filter(cfg, request.filter)
    except LdapError as exc:
        # 目录不可达 → 503（与其它 LDAP 接口同口径）；filter 语法问题 → 400（让人改）
        # 目录服务端截断同属服务不可用，不能归成「filter 写错」
        code = 503 if exc.reason in ("dir_unreachable", "dir_truncated") else 400
        raise HTTPException(status_code=code, detail=f"{exc.reason}: {exc.detail or exc}") from exc
    return {"status": "success", "data": data}


@router.post("/ldap/probe-attributes", summary="读取目录属性样例（管理员）")
async def ldap_probe_attributes(
    # 两个入口都要能调：参数页（config_save）与同步抽屉的字段映射（user:edit）。
    # 只挂 config_save 的话，有用户管理权限的人在抽屉里点「读取目录属性」会 403，
    # 而那正是他配字段映射最需要的按钮。
    admin: dict = Depends(
        require_any_permission(
            ("element", "element:system:config_save"),
            ("element", "element:user:edit"),
        )
    ),
):
    """读一条样例用户，列出该目录真实存在的属性与值。

    前端据此生成「平台字段 → 目录属性」下拉选项；
    手填属性名拼错不会报错，只会一直取到空值，是最难查的一类问题。
    """
    from app.services.ldap_config import load_ldap_config
    from app.services.ldap_service import LdapError, LdapService

    cfg = await load_ldap_config()
    try:
        data = await LdapService.probe_attributes(cfg)
    except LdapError as exc:
        raise HTTPException(
            status_code=400, detail=f"{exc.reason}: {exc.detail or exc}"
        )
    return {"status": "success", "data": data}


class LdapLoginRequest(BaseModel):
    # 加长度上限：域名不可能长到几百字符，超长的直接 422，
    # 不必进到检索阶段才发现（也顺手挡住超长字符串打爆 filter 的情况）。
    username: str = Field(..., max_length=128, description="企业账号（登录名）")
    password: str = Field(..., max_length=256, description="域密码")


@router.post("/ldap/login", summary="LDAP / AD 目录登录")
async def ldap_login(
    http_request: Request,
    request: LdapLoginRequest,
    response: Response,
    db: AsyncSession = Depends(get_db_session),
):
    """目录直连登录。

    「口令错」与「账号不存在」对外使用同一文案，避免账号枚举。
    目录不可达等基础设施问题单独给 503 —— 这两类问题在排障时完全不同。
    """
    from app.services.ldap_config import load_ldap_config

    cfg = await load_ldap_config()
    if not cfg.enabled:
        raise HTTPException(status_code=403, detail="LDAP 登录已关闭，请联系管理员")

    login = (request.username or "").strip().lower()
    # 保护账号不参与失败计数：否则任何人拿 admin + 错密码连打就能把超管锁死
    protected = cfg.is_protected(login)

    if not protected and await AuthService.is_login_locked(login):
        await LoginLogService.record(
            user_name=login,
            auth_method="ldap",
            success=False,
            reason="too_many_requests",
            client_ip=_client_ip(http_request),
            user_agent=_user_agent(http_request),
        )
        raise HTTPException(
            status_code=429, detail="登录失败次数过多，请稍后重试"
        )

    result = await AuthService.authenticate_ldap_user(login, request.password, db=db)
    ok = result["status"] == "success"

    await LoginLogService.record(
        user_name=login,
        user_id=int(result["user"]["user_id"]) if result.get("user") else None,
        auth_method="ldap",
        login_type="ldap",
        success=ok,
        reason=None if ok else (result.get("reason") or result["status"]),
        client_ip=_client_ip(http_request),
        user_agent=_user_agent(http_request),
    )

    if not ok:
        if result["status"] == "fail" and not protected:
            await AuthService.record_login_failure(login)
        status_map = {
            "fail": status.HTTP_401_UNAUTHORIZED,
            "pending_review": status.HTTP_403_FORBIDDEN,
            "error_not_found": status.HTTP_401_UNAUTHORIZED,
            "error_disabled": status.HTTP_403_FORBIDDEN,
            "error_disabled_in_dir": status.HTTP_401_UNAUTHORIZED,
            "protected_account": status.HTTP_403_FORBIDDEN,
            "service_unavailable": status.HTTP_503_SERVICE_UNAVAILABLE,
            "login_disabled": status.HTTP_403_FORBIDDEN,
        }
        raise HTTPException(
            status_code=status_map.get(result["status"], status.HTTP_401_UNAUTHORIZED),
            detail=result["message"],
        )

    if not protected:
        await AuthService.clear_login_failures(login)

    user = result["user"]
    user_id = int(user["user_id"])

    # 与本地/SSO 登录一致：开了 2FA 就走临时票据，不在这一步下发会话
    if user.get("two_factor_enabled"):
        token = await AuthService.create_2fa_pending_token(user_id)
        return {
            "status": "two_factor_required",
            "data": {
                "two_factor_required": True,
                "two_factor_token": token,
                "user_name": user["user_name"],
                "real_name": user.get("real_name") or user["user_name"],
            },
        }

    api_key = await AuthService.get_decrypted_api_key(user_id, db=db)
    if not api_key:
        raise HTTPException(500, "User has no valid API Key for session")

    await _issue_portal_session_cookie(http_request, response, user_id, user, db, api_key)
    await AuthService.record_user_login(user_id, db=db)

    from app.services.permission_service import PermissionService

    perms_response = await PermissionService(db).get_user_permissions(user_id)
    return {
        "status": "success",
        "data": {
            **user,
            "roles": list(perms_response.roles or []),
            "permissions": perms_response.permissions.model_dump(),
            **await _ui_mode_payload(db, user_id),
        },
    }


class PasswordChangeRequest(BaseModel):
    password: str = Field(..., min_length=8, max_length=32, description="新密码（须符合等保复杂度要求）")

@router.put("/password", summary="修改密码")
async def change_password(
    request: PasswordChangeRequest,
    user: dict = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session)
):
    """
    修改当前用户密码
    """
    user_id = int(user["user_id"])
    username = user.get("user_name")


    # 本地密码与目录密码是两条独立通道：这里只改平台的 password_hash，
    # 不影响 LDAP 登录（那条路走域控校验）。
    # 校验密码复杂度（等保要求）
    valid, msg = AuthService.validate_password_complexity(request.password, username=username)
    if not valid:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=msg)
    
    # 检查密码长度，bcrypt 限制密码长度为 72 字节
    password_bytes = request.password.encode('utf-8')
    if len(password_bytes) > 72:
        password = password_bytes[:72].decode('utf-8', errors='ignore')
    else:
        password = request.password
    
    success = await AuthService.set_user_password(user_id, password, db=db)
    
    if success:
        # 改密后吊销该用户全部会话：否则「旧密码已泄露 → 改密」之后，对方手里的
        # 会话依然有效，改密等于没改。当前设备同样会被登出，这是预期行为，前端在
        # 成功提示后清本地凭据并跳登录页。长时效 API Key 不在会话索引里，不受影响。
        try:
            await AuthService.revoke_sessions_for_user(user_id)
        except Exception as exc:  # noqa: BLE001
            # 吊销失败不能让「密码已经改成功了」变成 500 —— 密码确实改了
            logger.warning("改密后吊销会话失败 user_id=%s: %s", user_id, exc)
        return {"status": "success", "message": "密码修改成功"}
    else:
         raise HTTPException(500, "密码修改失败")


class PasswordResetRequest(BaseModel):
    email: str = Field(..., description="注册时使用的邮箱")


class PasswordResetConfirmRequest(BaseModel):
    token: str = Field(..., description="重置邮件链接里的 token")
    password: str = Field(..., min_length=8, max_length=32, description="新密码（须符合等保复杂度要求）")


@router.post("/password-reset/request", summary="发起密码找回（发送重置邮件）")
async def request_password_reset(
    payload: PasswordResetRequest,
    background_tasks: BackgroundTasks,
    http_request: Request,
    db: AsyncSession = Depends(get_db_session),
):
    """未登录可用的密码找回入口。

    顺序即错误优先级：可用性（邮件服务 / 对外地址）→ Redis → 限流 → 格式 → 查库 → 发信。
    除「与提交的邮箱无关」的平台级错误外，**一律返回同一句文案**（防枚举）：
    邮箱不存在、待审核、已禁用、成功命中、被限流，响应必须逐字节相同。
    """
    from app.services.password_reset_service import UNIFIED_MESSAGE, PasswordResetService

    # 1-2. 功能可用性（邮件服务 + 对外地址）。该判定与提交的邮箱无关，
    #      因此可以明确报错，不构成枚举泄露；两种原因分开是为了让管理员知道该配什么。
    unavailable = await PasswordResetService.availability()
    if unavailable:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=unavailable)

    # 3. Redis 必须可用：发信要 fail-closed —— 不能发一封之后根本无法核销的链接
    redis = await get_redis()
    if not redis:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="密码重置服务暂时不可用，请稍后重试",
        )

    # 4. 限流（排在格式校验之前，与注册端点「限流先于格式校验」的不变式一致）
    source = AuthService.resolve_rate_limit_source(http_request)
    target = await PasswordResetService.request_reset(db, payload.email, source, redis)

    # 5. 格式校验：只取决于输入本身，因此可以明确报错而不泄露任何注册信息
    if target is None and AuthService.normalize_email(payload.email) is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="邮箱格式不正确"
        )

    # 6. token 同步签发（保证链接一定可核销），SMTP 放到响应之后：
    #    SMTP 是同步阻塞且耗时可观的，若放在响应前，「响应快慢」就成了邮箱是否存在的
    #    观测点。
    if target is not None:
        user_id, email = target
        link = await PasswordResetService.build_link(user_id, redis)
        if link:
            subject, body = PasswordResetService.build_mail(link)
            background_tasks.add_task(PasswordResetService.deliver, email, subject, body)

    return {"status": "success", "message": UNIFIED_MESSAGE}


@router.post("/password-reset/confirm", summary="用邮件链接重置密码")
async def confirm_password_reset(
    payload: PasswordResetConfirmRequest,
    db: AsyncSession = Depends(get_db_session),
):
    """核销链接并设置新密码。

    刻意**不做限流**：token 是 32 字节随机 nonce，不可枚举；限流只会给真实用户添堵。

    所有「链接不可用」的原因共用同一句 400 文案（过期 / 已用 / 被新申请覆盖 /
    账号不可用 / token 被篡改），避免把失败原因变成探测面。密码复杂度错误是个例外：
    它只取决于用户刚输入的内容，报清楚更有用，且此时链接尚未被核销。
    """
    from app.services.password_reset_service import PasswordResetService

    redis = await get_redis()
    if not redis:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="密码重置服务暂时不可用，请稍后重试",
        )

    ok, message = await PasswordResetService.reset_password(
        payload.token, payload.password, db, redis
    )
    if not ok:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=message)
    return {"status": "success", "message": message}


@router.get("/password-reset/verify", summary="校验重置链接是否仍可用（只读）")
async def verify_password_reset_token(
    token: str,
    db: AsyncSession = Depends(get_db_session),
):
    """重置页进入时的**只读预校验**：不核销，链接校验完照常能用。

    前端要能把三种情况分开：链接有效、链接失效、服务不可用。后两者绝不能用同一
    文案——把 503 或网络错误渲染成「链接已失效」，用户会白重新申请一封邮件，而问题
    其实在服务端；反过来把失效说成「稍后重试」，则让用户对着一条死链反复重试。

    安全口径与 confirm 完全一致：
    - token 是 32 字节随机 nonce，不可枚举，因此**不做限流**（限流只会给真实用户添堵）；
    - 返回体只有 `valid` 一个布尔，不区分「过期 / 已用 / 被新申请覆盖 / 账号不可用 /
      token 被篡改」，避免把失败原因变成探测面。
    """
    from app.services.password_reset_service import PasswordResetService

    redis = await get_redis()
    if not redis:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="密码重置服务暂时不可用，请稍后重试",
        )

    valid = await PasswordResetService.check_token_usable(token, db, redis)
    return {"valid": valid}


@router.post("/logout", summary="退出登录")
async def logout(
    http_request: Request,
    response: Response,
    api_key: Optional[str] = Header(None, alias="X-API-Key")
):
    """
    退出登录并清除 Cookie 和 Redis 缓存
    """
    # 凭据优先取请求头，其次取 Cookie：否则浏览器仅凭 cookie 认证时服务端会话不会
    # 被吊销，登出就只是本地删了个 cookie。两个 Cookie 都要看——嵌入页刷新后只带
    # embed_session，此前会被漏掉，导致「登出后会话仍在」。
    credential = (
        api_key
        or http_request.cookies.get(PORTAL_SESSION_COOKIE_NAME)
        or http_request.cookies.get(EMBED_SESSION_COOKIE_NAME)
    )

    if credential:
        if credential.startswith(
            (AuthService.PORTAL_SESSION_PREFIX, AuthService.EMBED_SESSION_PREFIX)
        ):
            # sess_ 门户会话 / emb_ses_ 嵌入会话：按令牌吊销
            await AuthService.revoke_portal_session(credential)
        else:
            # 真实长期 Key（PORTAL_SESSION_TOKEN_ENABLED=false 的回退形态）
            await AuthService.expire_api_key(credential)

    # 两个会话 Cookie 都要清：只删 portal_session 会让 embed_session 残留，
    # 门户登出后请求会回落到嵌入身份，造成身份串号。
    response.delete_cookie(key=PORTAL_SESSION_COOKIE_NAME)
    response.delete_cookie(key=EMBED_SESSION_COOKIE_NAME)
    from app.services.oauth2_login import (
        OAUTH2_2FA_COOKIE_NAME,
        OAUTH2_2FA_COOKIE_PATH,
        OAUTH2_PENDING_CONTEXT_PREFIX,
    )

    pending_oauth2_token = http_request.cookies.get(OAUTH2_2FA_COOKIE_NAME) or ""
    if pending_oauth2_token:
        try:
            redis = await get_redis()
            if redis is not None:
                await redis.delete(
                    f"{OAUTH2_PENDING_CONTEXT_PREFIX}{pending_oauth2_token}",
                    f"auth:2fa_pending:{pending_oauth2_token}",
                )
        except Exception:  # noqa: BLE001 - 清理失败不能阻断本地 Cookie 删除
            logger.warning("登出时清理 OAuth2 2FA 临时状态失败", exc_info=True)
        response.delete_cookie(
            OAUTH2_2FA_COOKIE_NAME,
            path=OAUTH2_2FA_COOKIE_PATH,
            secure=_is_secure_request(http_request),
            httponly=True,
            samesite="lax",
        )
    return {"status": "success", "message": "Logged out successfully"}



@router.get("/me", summary="获取当前用户信息")
async def get_current_user_info(
    user: dict = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session)
):
    """
    获取当前认证用户的详细信息（包含权限集）
    """
    from app.services.permission_service import PermissionService
    user_id = int(user["user_id"])
    
    # 实时获取最新的权限聚合信息
    perm_service = PermissionService(db)
    perms_response = await perm_service.get_user_permissions(user_id)
    
    from app.services.config_service import ConfigService
    from app.services.branding_settings_service import BrandingSettingsService

    watermark_enabled = await ConfigService.get("embedchat_watermark_enabled") == "true"
    watermark_style = await ConfigService.get("embedchat_watermark_style") or "user_time"
    watermark_text = (
        await ConfigService.get("embedchat_watermark_text")
        or BrandingSettingsService.get_prompt_brand_name()
    )

    two_factor_enabled = await AuthService.get_user_2fa_status(user_id, db=db)

    from app.models.user import User
    from datetime import datetime
    user_obj = await db.get(User, user_id)
    
    # 获取密码修改间隔配置天数（默认 30 天）
    password_expire_days_val = await ConfigService.get("password_expire_days") or "30"
    try:
        password_expire_days = max(1, int(password_expire_days_val))
    except (ValueError, TypeError):
        password_expire_days = 30

    has_password = bool(user_obj and user_obj.password_hash)
    password_updated_at = None
    days_since_last_change = None
    days_until_next_change = None
    is_expired = False

    if has_password and user_obj:
        # 不能退到 updated_at：模型上它是 onupdate，登录（last_login_at）或改资料都会
        # 刷新它，拿它当「密码最后修改时间」会把天数重置成 0，快到期提醒永远弹不出来。
        # 老账号没有 password_updated_at 时按创建时间算——从未改过密码，本就该提醒。
        dt = user_obj.password_updated_at or user_obj.created_at
        if dt:
            password_updated_at = dt.strftime("%Y-%m-%d %H:%M:%S")
            now = datetime.now()
            delta = now - dt
            days_since_last_change = max(0, delta.days)
            days_until_next_change = password_expire_days - days_since_last_change
            is_expired = days_until_next_change <= 0

    # 邮箱必须优先取实时查库的 user_obj，而不是 require_api_key 注入的 user dict：
    # 后者缓存在 Redis（auth:api_key:*，TTL 3600s），刚上线时老会话命中缓存会拿到
    # 不含 email 的旧 dict，个人中心会误显示「未设置」。
    # 同理顶层与 data 内各放一份：本特性的验收用例断言顶层 key，而前端读 data.email。
    current_email = (user_obj.email if user_obj else None) or user.get("email", "") or ""

    # 头像与邮箱同因：require_api_key 的 user dict 缓存 3600s，刚换/删过头像的老会话
    # 会拿到旧 URL（甚至会继续显示一张已经删掉的文件）。因此以实时查库结果为唯一真源；
    # None = 未设置自定义头像，由前端用姓名首字兜底，后端不生成任何默认图 URL。
    current_avatar_url = (user_obj.avatar_url if user_obj else None) or None

    # 个人中心「测试发信」按钮的显示条件之一。放在这个需登录的接口里而不是
    # /config/public：平台邮件是否配置属于内部状态，不该暴露给未登录访问者。
    from app.services.email_delivery_service import EmailDeliveryService

    mail_service_available = (await EmailDeliveryService.load_global_smtp_settings()) is not None

    # 个人中心要能自助看到「我属于哪些部门」：此前只返回 dept_code / org_path
    # （机器格式），前端一处都没用上，普通用户进不了用户管理就查不到自己的部门。
    # 部门表未迁移时降级为空，不能因为展示字段把整个 /me 打成 500。
    dept_names: list[str] = []
    try:
        from app.services.department_service import DepartmentService

        dept_names = await DepartmentService.department_names_for_user(db, user_id)
    except Exception:
        logger.debug("读取用户部门名称失败，降级为空", exc_info=True)

    return {
        "status": "success",
        "email": current_email,
        "data": {
            "id": user.get("user_id"),
            "user_id": user.get("user_id"),
            "user_name": user.get("user_name"),
            "real_name": user.get("real_name") or user.get("user_name"),
            "email": current_email,
            "avatar_url": current_avatar_url,
            "mail_service_available": mail_service_available,
            "role": user.get("role"),
            "roles": list(perms_response.roles or []),
            # 账号来源：个人中心据此判断「密码由企业目录管理」，隐藏改密入口。
            # 必须取实时查库值（require_api_key 的 user dict 有 1h Redis 缓存，
            # 刚被归位成 ldap 的老会话拿不到新值）。
            "auth_source": (getattr(user_obj, "auth_source", None) or user.get("auth_source") or "local"),
            "dept_code": user.get("dept_code"),
            "org_path": user.get("org_path"),
            # 展示用：主部门名 + 全部部门名（主部门排第一）；org_path 是机器路径，不展示
            "dept_name": dept_names[0] if dept_names else "",
            "dept_names": dept_names,
            "extra_data": user.get("extra_data"),
            "created_at": user.get("created_at"),
            "last_login_at": user_obj.last_login_at.strftime("%Y-%m-%d %H:%M:%S") if (user_obj and user_obj.last_login_at) else None,
            "remark": user.get("remark"),
            "status": "active",
            "two_factor_enabled": two_factor_enabled,
            "password_info": {
                "has_password": has_password,
                "password_updated_at": password_updated_at,
                "password_expire_days": password_expire_days,
                "days_since_last_change": days_since_last_change,
                "days_until_next_change": days_until_next_change,
                "is_expired": is_expired,
            },
            "permissions": perms_response.permissions.model_dump(),
            **await _ui_mode_payload(db, user_id),
            "watermark": {
                "enabled": watermark_enabled,
                "style": watermark_style,
                "text": watermark_text
            }
        }
    }


class ProfileUpdateRequest(BaseModel):
    """个人中心自助资料更新。刻意只有一个字段——最小权限。

    设计上不允许用户自助修改 real_name / role / status / remark：
    前三个是管理属性，改 remark 没有提出需求。用独立模型而不是复用管理员那套，
    是为了让「哪些字段能自助改」这件事在类型层面就是显式的。
    """
    email: Optional[str] = None


@router.post("/me/email-test", summary="给自己发一封测试邮件")
async def send_self_test_email(
    user: dict = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """用**全局**邮件服务给当前用户自己的邮箱发一封测试邮件。

    收件人固定为本人实时查库的邮箱，请求体不接受任何收件人 —— 一旦允许指定收件人，
    任何登录用户都能借这个按钮给任意地址发信，平台等于垃圾邮件中继。（管理端的
    POST /configs/email/test 允许任意收件人，是因为它要求系统配置权限。）

    检查顺序：未设邮箱 → 服务未启用 → 冷却。前置检查在前，冷却只在确实要发送时才
    消耗；但**发送失败也占用冷却**，否则 SMTP 配错时可以被无限猛刷，把一次配置故障
    放大成持续负载。
    """
    from starlette.concurrency import run_in_threadpool

    from app.models.user import User
    from app.services.email_delivery_service import (
        EmailDeliveryService,
        build_self_test_mail,
    )

    user_id = int(user["user_id"])

    # 实时查库，不能用 require_api_key 注入的 user dict：它缓存在 Redis（TTL 1 小时），
    # 用户改了邮箱之后它仍是旧值，测试信会一直发往旧地址。
    # （与 /me 里 current_email 的处理同因。）
    user_obj = await db.get(User, user_id)
    email = ((user_obj.email if user_obj else None) or "").strip()
    if not email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="请先在个人中心设置邮箱"
        )

    settings = await EmailDeliveryService.load_global_smtp_settings()
    if settings is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="平台邮件服务未启用或配置不完整",
        )

    redis_client = await get_redis()
    if redis_client is not None:
        key = AuthService.mail_test_cooldown_key(user_id)
        try:
            acquired = await redis_client.set(
                key, "1", ex=AuthService.MAIL_TEST_COOLDOWN_SECONDS, nx=True
            )
            if not acquired:
                ttl = await redis_client.ttl(key)
                wait = ttl if isinstance(ttl, int) and ttl > 0 else AuthService.MAIL_TEST_COOLDOWN_SECONDS
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"操作过于频繁，请 {wait} 秒后再试",
                )
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            # Redis 故障不阻断自测：本功能没有防枚举诉求，失败开放最多多花一次 SMTP
            # 配额，而失败关闭会让「Redis 抖动」表现为按钮点了没反应。
            logger.warning("自测发信冷却检查失败，已放行: user_id=%s err=%s", user_id, exc)

    subject, body = build_self_test_mail(
        user_name=user.get("user_name") or "", sender_name=settings.sender_name
    )
    try:
        # send_mail 是同步阻塞的（smtplib），必须丢线程池，否则卡住事件循环
        ok, message = await run_in_threadpool(
            EmailDeliveryService.send_mail, settings, [email], subject, body
        )
    except Exception as exc:  # noqa: BLE001
        # 让「点一下按钮」看到可读原因，而不是 500
        logger.warning("自测发信异常: user_id=%s err=%s", user_id, exc)
        return {"ok": False, "message": f"发送失败：{exc}"}

    if not ok:
        logger.warning("自测发信失败: user_id=%s reason=%s", user_id, message)
        return {"ok": False, "message": message}
    return {"ok": True, "message": f"测试邮件已发送至 {email}，请查收"}


@router.get("/me/email-available", summary="预检本人待改邮箱是否可用")
async def check_my_email_available(
    email: str = "",
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """个人中心「修改邮箱」的实时预检，供输入框边输边查。

    **与注册预检的关键差别**：排除当前用户自己。不改邮箱时提交的正是自己的地址，
    不排除就会把「没改」误报成「已被占用」。

    **安全取舍**：本接口是「邮箱是否已注册」的判定器，可被用于枚举。三重对冲：
    ① 必须登录（匿名用户无法探测）；② 按用户限流 60 次/小时，靠它批量枚举在时间上
    不可行；③ 不回显占用者的任何信息（姓名、账号、状态一概不提）。
    前端命中 429 时静默降级为「保存时校验」，不因体验优化挡住用户。
    """
    user_id = int(user_info["user_id"])
    if await AuthService.is_email_check_rate_limited(user_id):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="邮箱校验过于频繁，请稍后再试",
        )

    raw = (email or "").strip()
    # 留空 = 清除邮箱，是个人中心支持的合法操作，不能判成不可用
    if not raw:
        return {
            "status": "success",
            "data": {"available": True, "reason": "empty", "message": ""},
        }

    # normalize_email 对「非空但格式非法」返回 None，正好用来区分「留空」与「写错」
    normalized = AuthService.normalize_email(raw)
    if normalized is None:
        return {
            "status": "success",
            "data": {"available": False, "reason": "invalid", "message": EMAIL_FORMAT_MESSAGE},
        }

    if normalized == (AuthService.normalize_email(user_info.get("email") or "") or ""):
        return {
            "status": "success",
            "data": {"available": True, "reason": "unchanged", "message": EMAIL_UNCHANGED_MESSAGE},
        }

    if await AuthService.is_user_email_taken(normalized, exclude_user_id=user_id, db=db):
        return {
            "status": "success",
            "data": {
                "available": False,
                "reason": "taken",
                "message": DUPLICATE_USER_EMAIL_MESSAGE,
            },
        }

    return {
        "status": "success",
        "data": {"available": True, "reason": "ok", "message": EMAIL_AVAILABLE_MESSAGE},
    }


@router.patch("/me/profile", summary="更新我的资料")
async def update_my_profile(
    request: ProfileUpdateRequest,
    user: Dict = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """只允许改邮箱。

    不要求输入当前密码（已决策）：邮箱不是登录因子，改了也能再改；
    而要求密码确认会让纯 API Key 登录的账号无法自助修改。
    变更只打结构化日志——平台没有通用的用户变更审计表，合规审计需另立设计。

    注意：`auth.router` 是唯一没有整组挂 `require_api_key` 的 router，
    所以这里的 `Depends(require_api_key)` 是**显式且必需**的，漏掉就是公开接口。
    """
    from sqlalchemy.exc import IntegrityError

    from app.models.user import User

    raw_email = (request.email or "").strip()
    try:
        email = AuthService.normalize_email(raw_email, strict=True) if raw_email else None
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    user_id = int(user.get("id") or user.get("user_id"))
    if email and await AuthService.is_user_email_taken(email, exclude_user_id=user_id, db=db):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=DUPLICATE_USER_EMAIL_MESSAGE
        )

    target = await db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")

    old_email = target.email
    target.email = email
    try:
        await db.commit()
    except IntegrityError as exc:
        # 并发下两人同时抢同一邮箱：唯一索引兜底
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=DUPLICATE_USER_EMAIL_MESSAGE
        ) from exc

    logger.info(
        "用户自助修改邮箱: user_name=%s old=%s new=%s",
        user.get("user_name"), old_email, email,
    )
    return {"status": "success", "email": email or ""}


@router.post("/me/avatar", summary="上传我的自定义头像")
async def upload_my_avatar(
    file: UploadFile = File(...),
    user: Dict = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """上传当前登录用户的自定义头像：落盘 → 写库 → 返回 URL。

    与智能体头像刻意不同：个人中心没有「表单保存」这一步，用户点上传就是最终意图，
    所以这里上传成功即写 `ai_agent_users.avatar_url` 并 commit；智能体那边仍要求
    「上传只落盘、PUT 才写库」，是为了保住表单的撤销语义。两处不要互相统一。

    头像落在该用户自己的 `data/uploads/avatars/{user_id}/` 下（见 `avatar_assets`），
    清理范围仅限自己目录，绝不波及其它用户或 `data/branding` 的两处头像目录。

    显式 `Depends(require_api_key)`：`auth.router` 是唯一没有整组挂鉴权的 router，
    漏挂就是匿名可上传（还能覆盖任意用户的头像目录）。理由同 `PATCH /me/profile`。
    """
    from app.models.user import User

    user_id = int(user.get("id") or user.get("user_id"))

    # 类型先判（无需读文件），再判大小：与智能体头像上传同一顺序。
    raw_ext = avatar_assets.resolve_avatar_extension(file.content_type, file.filename)
    ext = avatar_assets.resolve_user_avatar_extension(file.content_type, file.filename)
    if not ext:
        # svg 在全局白名单里是合法类型，这里被拒是用户头像链路**刻意**的安全取舍
        # （会渲染在别人页面上，svg 可带脚本），文案必须说清原因，别让人以为格式写错。
        if raw_ext in avatar_assets.USER_AVATAR_FORBIDDEN_EXTENSIONS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=avatar_assets.USER_AVATAR_SVG_REJECTED_MESSAGE,
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=avatar_assets.USER_AVATAR_UNSUPPORTED_TYPE_MESSAGE,
        )

    content = await file.read()
    if len(content) > avatar_assets.MAX_AVATAR_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="头像不能超过 2MB",
        )

    target = await db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")

    avatar_url = avatar_assets.save_user_avatar(user_id, content, ext)
    target.avatar_url = avatar_url
    await db.commit()

    logger.info(
        "用户上传自定义头像: user_name=%s bytes=%s url=%s",
        user.get("user_name"), len(content), avatar_url,
    )
    return {"avatar_url": avatar_url}


@router.delete("/me/avatar", summary="删除我的自定义头像（回落姓名首字）")
async def delete_my_avatar(
    user: Dict = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """删除自定义头像：删文件 + `avatar_url = None`，并且**幂等**。

    重复删除必须是 200：按钮可能被连点、文件可能已被运维清理、库里可能本来就是 NULL，
    这些都不算错误。文件与库分别处理、互不依赖，任一侧为空都继续走完另一侧。

    只删自己 user_id 目录下的 `avatar_*`（`delete_user_avatar` 内部保证），
    这样即便 `avatar_url` 指向过别的用户目录（历史脏数据），也删不到别人的文件。
    """
    from app.models.user import User

    user_id = int(user.get("id") or user.get("user_id"))

    removed = avatar_assets.delete_user_avatar(user_id)

    target = await db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")
    target.avatar_url = None
    await db.commit()

    logger.info(
        "用户删除自定义头像: user_name=%s removed_files=%s", user.get("user_name"), removed
    )
    return {"avatar_url": None}


class EnableTwoFactorRequest(BaseModel):
    code: str = Field(..., min_length=6, max_length=6, description="Google 身份验证器 6 位动态验证码")

class DisableTwoFactorRequest(BaseModel):
    code: Optional[str] = Field(None, description="Google 身份验证器 6 位动态验证码")
    password: Optional[str] = Field(None, description="用户当前登录密码")

@router.get("/2fa/status", summary="获取两步验证状态")
async def get_two_factor_status(
    user: dict = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session)
):
    """
    获取当前登录用户的两步验证 (2FA) 状态
    """
    user_id = int(user["user_id"])
    enabled = await AuthService.get_user_2fa_status(user_id, db=db)
    return {
        "status": "success",
        "data": {
            "enabled": enabled
        }
    }

@router.post("/2fa/setup", summary="发起两步验证绑定")
async def setup_two_factor(
    user: dict = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session)
):
    """
    发起两步验证绑定，生成 Base32 临时 Secret 及 otpauth 链接
    """
    from app.services.totp_service import TotpService
    user_id = int(user["user_id"])
    secret = TotpService.generate_secret()
    await AuthService.create_2fa_setup_cache(user_id, secret, ttl=600)
    
    from app.services.branding_settings_service import BrandingSettingsService
    branding = await BrandingSettingsService.get_public_branding()
    issuer = (branding.get("product_name") or "NanZi Platform").strip()
    
    otpauth_url = TotpService.generate_otpauth_url(
        user_name=user.get("user_name", "user"),
        secret=secret,
        issuer=issuer
    )
    return {
        "status": "success",
        "data": {
            "secret": secret,
            "otpauth_url": otpauth_url
        }
    }

@router.post("/2fa/enable", summary="确认开启两步验证")
async def enable_two_factor(
    request: EnableTwoFactorRequest,
    user: dict = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session)
):
    """
    提交手机 Google 身份验证器生成的 6 位动态码，验证成功后正式启用 2FA
    """
    from app.services.totp_service import TotpService
    user_id = int(user["user_id"])
    secret = await AuthService.get_2fa_setup_cache(user_id)
    if not secret:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="两步验证设置会话已过期或未发起，请重新点击开启"
        )
    
    if not TotpService.verify_code(secret, request.code):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="动态验证码错误，请确保手机时间同步后重新输入"
        )
    
    await AuthService.enable_user_2fa(user_id, secret, db=db)
    await AuthService.clear_2fa_setup_cache(user_id)
    return {
        "status": "success",
        "message": "两步验证开启成功"
    }

@router.post("/2fa/disable", summary="关闭两步验证")
async def disable_two_factor(
    request: DisableTwoFactorRequest,
    user: dict = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session)
):
    """
    关闭两步验证 (需校验动态码或当前登录密码)
    """
    from app.services.totp_service import TotpService
    from app.models.user import User
    user_id = int(user["user_id"])
    
    user_obj = await db.get(User, user_id)
    if not user_obj:
        raise HTTPException(status_code=404, detail="用户不存在")
    
    if not user_obj.two_factor_enabled:
        return {"status": "success", "message": "两步验证尚未开启"}

    verified = False
    if request.code:
        secret = await AuthService.get_user_2fa_secret(user_id, db=db)
        if secret and TotpService.verify_code(secret, request.code):
            verified = True
            
    if not verified and request.password and user_obj.password_hash:
        if AuthService.verify_password_hash(request.password, user_obj.password_hash):
            verified = True
            
    if not verified:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="验证失败，请输入正确的 6 位 Google 动态验证码或当前登录密码"
        )

    await AuthService.disable_user_2fa(user_id, db=db)
    return {
        "status": "success",
        "message": "两步验证已关闭"
    }

@router.get("/permissions", summary="获取当前用户权限列表")
async def get_my_permissions(
    user: dict = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session)
):
    """
    获取当前用户的资源权限列表
    """
    from app.services.permission_service import PermissionService
    user_id = int(user["user_id"])
    service = PermissionService(db)
    return await service.get_user_permissions(user_id)

@router.get("/user_apikey", summary="验证 API Key 有效性")
async def validate_user_apikey(
    http_request: Request,
    response: Response,
    user: dict = Depends(require_api_key)
):
    """
    内部接口：
    用于 EmbedChat 或其他组件验证传入的 API Key 是否有效。
    通过 Authorization 头传递 Key。
    如果有效，返回 200 和基础用户信息。

    若传入的是**长期 API Key**，响应会额外带上一次 embed 会话令牌（session_token）与
    有效期；调用方应改用该令牌进行后续请求，让真实 Key 用后即弃。传入的已经是会话令牌时
    不重复签发。Redis 不可用时该字段省略（Fail-Open），鉴权结果不受影响。
    """
    from app.services.config_service import ConfigService
    from app.services.embed_service import EmbedService
    from app.services.branding_settings_service import BrandingSettingsService

    watermark_enabled = await ConfigService.get("embedchat_watermark_enabled") == "true"
    watermark_style = await ConfigService.get("embedchat_watermark_style") or "user_time"
    watermark_text = (
        await ConfigService.get("embedchat_watermark_text")
        or BrandingSettingsService.get_prompt_brand_name()
    )

    data = {
        "valid": True,
        "user_id": user.get("user_id"),
        "user_name": user.get("user_name"),
        "real_name": user.get("real_name") or user.get("user_name"),
        "role": user.get("role"),
        "watermark": {
            "enabled": watermark_enabled,
            "style": watermark_style,
            "text": watermark_text
        }
    }

    # 已是会话令牌则无需再换发，避免每次校验都新写入一条 Redis 会话
    credential = str(user.get("api_key") or "")
    if not credential.startswith(("sess_", "emb_ses_")):
        issued = await EmbedService.issue_session_from_user(user)
        if issued:
            data["session_token"] = issued["session_token"]
            data["expires_in"] = issued["expires_in"]

            # 仅当凭据经 header 显式传入时才下发 embed_session：凭据若来自 Cookie，
            # 说明浏览器已有会话（门户或既有嵌入会话），再下发会在门户登录态之外
            # 凭空多挂一个身份，共享设备上还可能造成身份串号。
            #
            # 这里按**来源**判断而非比较凭据值：值比较在「门户 Cookie 里恰好就是同一个
            # 真实 Key」时会误判为同一来源（相等 → 不下发），使该路径静默失去会话。
            credential_source = getattr(
                http_request.state, "credential_source", "header"
            )
            if credential_source == "header":
                _set_embed_session_cookie(
                    http_request, response, issued["session_token"]
                )
                # 供前端确认「会话已建立」，据此才可安全清除 URL 里的长期 Key
                data["session_cookie_issued"] = True

    return {
        "status": "success",
        "data": data
    }


class ResetMyApiKeyRequest(BaseModel):
    password: Optional[str] = Field(None, description="登录密码")
    code: Optional[str] = Field(None, description="Google 身份验证器 6 位动态验证码")

@router.post("/api-key/reset", summary="重置当前用户 API Key")
async def reset_my_api_key(
    http_request: Request,
    request: ResetMyApiKeyRequest,
    response: Response,
    user: dict = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session)
):
    """
    当前用户重置个人 API Key：
    - 若未开启两步验证，必须校验当前登录密码；
    - 若已开启两步验证，可通过当前登录密码或 Google 动态验证码（二选一）校验。
    """
    from app.services.totp_service import TotpService
    from app.models.user import User

    user_id = int(user["user_id"])
    user_obj = await db.get(User, user_id)
    if not user_obj:
        raise HTTPException(status_code=404, detail="用户不存在")

    is_2fa = bool(user_obj.two_factor_enabled)
    verified = False

    # 1. 动态码验证（仅当开启 2FA 且提供了验证码时有效）
    if is_2fa and request.code and request.code.strip():
        secret = await AuthService.get_user_2fa_secret(user_id, db=db)
        if secret and TotpService.verify_code(secret, request.code.strip()):
            verified = True
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="动态验证码错误或已失效"
            )

    # 2. 密码验证
    if not verified and request.password:
        if not user_obj.password_hash:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="当前账户尚未设置登录密码，请先设置密码或使用动态验证码"
            )
        if AuthService.verify_password_hash(request.password, user_obj.password_hash):
            verified = True
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="登录密码错误"
            )

    if not verified:
        if is_2fa:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="请提供当前登录密码或 6 位 Google 动态验证码进行身份验证"
            )
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="请提供当前登录密码进行身份验证"
            )

    new_api_key = await AuthService.reset_api_key(user_id, db=db)
    if not new_api_key:
        raise HTTPException(status_code=500, detail="重置 API Key 失败")

    # 同步更新当前会话 Cookie（开关开启时为不透明会话令牌）。
    # 响应体仍返回真实新 Key：重置是显式的低频操作，用户需要它去配置外部集成；
    # 重置 API Key 不等同于登出，因此不退出现有会话。
    await _issue_portal_session_cookie(
        http_request, response, user_id, user, db, new_api_key
    )

    return {
        "status": "success",
        "message": "API Key 重置成功",
        "api_key": new_api_key
    }


@router.get("/config/public", summary="获取公开配置")
async def get_public_config(
    db: AsyncSession = Depends(get_db_session)
):
    """
    获取不需要登录即可访问的系统配置（如是否启用 SSO）
    """
    from app.services.config_service import ConfigService, USER_REGISTRATION_ENABLED_KEY
    from app.services.platform_timezone import (
        DEFAULT_PLATFORM_TIMEZONE,
        PLATFORM_TIMEZONE_CONFIG_KEY,
        get_platform_timezone,
    )

    sso_enabled = await ConfigService.get("yovole_sso_enabled") == "true"
    hide_login_apikey = await ConfigService.get("hide_login_apikey") == "true"
    user_registration_enabled = (
        await ConfigService.get(USER_REGISTRATION_ENABLED_KEY) == "true"
    )
    platform_timezone = await get_platform_timezone()

    # 密码找回入口是否可见：与 request 端点用**同一个** availability() 判定，
    # 避免出现「入口显示了但接口 503」这种自相矛盾的状态。
    password_reset_available = False
    try:
        from app.services.password_reset_service import PasswordResetService

        password_reset_available = (await PasswordResetService.availability()) is None
    except Exception as exc:  # noqa: BLE001
        logger.warning("计算 password_reset_available 失败：%s", exc)

    # 登录页据此渲染「登录方式」选择器：enabled_types 决定哪一项可选，
    # sso_login_type 是默认选中项（一定落在 enabled_types 里；全关时为 null）。
    sso_capabilities = sso_login_capabilities()

    # LDAP 登录入口是否可用：开关打开 **且** 四项必填已配齐。
    # 只判断 enabled 会在「开着但没配地址」时渲染出一个必然失败的 Tab。
    #
    # 整个读取包 try：这是**未认证**的公开接口，登录页每次加载都会调。
    # 配置读取偶发失败（Redis 抖动 / DB 超时）不该让登录页白屏 ——
    # 降级成「LDAP 不可用」，其余登录方式照常展示。
    try:
        from app.services.ldap_config import load_ldap_config

        ldap_cfg = await load_ldap_config()
        ldap_login_available = bool(ldap_cfg.enabled) and not ldap_cfg.missing_required()
        ldap_enabled_flag = bool(ldap_cfg.enabled)
    except Exception:  # noqa: BLE001
        logger.warning("读取 LDAP 配置失败，公开配置降级为「LDAP 不可用」", exc_info=True)
        ldap_login_available = False
        ldap_enabled_flag = False

    # OAuth2 登录入口是否可用：开关打开 + 必填配置齐全 + 平台有对外地址
    # （回调地址由对外地址生成）。读取失败同样降级为不可用，不能让公开接口 500。
    oauth2_enabled_flag = False
    oauth2_available = False
    try:
        from app.services.app_public_url_service import get_app_public_url
        from app.services.oauth2_config import (
            load_oauth2_config,
            oauth2_login_available as is_oauth2_login_available,
        )

        oauth2_cfg = await load_oauth2_config()
        oauth2_enabled_flag = bool(oauth2_cfg.enabled)
        oauth2_available = is_oauth2_login_available(
            oauth2_cfg, await get_app_public_url()
        )
    except Exception:  # noqa: BLE001
        logger.warning(
            "读取 OAuth2 配置失败，公开配置降级为「OAuth2 不可用」", exc_info=True
        )

    return {
        "status": "success",
        "data": {
            "yovole_sso_enabled": sso_enabled,
            "ldap_enabled": ldap_enabled_flag,
            "ldap_login_available": ldap_login_available,
            "oauth2_enabled": oauth2_enabled_flag,
            "oauth2_login_available": oauth2_available,
            "sso_login_type": sso_capabilities["default_type"],
            "sso_login_enabled_types": sso_capabilities["enabled_types"],
            "hide_login_apikey": hide_login_apikey,
            "user_registration_enabled": user_registration_enabled,
            "password_reset_available": password_reset_available,
            "platform_timezone": platform_timezone or DEFAULT_PLATFORM_TIMEZONE,
            PLATFORM_TIMEZONE_CONFIG_KEY: platform_timezone or DEFAULT_PLATFORM_TIMEZONE,
        }
    }


@router.get("/branding", summary="获取公开品牌配置")
async def get_public_branding():
    """登录页与前端展示用，无需鉴权。"""
    from app.services.branding_settings_service import BrandingSettingsService

    return {
        "status": "success",
        "data": await BrandingSettingsService.get_public_branding(),
    }
