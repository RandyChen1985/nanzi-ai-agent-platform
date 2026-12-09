import asyncio
import hashlib
import ipaddress
import logging
import re
import secrets
import time
import httpx
from datetime import datetime
from typing import Optional, Dict, List
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, delete, func
from sqlalchemy.exc import IntegrityError
from app.core.redis import get_redis
from app.core.orm import AsyncSessionLocal
from app.core.config import get_settings
from app.models.user import (
    User,
    USER_STATUS_ENABLED,
    USER_STATUS_PENDING_REVIEW,
    AUTH_SOURCE_LDAP,
    AUTH_SOURCE_LOCAL,
)
from app.utils.encryption import get_api_key_manager
from passlib.context import CryptContext

logger = logging.getLogger(__name__)
settings = get_settings()
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

#: SSO 支持的登录方式，顺序即登录页展示顺序
SSO_LOGIN_TYPES = ("ad", "local")


def _switch_on(raw: str | None) -> bool:
    """解析 on/off 开关。除 on 之外也认 1/true/yes —— env 里手写这几种很常见。"""
    return (raw or "").strip().lower() in ("on", "1", "true", "yes")


def sso_login_capabilities() -> dict:
    """当前部署允许的 SSO 登录方式，以及默认选中哪一个。

    「默认」必须落在可用集合里：把 SSO_LOGIN_DEFAULT_TYPE 配成 ad、同时把
    SSO_LOGIN_AD 关掉时，不能让登录页默认选中一个已经被禁用的方式。
    两种都关时 ``default_type`` 为 None、``enabled_types`` 为空，前端据此整体禁用。
    """
    enabled = [
        t for t in SSO_LOGIN_TYPES
        if _switch_on(getattr(settings, f"SSO_LOGIN_{t.upper()}", "on"))
    ]
    configured = (settings.SSO_LOGIN_DEFAULT_TYPE or "").strip().lower()
    if configured and configured not in SSO_LOGIN_TYPES:
        # 写错不能把登录整条堵死，但要留下痕迹——否则「配了 ldap 却没生效」只能靠猜。
        logger.warning(
            "SSO_LOGIN_DEFAULT_TYPE 配置非法（%r），仅支持 %s，已回退到可用方式",
            configured, " / ".join(SSO_LOGIN_TYPES),
        )
    default = configured if configured in enabled else (enabled[0] if enabled else None)
    return {"enabled_types": enabled, "default_type": default}

# --- Bcrypt Monkeypatch for Passlib Compatibility ---
import bcrypt
if not hasattr(bcrypt, "__about__"):
    class BcryptAbout:
        __version__ = getattr(bcrypt, "__version__", "4.0.1")
    bcrypt.__about__ = BcryptAbout()
# ---------------------------------------------------

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

class AuthService:
    @staticmethod
    async def _get_session(db: Optional[AsyncSession] = None):
        """Helper to get a session if not provided"""
        if db:
            return db, False
        session = AsyncSessionLocal()
        return session, True

    @staticmethod
    async def generate_api_key(
        user_name: str,
        role: str = "user",
        real_name: str = None,
        remark: str = None,
        dept_code: str = None,
        org_path: str = None,
        extra_data: str = None,
        user_id: Optional[int] = None,
        status: int = USER_STATUS_ENABLED,
        email: Optional[str] = None,
        db: Optional[AsyncSession] = None,
        password: Optional[str] = None,
        business_role_ids: Optional[List[int]] = None,
        auth_source: str = "local",
    ) -> str:
        """
        生成 API 密钥 (ORM Version)

        status 默认为「启用」，保持既有调用方行为不变；账号自主注册走
        status=USER_STATUS_PENDING_REVIEW，注册时不放行登录但预先签发 Key，
        否则审核通过后密码登录会因取不到 API Key 而 500。

        `dept_code` / `org_path` 是主部门派生快照，**只能**由
        `DepartmentService.sync_primary_snapshot()` 维护。这两个参数保留只为兼容既有
        签名（仓库外可能还有脚本 import），实际传值一律拒绝：否则有人塞进外部系统的
        部门标识，`users.org_path` 就会冒出第三种格式并与关系表分叉。

        `password` / `business_role_ids` 是给批量导入用的可选初始化项：密码哈希与
        角色关系必须和建号在同一次提交里，否则会出现「账号建了但没密码」或「建了号
        却没角色」的半成品。默认 None 时行为与既有调用完全一致。
        """
        if dept_code is not None or org_path is not None:
            raise ValueError(
                "dept_code / org_path 是主部门派生快照，只能由 "
                "DepartmentService.sync_primary_snapshot() 维护；"
                "建号后请调用 PUT /management/users/{user_id}/departments 设置部门归属"
            )

        session, is_local = await AuthService._get_session(db)
        try:
            manager = get_api_key_manager()
            api_key, encrypted_key, hashed_key = manager.generate_api_key()
            
            new_user = User(
                user_name=user_name,
                real_name=real_name,
                email=email,
                api_key_encrypted=encrypted_key,
                api_key_hash=hashed_key,
                role=role,
                dept_code=dept_code,
                org_path=org_path,
                extra_data=extra_data,
                remark=remark,
                status=status,
                # 目录账号必须建号即带来源：建完再 UPDATE 会留下
                # 「账号已建、来源仍是 local」的窗口期，而 auth_source 正是
                # 账号来源的判据（展示与审计用），那个窗口期会留下「来源不明」的记录。
                auth_source=auth_source,
            )
            if user_id is not None:
                new_user.id = user_id
            session.add(new_user)
            if password:
                # bcrypt 是 CPU 密集的同步调用：放进线程池，避免批量导入时堵住事件循环
                new_user.password_hash = await asyncio.to_thread(
                    AuthService.get_password_hash, password
                )
                new_user.password_updated_at = datetime.now()
            if business_role_ids:
                # 先 flush 拿到自增主键，角色关系才能一次插入并随建号一起提交
                await session.flush()
                from app.models.permission import UserRoleRelation

                session.add_all(
                    [
                        UserRoleRelation(user_id=new_user.id, role_id=role_id)
                        for role_id in business_role_ids
                    ]
                )
            await session.commit()
            return api_key
        except Exception:
            await session.rollback()
            raise
        finally:
            if is_local:
                await session.close()

    # --- 门户会话令牌 ---
    # 浏览器只持有这类不透明随机令牌，真实 API Key 不再下发到前端。
    # 令牌写入 auth:api_key:{sha256(token)} —— 与真实 API Key 共用键空间，
    # 因此 verify_api_key 无需任何分支即可校验，下游 ctx.api_key 也自动继续可用。
    PORTAL_SESSION_PREFIX = "sess_"
    # 嵌入会话令牌前缀（由 EmbedService 签发）。登记到同一套索引，改用户状态时一并吊销。
    EMBED_SESSION_PREFIX = "emb_ses_"
    # 与 portal_session cookie 的 max_age 一致。滑动续期复用 verify_api_key 中的会话分支，
    # 该分支同样服务于 embed（其 TTL 亦为 86400）；若要调整，需同步确认两者。
    PORTAL_SESSION_TTL_SECONDS = 86400
    PORTAL_SESSION_TYPE = "portal"

    # --- 会话按用户吊销索引 ---
    # 会话缓存键是 auth:api_key:{sha256(token)}，单向哈希无法从 user_id 反查，
    # 所以签发时额外把缓存键登记进 auth:user_sessions:{user_id} 集合。
    # 禁用/删除用户、改角色、重置 Key 时据此成批吊销，否则这些会话会一直有效
    # （verify_api_key 缓存命中不查库，且会话还参与 24h 滑动续期）。
    SESSION_INDEX_PREFIX = "auth:user_sessions:"
    # 索引比单个会话活得久即可：会话滑动续期时会同步续期索引，多删不存在的键无害。
    SESSION_INDEX_TTL_SECONDS = 86400 * 7

    @staticmethod
    def _session_cache_key(token: str) -> str:
        return f"auth:api_key:{get_api_key_manager().hash_api_key(token)}"

    @staticmethod
    def _session_index_key(user_id) -> str:
        return f"{AuthService.SESSION_INDEX_PREFIX}{user_id}"

    @staticmethod
    async def _index_session(redis, user_id, cache_key: str) -> None:
        """把会话缓存键登记到该用户的索引集合（尽力而为，失败不影响签发）。"""
        if redis is None or not user_id:
            return
        try:
            index_key = AuthService._session_index_key(user_id)
            await redis.sadd(index_key, cache_key)
            await redis.expire(index_key, AuthService.SESSION_INDEX_TTL_SECONDS)
        except Exception as exc:
            logger.warning("登记会话索引失败（不影响本次签发）: %s", exc)

    @staticmethod
    def _as_text(value) -> str:
        """统一处理 Redis decode_responses 开关下的 bytes / str。"""
        if isinstance(value, bytes):
            return value.decode("utf-8", errors="replace")
        return "" if value is None else str(value)

    @staticmethod
    async def revoke_sessions_for_user(user_id, redis=None) -> int:
        """吊销某用户的全部会话令牌，返回删除的键数。

        只删会话（sess_/emb_ses_ 写入的 auth:api_key 键），不碰真实 API Key 的
        认证缓存——后者由 invalidate_user_auth_cache 单独处理。
        """
        if not user_id:
            return 0
        redis = redis or await get_redis()
        if not redis:
            return 0
        index_key = AuthService._session_index_key(user_id)
        removed = 0
        try:
            cache_keys = await redis.smembers(index_key)
            keys = [
                k.decode("utf-8", errors="replace") if isinstance(k, bytes) else str(k)
                for k in (cache_keys or [])
            ]
            if keys:
                removed = int(await redis.delete(*keys) or 0)
            await redis.delete(index_key)
        except Exception as exc:
            logger.warning("按用户吊销会话失败: %s", exc)
        return removed

    @staticmethod
    def _user_model_to_data(user) -> Dict:
        """User ORM -> 认证缓存 / 会话的统一数据结构（单一来源，避免字段漂移）。"""
        return {
            "user_id": str(user.id),
            "user_name": user.user_name,
            "real_name": user.real_name or user.user_name,
            "email": user.email or "",
            "role": user.role,
            # 账号来源：前端据此在个人中心显示「密码由企业目录管理」，
            # 并在用户管理列表展示来源徽章。改这一处，/auth/me 与三个登录接口一起生效。
            "auth_source": getattr(user, "auth_source", AUTH_SOURCE_LOCAL) or AUTH_SOURCE_LOCAL,
            "dept_code": user.dept_code or "",
            "org_path": user.org_path or "",
            "extra_data": user.extra_data or "",
            "created_at": user.created_at.strftime("%Y-%m-%d %H:%M:%S") if user.created_at else None,
            "remark": user.remark or "",
            "status": str(user.status),
        }

    @staticmethod
    async def _attach_department_label(session, user_data: Optional[Dict]) -> Optional[Dict]:
        """给身份字典补上**可读**的部门名（``dept_name``）。

        `users.dept_code` / `org_path` 都是机器标识：admin 的主部门在库里是
        `dept_code='main'`、`org_path='/main/'`（编码路径，不是 id 路径 `/1/`）。
        模型拿这两个值回答"我是什么部门的"，只能照搬路径 —— 上下文里没有中文部门名。

        `AgentServicePrompts.user_context_message` 有 `dept` 参数，但没人给它赋值。
        这里补上。

        查询失败（部门表未迁移、连接异常等）**不得影响认证**：降级为不注入该字段。
        """
        if not user_data:
            return user_data
        raw_user_id = user_data.get("user_id")
        if not raw_user_id:
            return user_data
        try:
            from app.services.department_service import DepartmentService

            label = await DepartmentService.department_label_for_user(
                session, int(str(raw_user_id))
            )
        except Exception:
            logger.debug("补全用户部门名称失败，降级为不注入", exc_info=True)
            return user_data
        # 即使没有部门也落这个键（空串）：缓存命中判断靠"键是否存在"，
        # 少了它，无部门用户每次请求都会回源查库。
        user_data["dept_name"] = label or ""
        return user_data

    @staticmethod
    async def create_portal_session(user_id: int, db: Optional[AsyncSession] = None) -> Optional[str]:
        """按 user_id 签发不透明会话令牌。

        Redis 不可用时返回 None，调用方回退到真实 API Key —— 登录不能被缓存层拖垮。
        """
        redis = await get_redis()
        if not redis:
            logger.warning("Redis 不可用，无法签发会话令牌，本次回退到真实 API Key")
            return None

        session, is_local = await AuthService._get_session(db)
        try:
            result = await session.execute(select(User).where(User.id == int(user_id)))
            user = result.scalar_one_or_none()
            if not user or user.status != 1:
                return None
            user_data = AuthService._user_model_to_data(user)
            await AuthService._attach_department_label(session, user_data)
        finally:
            if is_local:
                await session.close()

        token = f"{AuthService.PORTAL_SESSION_PREFIX}{secrets.token_urlsafe(32)}"
        payload = {
            **user_data,
            "session_type": AuthService.PORTAL_SESSION_TYPE,
            # 签发即视为刚复核过，避免登录后第一次请求就回源查库
            "verified_at": str(int(time.time())),
        }
        cache_key = AuthService._session_cache_key(token)
        try:
            await redis.hset(cache_key, mapping=payload)
            await redis.expire(
                cache_key,
                AuthService.PORTAL_SESSION_TTL_SECONDS,
            )
        except Exception as exc:
            logger.warning("写入会话令牌失败，本次回退到真实 API Key: %s", exc)
            return None

        # 登记进用户索引，供禁用/删号/降权/重置 Key 时成批吊销
        await AuthService._index_session(redis, user_data.get("user_id"), cache_key)

        return token

    @staticmethod
    async def revoke_portal_session(token: str) -> bool:
        """吊销单个会话令牌（登出即生效）。

        仅对会话令牌（sess_ 门户 / emb_ses_ 嵌入）生效，避免误删真实 API Key
        的认证缓存。
        """
        if not token or not token.startswith(
            (AuthService.PORTAL_SESSION_PREFIX, AuthService.EMBED_SESSION_PREFIX)
        ):
            return False

        redis = await get_redis()
        if not redis:
            return False

        cache_key = AuthService._session_cache_key(token)
        try:
            # 先取所属用户，便于把索引里的死键一并摘掉
            owner_id = None
            try:
                cached = await redis.hgetall(cache_key)
                if cached:
                    raw_uid = cached.get("user_id")
                    owner_id = (
                        raw_uid.decode("utf-8", errors="replace")
                        if isinstance(raw_uid, bytes)
                        else raw_uid
                    )
            except Exception:
                owner_id = None

            await redis.delete(cache_key)
            if owner_id:
                try:
                    await redis.srem(AuthService._session_index_key(owner_id), cache_key)
                except Exception:
                    pass
            return True
        except Exception as exc:
            logger.warning("吊销会话令牌失败: %s", exc)
            return False

    # --- 登录失败锁定 ---
    # 密码登录是在线暴力破解的目标；按用户名计数，达到阈值后在窗口内拒绝继续尝试。
    LOGIN_FAILURE_LIMIT = 5
    LOGIN_FAILURE_WINDOW_SECONDS = 900  # 15 分钟

    @staticmethod
    def _login_failure_key(username: str) -> str:
        return f"auth:login_fail:{(username or '').strip().lower()}"

    @staticmethod
    async def _login_guard_redis():
        """获取 Redis 连接；登录暴力破解防护不可用时报错（fail-closed）。"""
        from app.core.rate_limit import RateLimitUnavailableError

        try:
            redis = await get_redis()
        except Exception as exc:
            logger.warning("登录失败计数暂不可用: %s", exc)
            raise RateLimitUnavailableError("login guard redis unavailable") from exc
        if not redis:
            raise RateLimitUnavailableError("login guard redis unavailable")
        return redis

    @staticmethod
    async def get_login_failure_count(username: str) -> int:
        from app.core.rate_limit import RateLimitUnavailableError

        redis = await AuthService._login_guard_redis()
        try:
            value = await redis.get(AuthService._login_failure_key(username))
        except RateLimitUnavailableError:
            raise
        except Exception as exc:
            logger.warning("读取登录失败次数失败: %s", exc)
            raise RateLimitUnavailableError("login guard redis read failed") from exc
        if value is None:
            return 0
        text = value.decode("utf-8") if isinstance(value, bytes) else str(value)
        try:
            return int(text)
        except (TypeError, ValueError):
            return 0

    @staticmethod
    async def is_login_locked(username: str) -> bool:
        """该用户名是否已因失败次数过多被临时锁定。"""
        count = await AuthService.get_login_failure_count(username)
        return count >= AuthService.LOGIN_FAILURE_LIMIT

    @staticmethod
    async def record_login_failure(username: str) -> int:
        """记录一次登录失败，返回累计次数（Redis 不可用时 fail-closed）。"""
        from app.core.rate_limit import RateLimitUnavailableError

        redis = await AuthService._login_guard_redis()
        key = AuthService._login_failure_key(username)
        try:
            count = int(await redis.incr(key))
            if count == 1:
                await redis.expire(key, AuthService.LOGIN_FAILURE_WINDOW_SECONDS)
            elif hasattr(redis, "ttl"):
                try:
                    ttl = await redis.ttl(key)
                    if ttl == -1:
                        await redis.expire(key, AuthService.LOGIN_FAILURE_WINDOW_SECONDS)
                except Exception:
                    pass
            return count
        except RateLimitUnavailableError:
            raise
        except Exception as exc:
            logger.warning("记录登录失败次数失败: %s", exc)
            raise RateLimitUnavailableError("login guard redis write failed") from exc

    @staticmethod
    async def clear_login_failures(username: str) -> None:
        """登录成功后清零失败计数（Redis 不可用时 fail-open，不阻断已成功登录）。"""
        try:
            redis = await get_redis()
        except Exception as exc:
            logger.warning("清除登录失败次数时 Redis 不可用: %s", exc)
            return
        if not redis:
            return
        try:
            await redis.delete(AuthService._login_failure_key(username))
        except Exception as exc:
            logger.warning("清除登录失败次数失败: %s", exc)

    # --- API Key 登录暴力破解防护 ---
    # 与密码登录共用阈值/窗口；键名用 Key 指纹（不落明文）+ 可选可信来源地址。

    @staticmethod
    def api_key_login_fingerprint(api_key: str) -> str:
        manager = get_api_key_manager()
        return manager.hash_api_key(api_key or "")

    @staticmethod
    def _api_key_login_failure_key(fingerprint: str) -> str:
        return f"auth:api_key_login_fail:{(fingerprint or '').strip()}"

    @staticmethod
    def _api_key_login_ip_key(client_ip: str) -> str:
        return f"auth:api_key_login_ip:{(client_ip or 'unknown').strip()}"

    @staticmethod
    async def _read_guard_failure_count(redis_key: str) -> int:
        from app.core.rate_limit import RateLimitUnavailableError

        redis = await AuthService._login_guard_redis()
        try:
            value = await redis.get(redis_key)
        except RateLimitUnavailableError:
            raise
        except Exception as exc:
            logger.warning("读取 API Key 登录失败次数失败: %s", exc)
            raise RateLimitUnavailableError("api key login guard redis read failed") from exc
        if value is None:
            return 0
        text = value.decode("utf-8") if isinstance(value, bytes) else str(value)
        try:
            return int(text)
        except (TypeError, ValueError):
            return 0

    @staticmethod
    async def _incr_guard_failure(redis_key: str) -> int:
        from app.core.rate_limit import RateLimitUnavailableError

        redis = await AuthService._login_guard_redis()
        try:
            count = int(await redis.incr(redis_key))
            if count == 1:
                await redis.expire(redis_key, AuthService.LOGIN_FAILURE_WINDOW_SECONDS)
            elif hasattr(redis, "ttl"):
                try:
                    ttl = await redis.ttl(redis_key)
                    if ttl == -1:
                        await redis.expire(redis_key, AuthService.LOGIN_FAILURE_WINDOW_SECONDS)
                except Exception:
                    pass
            return count
        except RateLimitUnavailableError:
            raise
        except Exception as exc:
            logger.warning("记录 API Key 登录失败次数失败: %s", exc)
            raise RateLimitUnavailableError("api key login guard redis write failed") from exc

    @staticmethod
    async def is_api_key_login_locked(
        api_key: str, client_ip: Optional[str] = None
    ) -> bool:
        fp_key = AuthService._api_key_login_failure_key(
            AuthService.api_key_login_fingerprint(api_key)
        )
        if (
            await AuthService._read_guard_failure_count(fp_key)
            >= AuthService.LOGIN_FAILURE_LIMIT
        ):
            return True
        if not client_ip:
            return False
        ip_key = AuthService._api_key_login_ip_key(client_ip)
        return (
            await AuthService._read_guard_failure_count(ip_key)
            >= AuthService.LOGIN_FAILURE_LIMIT
        )

    @staticmethod
    async def record_api_key_login_failure(
        api_key: str, client_ip: Optional[str] = None
    ) -> None:
        fp_key = AuthService._api_key_login_failure_key(
            AuthService.api_key_login_fingerprint(api_key)
        )
        await AuthService._incr_guard_failure(fp_key)
        if client_ip:
            await AuthService._incr_guard_failure(
                AuthService._api_key_login_ip_key(client_ip)
            )

    @staticmethod
    async def clear_api_key_login_failures(
        api_key: str, client_ip: Optional[str] = None
    ) -> None:
        try:
            redis = await get_redis()
        except Exception as exc:
            logger.warning("清除 API Key 登录失败次数时 Redis 不可用: %s", exc)
            return
        if not redis:
            return
        keys = [
            AuthService._api_key_login_failure_key(
                AuthService.api_key_login_fingerprint(api_key)
            )
        ]
        if client_ip:
            keys.append(AuthService._api_key_login_ip_key(client_ip))
        for key in keys:
            try:
                await redis.delete(key)
            except Exception as exc:
                logger.warning("清除 API Key 登录失败次数失败 key=%s: %s", key, exc)

    # --- 注册申请限流 ---
    # 注册是公开接口（无鉴权），防止被脚本刷满待审核列表。三层结构：
    #   ① 账号名 3 次/小时 —— 拓扑无关，主力；
    #   ② 来源地址 5 次/小时 —— **仅在能确信该地址标识真实来源时生效**（见下方可信度判定）；
    #   ③ 待审核积压上限 —— 拓扑无关，兜底。
    # 与登录限流同策略：Redis 不可用时 fail-open，不能因为限流组件故障而关掉注册功能。
    REGISTER_IP_LIMIT = 5
    REGISTER_NAME_LIMIT = 3
    REGISTER_WINDOW_SECONDS = 3600  # 1 小时

    # 待审核申请积压上限 —— 与来源、请求头、部署拓扑都无关的兜底。
    # 它防的不是「某个来源刷量」（那是账号名 + 来源两个维度的事），而是「不管谁、
    # 待审核队列本身被灌爆」。触顶的语义是「管理员先处理一下」，不会误伤某个具体用户，
    # 也不会因为来源判定失效而静默变成平台级封禁。
    REGISTER_PENDING_LIMIT = 500

    # 账号名可用性预检的独立限流。
    # 预检接口本质是「这个账号名存不存在」的判定器，门槛必须比注册提交更高，
    # 否则它就成了批量用户名枚举的探针；60 次/小时足够正常边输边查，
    # 但要靠它枚举出可用账号名在时间上不可行。
    #
    # 与「提交」的来源限流不同，这一层**不做出处可信度判定、无条件生效**：
    # 万一来源判定失效导致全平台共用一个桶，这里的退化表现为「边输边查停用」，
    # 前端会静默退回提交时校验（用户不受阻），属于可接受的降级；
    # 而提交那一层一旦退化就是「谁都注册不了」，所以必须判可信度。
    REGISTER_CHECK_IP_LIMIT = 60
    REGISTER_CHECK_PREFIX = "auth:register:check:ip:"

    @staticmethod
    def _register_ip_key(client_ip: str) -> str:
        return f"auth:register:ip:{(client_ip or 'unknown').strip()}"

    # --- 忘记密码（邮件找回）---
    # 与注册/登录限流同策略：Redis 单条命令异常时 fail-open（限流组件故障不能把
    # 「找回密码」整体关掉）。Redis **整体**不可用是另一回事：那种情况下根本发不出
    # 可核销的链接，由端点直接 503（fail-closed）。
    #
    # 三个维度：
    #   ① 同邮箱 60 秒冷却 —— 挡住连点，也让「刚被申请过」无法被用来探测邮箱是否存在；
    #   ② 同邮箱 3 次/小时 —— 挡住对单个邮箱的邮件轰炸；
    #   ③ 同来源 5 次/小时 —— 挡住换邮箱刷量（来源可信度判定复用注册那一套）。
    # 链接有效期。签发时一次定死，不随用户停留滑动续期；到期由 Redis TTL 自动删除，
    # 没有清理任务。改这个数字必须同步改三处对外文案（重置邮件正文、重置页静态说明）
    # 与 tests/test_password_reset.py、tests/frontend/test_typewriter_contract.py 的断言。
    PWD_RESET_TTL_SECONDS = 900         # 链接有效期 15 分钟
    PWD_RESET_COOLDOWN_SECONDS = 60     # 同邮箱冷却
    PWD_RESET_EMAIL_LIMIT = 3           # 同邮箱每小时
    PWD_RESET_SOURCE_LIMIT = 5          # 同来源每小时
    PWD_RESET_WINDOW_SECONDS = 3600
    PWD_RESET_PREFIX = "auth:pwdreset:"

    # 个人中心「测试发信」：同一用户 60 秒冷却。
    # 与邮件找回的冷却不同，这里没有防枚举诉求，只是一个自助按钮 —— 但它会真的占用
    # SMTP 配额，所以必须挡住连点与脚本试探。
    MAIL_TEST_COOLDOWN_SECONDS = 60
    MAIL_TEST_COOLDOWN_PREFIX = "auth:mailtest:cd:"

    @staticmethod
    def pwd_reset_email_fingerprint(email: str) -> str:
        """邮箱的定长指纹。

        键名一律用指纹而不是明文邮箱：Redis 键名会出现在监控、慢日志与 KEYS 输出里，
        用户邮箱不该被写进去。同时先 strip + lower，避免 `A@x.com` 与 `a@x.com`
        落到两个桶而把每小时的邮件配额翻倍。
        """
        text = (email or "").strip().lower().encode("utf-8")
        return hashlib.sha256(text).hexdigest()

    @staticmethod
    def mail_test_cooldown_key(user_id) -> str:
        """自测发信的冷却键。

        键名用 user_id 而不是邮箱：这是「同一个人」的限流，不是「同收件人」的限流；
        且邮箱会变，用它做键会让用户改邮箱就绕过冷却。
        """
        return f"{AuthService.MAIL_TEST_COOLDOWN_PREFIX}{int(user_id)}"

    @staticmethod
    def pwd_reset_cooldown_key(email: str) -> str:
        return (
            f"{AuthService.PWD_RESET_PREFIX}cd:email:"
            f"{AuthService.pwd_reset_email_fingerprint(email)}"
        )

    @staticmethod
    def pwd_reset_email_count_key(email: str) -> str:
        return (
            f"{AuthService.PWD_RESET_PREFIX}cnt:email:"
            f"{AuthService.pwd_reset_email_fingerprint(email)}"
        )

    @staticmethod
    def pwd_reset_source_count_key(source: str) -> str:
        return f"{AuthService.PWD_RESET_PREFIX}cnt:ip:{(source or 'unknown').strip()}"

    # ------------------------------------------------------------------ #
    # 来源地址可信度
    #
    # request.client.host 是 **TCP 对端**，只有在 uvicorn 的 ProxyHeadersMiddleware
    # 信任该对端时才会被 X-Forwarded-For 改写成真实客户端 IP（uvicorn 默认只信任
    # FORWARDED_ALLOW_IPS，未设置时取 127.0.0.1）。本仓库任何地方都没有配置该变量，
    # 于是实际行为取决于部署形态：
    #
    #   - 无反代 / 反代与应用同机：client.host 就是真实客户端（同机场景下 uvicorn 会
    #     从 XFF 里解析出真实客户端，且 nginx 默认是「追加」而非「替换」，所以伪造 XFF 无效）；
    #   - 反代在异机 / 异 Pod（如 k8s ingress）：client.host 是**反代自己**，且它不在
    #     XFF 链里。此时若仍按 client.host 限流，全平台会共用同一个计数器，
    #     「5 次/小时」会静默退化成「全平台每小时只能注册 5 个」。
    #
    # 后者是无法从请求里直接观测的，所以判定规则取「宁可不限，也不误伤」：
    # ------------------------------------------------------------------ #

    @staticmethod
    def _normalize_ip(raw: Optional[str]) -> Optional[str]:
        """把 `1.2.3.4:5678` / `[::1]:443` / `1.2.3.4` 归一成压缩后的 IP 字面量。"""
        text = (raw or "").strip()
        if not text:
            return None
        if text.startswith("[") and "]" in text:
            text = text[1:text.index("]")]
        elif text.count(":") == 1:
            text = text.rsplit(":", 1)[0]
        try:
            return ipaddress.ip_address(text).compressed
        except ValueError:
            return None

    @classmethod
    def _is_trustworthy_source(cls, client_host: str, forwarded_for: Optional[str]) -> bool:
        """client_host 是否可信地标识了一个真实外部来源。

        两条必要条件，缺一不可：
        ① 必须是**公网**地址。回环 / 私网 / 链路本地 / CGNAT / 保留段一定是基础设施
           （反代、ingress、sidecar），不是终端用户；若反代恰好没设 XFF，这是唯一能
           拦住「全局共用计数器」的一道网。
        ② 若请求带 XFF，则 client_host 必须**出现在 XFF 链里**——说明 uvicorn 确实从
           XFF 解析出了它，它代表真实客户端；不在链里说明它是「不被信任的对端地址」。

        代价（刻意接受）：服务部署在纯内网、用户也都是私网地址时，这一层等于关闭，
        仅由「账号名维度 + 待审核积压上限」两层兜底。这比误判成全平台封禁安全得多。
        """
        normalized = cls._normalize_ip(client_host)
        if normalized is None:
            return False  # 非 IP（unix socket、测试替身）一律不信
        try:
            if not ipaddress.ip_address(normalized).is_global:
                return False
        except ValueError:  # pragma: no cover - _normalize_ip 已保证可解析
            return False

        header = (forwarded_for or "").strip()
        if not header:
            return True  # 没有任何代理痕迹，对端就是来源本身
        hops = {cls._normalize_ip(hop) for hop in header.split(",")}
        return normalized in hops

    @staticmethod
    def resolve_client_ip(request) -> str:
        """真实客户端 IP。

        两段式：
        ① uvicorn 配了 `--forwarded-allow-ips` 且信任对端时，`request.client.host`
           已经被改写成真实客户端，直接用；
        ② 否则对端是**反代 / 网关**（回环或私网），此时去读转发头。

        为什么②必须做：`--forwarded-allow-ips` 默认只信任 `127.0.0.1`。nginx 在另一台
        机器或另一个容器时（如 `10.4.192.70`），uvicorn 不采信 XFF，登录日志里记的
        就全是代理 IP —— 排查「谁在试密码」时等于没有信息。

        只在**对端是私网/回环**时才读转发头：公网客户端直连时对端本身就是它自己，
        不走进这个分支，因此内网之外无法靠伪造 XFF 冒充他人。
        """
        client = getattr(request, "client", None)
        host = getattr(client, "host", None) if client else None
        peer = str(host or "").strip()

        normalized = AuthService._normalize_ip(peer)
        if normalized is not None:
            try:
                if ipaddress.ip_address(normalized).is_global:
                    return normalized  # 对端就是真实客户端
            except ValueError:  # pragma: no cover
                pass

        forwarded = AuthService._forwarded_client_ip(request)
        if forwarded:
            return forwarded
        # 回退到对端本身，但用归一化形态（去掉端口、压缩 IPv6）
        return normalized or peer or "unknown"

    @staticmethod
    def _forwarded_client_ip(request) -> Optional[str]:
        """从转发头里取真实客户端；取不到或不是合法 IP 时返回 None。

        优先级：`X-Real-IP`（nginx 单值，最直接）→ `X-Forwarded-For` 最左项
        （标准约定最左是原始客户端；右边的都是各级代理）。
        """
        headers = getattr(request, "headers", None)
        if headers is None:
            return None
        try:
            real_ip = headers.get("x-real-ip")
        except Exception:  # pragma: no cover - 非标准 Request 替身
            real_ip = None
        candidate = AuthService._normalize_ip(real_ip)
        if candidate:
            return candidate

        try:
            chain = headers.get("x-forwarded-for")
        except Exception:  # pragma: no cover
            chain = None
        if not chain:
            return None
        for hop in str(chain).split(","):
            normalized = AuthService._normalize_ip(hop)
            if normalized:
                return normalized
        return None

    @classmethod
    def resolve_rate_limit_source(cls, request) -> Optional[str]:
        """返回可用于「按来源限流」的地址；无法确信时返回 None（即不按来源限流）。"""
        client_host = cls.resolve_client_ip(request)
        try:
            forwarded_for = request.headers.get("x-forwarded-for")
        except Exception:  # pragma: no cover - 非标准 Request 替身
            forwarded_for = None
        if not cls._is_trustworthy_source(client_host, forwarded_for):
            logger.info(
                "注册来源地址不可信，跳过按来源限流: client_host=%s xff=%s",
                client_host,
                forwarded_for,
            )
            return None
        return client_host

    @staticmethod
    async def count_pending_registrations(db: Optional[AsyncSession] = None) -> int:
        """待审核账号数量（注册积压兜底与用户管理页徽章共用同一口径）。"""
        session, is_local = await AuthService._get_session(db)
        try:
            total = (
                await session.execute(
                    select(func.count())
                    .select_from(User)
                    .where(User.status == USER_STATUS_PENDING_REVIEW)
                )
            ).scalar()
            return int(total or 0)
        finally:
            if is_local:
                await session.close()

    @staticmethod
    def _register_name_key(user_name: str) -> str:
        # 截断到 64 字符：账号名规则是 3–32 位，但限流在校验之前执行，
        # 不能因为调用方塞了个超长字符串就在 Redis 里写一个超大 key。
        return f"auth:register:name:{(user_name or '').strip().lower()[:64]}"

    @staticmethod
    async def _register_counter_hit(key: str, limit: int) -> bool:
        """自增计数并返回是否超限。Redis 不可用时返回 False（放行）。"""
        redis = await AuthService._login_guard_redis()
        if not redis:
            return False
        try:
            count = int(await redis.incr(key))
            if count == 1:
                await redis.expire(key, AuthService.REGISTER_WINDOW_SECONDS)
            return count > limit
        except Exception as exc:
            logger.warning("注册限流计数失败，本次放行: %s", exc)
            return False

    @staticmethod
    async def is_registration_rate_limited(
        client_ip: Optional[str], user_name: str
    ) -> bool:
        """IP 或账号名任一维度超限即返回 True。

        client_ip 为 None 表示「无法确信该地址标识真实来源」（见 resolve_rate_limit_source），
        此时**只按账号名限流**：宁可少一层防护，也不能让全平台共用计数器。
        账号名维度必须先判定，否则换着账号名刷时它永远从 1 开始。
        """
        if await AuthService._register_counter_hit(
            AuthService._register_name_key(user_name), AuthService.REGISTER_NAME_LIMIT
        ):
            return True
        if not client_ip:
            return False
        return await AuthService._register_counter_hit(
            AuthService._register_ip_key(client_ip), AuthService.REGISTER_IP_LIMIT
        )

    @staticmethod
    async def is_user_name_taken(user_name: str, db: Optional[AsyncSession] = None) -> bool:
        """账号名是否已被占用（大小写不敏感，任意状态都算占用）。

        注册提交与「账号名可用性预检」共用这一入口，确保两侧判定口径完全一致——
        否则预检说可用、提交却报重名，用户会认为系统在骗人。

        必须显式 lower() 比对：MySQL 侧 ai_agent_users 是 utf8mb4_unicode_ci（大小写不敏感），
        而 PostgreSQL 默认区分大小写；不归一化会让两个库行为不一致，PG 上会直接撞唯一索引。
        """
        session, is_local = await AuthService._get_session(db)
        try:
            row = (
                await session.execute(
                    select(User.id).where(
                        func.lower(User.user_name) == (user_name or "").strip().lower()
                    )
                )
            ).first()
            return row is not None
        finally:
            if is_local:
                await session.close()

    # 邮箱的格式上限与宽松正则。刻意不做 RFC 5322 全量校验：
    # 过度严格会误伤合法地址（带引号的本地部分、IDN 域名等），而平台并不真的投递到
    # 任意合法地址——真正能发现写错的办法只有发信验证，那是已决策不做的事。
    EMAIL_MAX_LENGTH = 254
    _EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

    @staticmethod
    def normalize_email(raw: Optional[str], strict: bool = False) -> Optional[str]:
        """归一化邮箱：去空白 → 空串转 None → 小写。

        strict=True 时格式非法抛 ValueError；strict=False（默认）时返回 None，
        供「用户还在输入」的场景使用，避免为了探测格式而反复抛异常。
        """
        text = (raw or "").strip().lower()
        if not text:
            return None
        if (
            len(text) > AuthService.EMAIL_MAX_LENGTH
            or not AuthService._EMAIL_RE.match(text)
        ):
            if strict:
                raise ValueError("邮箱格式不正确")
            return None
        return text

    @staticmethod
    async def is_user_email_taken(
        email: str,
        exclude_user_id: Optional[int] = None,
        db: Optional[AsyncSession] = None,
    ) -> bool:
        """邮箱是否已被占用（大小写不敏感，任意状态都算占用）。

        与 is_user_name_taken 同构：注册、管理员增改、个人中心自助编辑三处共用，
        确保判定口径一致。同样显式 lower() 比对——写入时已归一化，但手工 SQL 或
        第三方同步可能绕过应用层，且两个库的 collation 行为不同。

        exclude_user_id 用于「编辑自己」：不排除会把用户自己判成重复。
        """
        normalized = AuthService.normalize_email(email)
        if not normalized:
            return False  # 未填写不参与唯一性
        session, is_local = await AuthService._get_session(db)
        try:
            stmt = select(User.id).where(func.lower(User.email) == normalized)
            if exclude_user_id is not None:
                stmt = stmt.where(User.id != exclude_user_id)
            return (await session.execute(stmt)).first() is not None
        finally:
            if is_local:
                await session.close()

    @staticmethod
    def is_email_unique_violation(exc: Exception) -> bool:
        """该 IntegrityError 是否由邮箱唯一索引引起。

        注册接口已经有一个捕获 IntegrityError 的分支（用于账号名冲突），
        不区分就会把邮箱冲突误报成「账号名已被占用」——这是本特性最容易写错的一处。
        """
        return "uk_ai_agent_users_email" in str(getattr(exc, "orig", exc))

    @staticmethod
    async def is_registration_check_rate_limited(client_ip: str) -> bool:
        """账号名可用性预检是否超限（按 IP 单独计数，与提交计数互不影响）。"""
        key = f"{AuthService.REGISTER_CHECK_PREFIX}{(client_ip or 'unknown').strip()}"
        return await AuthService._register_counter_hit(
            key, AuthService.REGISTER_CHECK_IP_LIMIT
        )

    # --- 个人中心「修改邮箱」的实时预检限流 ---
    # 与注册预检同为「存在性判定器」、同样可能被用来枚举邮箱，但**按用户**计数：
    # 该接口要求登录，按 IP 会在办公网 NAT 下把同事实一起误伤。
    EMAIL_CHECK_USER_LIMIT = 60
    EMAIL_CHECK_PREFIX = "auth:email:check:user:"

    @staticmethod
    async def is_email_check_rate_limited(user_id: int) -> bool:
        """邮箱可用性预检是否超限（按用户单独计数，与其它计数互不影响）。"""
        key = f"{AuthService.EMAIL_CHECK_PREFIX}{int(user_id)}"
        return await AuthService._register_counter_hit(
            key, AuthService.EMAIL_CHECK_USER_LIMIT
        )

    @staticmethod
    async def verify_app_center_access_token(
        token: str, db: Optional[AsyncSession] = None
    ) -> Optional[Dict]:
        """校验应用中心外链短期 access_token（``act_``）。

        **安全边界**：``act_`` 不得进入 ``verify_api_key`` / 通用 Portal 鉴权。
        它只用于 ``POST …/external-session`` 一次性升成 HttpOnly ``portal_session``。
        若把它当成 Bearer 调任意门户 API，等于把外链短期票升级成完整用户会话且
        对 XSS 可读——不可接受。
        """
        from app.services.app_center.external_ticket import (
            ACCESS_PREFIX,
            AppCenterExternalTicketService,
        )

        raw = (token or "").strip()
        if not raw.startswith(ACCESS_PREFIX):
            return None
        payload = await AppCenterExternalTicketService.resolve_access_token(raw)
        if not payload:
            return None
        uid = int(payload.get("user_id") or 0)
        if not uid:
            return None

        session, is_local = await AuthService._get_session(db)
        try:
            result = await session.execute(select(User).where(User.id == uid))
            user = result.scalar_one_or_none()
            if not user or user.status != 1:
                return None
            user_data = AuthService._user_model_to_data(user)
            await AuthService._attach_department_label(session, user_data)
        finally:
            if is_local:
                await session.close()

        user_data["app_center_app_id"] = str(payload.get("app_id") or "")
        user_data["session_type"] = "app_center_external"
        return user_data

    @staticmethod
    async def verify_api_key(api_key: str, db: Optional[AsyncSession] = None) -> Optional[Dict]:
        """
        校验 API Key (Redis -> ORM)
        """
        # act_ 故意不在此放行：只能走 external-session 升 HttpOnly 会话。
        if (api_key or "").startswith("act_"):
            return None

        manager = get_api_key_manager()
        hashed_key = manager.hash_api_key(api_key)
        cache_key = f"auth:api_key:{hashed_key}"
        
        # 1. Redis Cache
        redis = await get_redis()
        if redis:
            cached_user = await redis.hgetall(cache_key)
            if cached_user:
                 # 增强校验：检查 status 字段
                 # 如果 status 缺失（旧缓存）或者 status不是 "1"，视为无效/需要重新验证
                 if cached_user.get("status") != "1" or "dept_name" not in cached_user:
                     # status 缺失（旧缓存）或旧缓存还没有可读部门名 → 回源补齐
                     pass # Fall through to DB
                 else:
                     if cached_user.get("session_type") in ("embed", "portal"):
                         # 会话令牌：低频回源复核 status/role。
                         # 吊销索引已覆盖全部管理路径，这里是兜底——万一有入口直接改了库，
                         # 最迟 SESSION_REVERIFY_SECONDS 后也会失效，而不是拖到 24h。
                         now_ts = int(time.time())
                         last_verified = 0
                         try:
                             last_verified = int(
                                 AuthService._as_text(cached_user.get("verified_at")) or 0
                             )
                         except (TypeError, ValueError):
                             last_verified = 0

                         # 绝对寿命：滑动续期只能延长「闲置超时」，不能让令牌靠持续打点
                         # 永生。嵌入令牌会落在 iframe 的 sessionStorage 里（JS 可读），
                         # 一旦泄露，没有绝对上限就只能靠管理员禁用账号来收场。
                         from app.services.embed_service import (
                             SESSION_TOKEN_MAX_LIFETIME_SECONDS,
                             SESSION_TOKEN_TTL_SECONDS,
                         )

                         issued_at = 0
                         try:
                             issued_at = int(
                                 AuthService._as_text(cached_user.get("issued_at")) or 0
                             )
                         except (TypeError, ValueError):
                             issued_at = 0
                         if issued_at and now_ts - issued_at > SESSION_TOKEN_MAX_LIFETIME_SECONDS:
                             logger.info(
                                 "会话令牌超过绝对寿命上限，已作废: user=%s type=%s age=%ds",
                                 AuthService._as_text(cached_user.get("user_name")),
                                 AuthService._as_text(cached_user.get("session_type")),
                                 now_ts - issued_at,
                             )
                             try:
                                 await redis.delete(cache_key)
                             except Exception:
                                 pass
                             return None

                         if now_ts - last_verified > AuthService.SESSION_REVERIFY_SECONDS:
                             refreshed = await AuthService._reverify_session(
                                 redis, cache_key, cached_user, db
                             )
                             if refreshed is None:
                                 return None
                             refreshed["verified_at"] = str(now_ts)
                             cached_user = refreshed
                             try:
                                 await redis.hset(
                                     cache_key,
                                     mapping={
                                         k: AuthService._as_text(v)
                                         for k, v in cached_user.items()
                                         if v is not None
                                     },
                                 )
                             except Exception as exc:
                                 logger.warning("刷新会话缓存失败，本次仍按复核结果放行: %s", exc)

                             # 滑动续期**只跟随复核**发生（每 SESSION_REVERIFY_SECONDS 一次），
                             # 不再每个请求都发两条 EXPIRE：
                             #   - 24h 的 TTL 不需要精确到秒级顺延，晚 5 分钟续没有任何影响；
                             #   - 聊天是高频接口（一轮对话几十个请求），每请求两次往返纯属浪费。
                             # 续期时长取 min(闲置 TTL, 绝对寿命剩余)，避免把 TTL 续到
                             # 绝对上限之外。
                             ttl = SESSION_TOKEN_TTL_SECONDS
                             if issued_at:
                                 ttl = max(
                                     0,
                                     min(
                                         SESSION_TOKEN_TTL_SECONDS,
                                         issued_at
                                         + SESSION_TOKEN_MAX_LIFETIME_SECONDS
                                         - now_ts,
                                     ),
                                 )
                             if ttl > 0:
                                 try:
                                     await redis.expire(cache_key, ttl)
                                     await redis.expire(
                                         AuthService._session_index_key(cached_user.get("user_id")),
                                         AuthService.SESSION_INDEX_TTL_SECONDS,
                                     )
                                 except Exception:
                                     pass
                     return cached_user

        # 2. DB Query
        session, is_local = await AuthService._get_session(db)
        try:
            result = await session.execute(
                select(User).where(User.api_key_hash == hashed_key)
            )
            user = result.scalar_one_or_none()
            
            user_data = None
            if user and user.status == 1:
                user_data = AuthService._user_model_to_data(user)
                await AuthService._attach_department_label(session, user_data)
            
            # 3. Cache to Redis
            if user_data and redis:
                await redis.hset(cache_key, mapping=user_data)
                await redis.expire(cache_key, 3600)

            return user_data
        finally:
            if is_local:
                await session.close()

    # 会话令牌回源复核间隔（秒）。取值要权衡：越短越能及时反映禁用/降权，
    # 越长则 DB 压力越小。
    #
    # 取 300s 而不是 60s：管理路径（禁用用户、改角色、删号）都会走
    # `revoke_sessions_for_user` 直接删缓存、**即时生效**；这里的回源只是兜住
    # 「有人绕过管理接口直接改库」的漏网场景，晚 5 分钟发现可以接受。而 60s 对活跃
    # 会话意味着每个嵌入用户每分钟一次单行查询，在挂件场景里被放大得很明显。
    SESSION_REVERIFY_SECONDS = 300

    @staticmethod
    async def _reverify_session(
        redis,
        cache_key: str,
        cached_user: Dict,
        db: Optional[AsyncSession] = None,
    ) -> Optional[Dict]:
        """按 user_id 回源复核会话用户的 status/role，返回刷新后的会话数据。

        用户已被删除或禁用时，就地吊销该会话并返回 None —— 会话缓存命中路径
        默认不查库，没有这一步，禁用/降权会因为缓存而迟迟不生效。
        """
        user_id_text = AuthService._as_text(cached_user.get("user_id")).strip()
        if not user_id_text.isdigit():
            # 缓存里没有可用 user_id（老数据）时按原样放行，交由吊销索引处理
            return cached_user

        session, is_local = await AuthService._get_session(db)
        refreshed_label = ""
        try:
            user = await session.get(User, int(user_id_text))
            # 部门名趁 session 还开着取（下面 finally 就关连接了）。
            # 单独包一层 try：部门表查不出来不能等同于"复核失败"，
            # 否则会 fail-open 跳过状态检查，禁用用户的会话就吊销不掉了。
            if user is not None and int(getattr(user, "status", 0) or 0) == 1:
                try:
                    from app.services.department_service import DepartmentService

                    refreshed_label = await DepartmentService.department_label_for_user(
                        session, int(user_id_text)
                    )
                except Exception:
                    logger.debug("复核时补全部门名称失败，忽略", exc_info=True)
        except Exception as exc:
            # 复核失败不应把在线用户全踢下线（fail-open），沿用缓存
            logger.warning("会话回源复核失败，本次沿用缓存: %s", exc)
            return cached_user
        finally:
            if is_local:
                await session.close()

        if not user or user.status != 1:
            try:
                await redis.delete(cache_key)
                await redis.srem(AuthService._session_index_key(user_id_text), cache_key)
            except Exception as exc:
                logger.warning("吊销失效会话失败: %s", exc)
            logger.info("会话所属用户已被删除或禁用，已吊销其会话: user_id=%s", user_id_text)
            return None

        # 用库里的最新身份字段覆盖缓存，保留会话自有字段
        refreshed = AuthService._user_model_to_data(user)
        # 与 `_attach_department_label` 保持一致：没有部门也落键（空串）。
        # 注：此处写回用的是 HSET，它只覆盖给出的字段、不删未提及的字段，所以即便不落键
        # 也不会造成缓存穿透；落键是为了让两支产出逻辑写法一致，避免以后改成整键重写时踩坑。
        refreshed["dept_name"] = refreshed_label or ""
        # 会话自有字段：复核只刷新身份（角色/部门/状态），不得重置会话的**诞生时刻**——
        # 丢了 issued_at 就等于给令牌续了一条绝对寿命。
        for key in ("session_type", "agent_id", "created_by_user_id", "issued_at"):
            value = cached_user.get(key)
            if value is not None:
                refreshed[key] = AuthService._as_text(value)
        return refreshed

    @staticmethod
    async def resolve_user_by_username(username: str, db: AsyncSession) -> Optional[Dict]:
        """
        按登录名解析启用用户，返回与 verify_api_key 一致的业务字段（不含 api_key）。
        供 ChatBI sql/checkauth 等按 Body username 解析用户的链路使用（默认仍要求 API Key）。
        """
        name = (username or "").strip()
        if not name:
            return None
        result = await db.execute(select(User).where(User.user_name == name))
        user = result.scalar_one_or_none()
        if not user or user.status != 1:
            return None
        return {
            "user_id": str(user.id),
            "user_name": user.user_name,
            "real_name": user.real_name or user.user_name,
            "email": user.email or "",
            "role": user.role,
            "dept_code": user.dept_code or "",
            "org_path": user.org_path or "",
            "extra_data": user.extra_data or "",
            "created_at": user.created_at.strftime("%Y-%m-%d %H:%M:%S") if user.created_at else None,
            "remark": user.remark or "",
        }

    @staticmethod
    async def reset_api_key(user_id: int, db: Optional[AsyncSession] = None) -> Optional[str]:
        """
        重置 API Key
        """
        session, is_local = await AuthService._get_session(db)
        try:
            manager = get_api_key_manager()
            api_key, encrypted_key, hashed_key = manager.generate_api_key()
            
            # Fetch user first to get old hash for cache clearing
            user = await session.get(User, user_id)
            if not user:
                return None
            
            old_hash = user.api_key_hash
            
            # Update
            user.api_key_encrypted = encrypted_key
            user.api_key_hash = hashed_key
            await session.commit()
            
            # Clear Cache
            if old_hash:
                cache_key = f"auth:api_key:{old_hash}"
                redis = await get_redis()
                if redis:
                    await redis.delete(cache_key)

            try:
                await AuthService.revoke_sessions_for_user(user_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "重置 API Key 后吊销会话失败 user_id=%s: %s", user_id, exc
                )

            return api_key
        except Exception:
            await session.rollback()
            raise
        finally:
            if is_local:
                await session.close()
    
    @staticmethod
    async def get_decrypted_api_key(user_id: int, db: Optional[AsyncSession] = None) -> Optional[str]:
        """
        获取解密 API Key
        """
        session, is_local = await AuthService._get_session(db)
        try:
            user = await session.get(User, user_id)
            if not user or not user.api_key_encrypted:
                return None
            
            manager = get_api_key_manager()
            return manager.decrypt_api_key(user.api_key_encrypted)
        finally:
            if is_local:
                await session.close()

    @staticmethod
    async def register_online_state(api_key: str, user_data: Dict):
        """
        主动注册在线状态到 Redis
        """
        manager = get_api_key_manager()
        hashed_key = manager.hash_api_key(api_key)
        cache_key = f"auth:api_key:{hashed_key}"
        
        redis = await get_redis()
        if redis:
            clean_data = {}
            for k, v in user_data.items():
                if v is None:
                    continue
                elif isinstance(v, bool):
                    clean_data[k] = "1" if v else "0"
                elif isinstance(v, (str, int, float, bytes)):
                    clean_data[k] = v
                else:
                    clean_data[k] = str(v)

            # 确保 status 字段存在
            if "status" not in clean_data:
                clean_data["status"] = "1"
            
            await redis.hset(cache_key, mapping=clean_data)
            await redis.expire(cache_key, 3600)
    
    @staticmethod
    async def verify_admin_login(api_key: str, db: Optional[AsyncSession] = None) -> Optional[Dict]:
        """校验管理员登录"""
        user = await AuthService.verify_api_key(api_key, db)
        if not user or user.get("role") != "admin":
            return None
        return user

    @staticmethod
    async def expire_api_key(api_key: str):
        """退出登录 (仅清缓存)"""
        manager = get_api_key_manager()
        hashed_key = manager.hash_api_key(api_key)
        cache_key = f"auth:api_key:{hashed_key}"
        redis = await get_redis()
        if redis:
            await redis.delete(cache_key)

    @staticmethod
    async def invalidate_user_auth_cache(
        user_id: int,
        db: Optional[AsyncSession] = None,
        api_key_hash: Optional[str] = None,
        *,
        revoke_sessions: bool = False,
    ) -> None:
        """
        按用户清除认证缓存（真实 API Key 的缓存，可选连带该用户的全部会话令牌）。

        系统角色 / 启用状态变更后必须调用，否则 require_permission 会在最长 1 小时内
        继续读到旧的 role/status。

        会话令牌（sess_ / emb_ses_）的缓存键是「令牌哈希」而非「用户 api_key_hash」，
        只删后者不会让已有会话失效——因此吊销会话必须再按 user_id 索引成批删除，
        否则旧会话既不会失效，还会随活跃调用持续滑动续期。

        `revoke_sessions` 默认 False，且新增调用方必须慎重对待：吊销会话是破坏性
        操作，会让该用户所有设备立即掉线。目前只有「账号被禁用/启用、账号被删除」
        这类管理路径显式传 True（见 management.py）；纯粹为刷新权限缓存的调用
        （见 PermissionService._invalidate_user_cache，例如用户新建知识库数据集时
        给自己授权、按角色批量授权）必须保持 False，否则用户会被自己的日常操作
        踢到登录页——这类变更改为「认证缓存立即失效 + 会话低频回源复核（≤60s）」
        生效，用户无需重新登录。
        """
        hashed = (api_key_hash or "").strip()
        if not hashed:
            session, is_local = await AuthService._get_session(db)
            try:
                user = await session.get(User, user_id)
                hashed = (user.api_key_hash or "").strip() if user else ""
            finally:
                if is_local:
                    await session.close()

        redis = await get_redis()
        if not redis:
            return

        if hashed:
            try:
                await redis.delete(f"auth:api_key:{hashed}")
            except Exception as e:
                logger.warning(
                    "Failed to invalidate auth api_key cache for user %s: %s",
                    user_id,
                    e,
                )

        # 与 hashed 是否存在无关：删除用户时可能拿不到旧 hash，但会话仍须吊销。
        # 仅在管理路径显式要求时执行：默认不吊销，避免权限缓存清理把用户踢下线。
        if revoke_sessions:
            await AuthService.revoke_sessions_for_user(user_id, redis)

    @staticmethod
    def verify_password_hash(plain_password: str, hashed_password: str) -> bool:
        if len(plain_password.encode('utf-8')) > 72:
            plain_password = plain_password.encode('utf-8')[:72].decode('utf-8', errors='ignore')
        return pwd_context.verify(plain_password, hashed_password)

    @staticmethod
    def get_password_hash(password: str) -> str:
        if len(password.encode('utf-8')) > 72:
            password = password.encode('utf-8')[:72].decode('utf-8', errors='ignore')
        return pwd_context.hash(password)

    @staticmethod
    async def verify_user_password(username: str, password: str, db: Optional[AsyncSession] = None) -> dict:
        """校验用户名密码"""
        session, is_local = await AuthService._get_session(db)
        try:
            result = await session.execute(select(User).where(User.user_name == username))
            user = result.scalar_one_or_none()
            
            if not user:
                return {"status": "fail", "message": "用户名或密码错误"}

            # 待审核与「已禁用」必须分开提示：前者是正常流程中的中间态，
            # 若沿用「账户已被禁用」会让申请人以为账号被拒而反复联系管理员。
            if user.status == USER_STATUS_PENDING_REVIEW:
                return {
                    "status": "pending_review",
                    "message": "账号正在审核中，请等待管理员审核通过后再登录",
                }

            if user.status != USER_STATUS_ENABLED:
                 return {"status": "fail", "message": "账户已被禁用"}

            # 同一个账号可以走两条通道：本地 Tab 校验 password_hash，
            # LDAP Tab 去目录校验。auth_source 只记录「账号从哪来」，不限制登录方式。
            # （若希望目录停用即失效，靠同步把本地账号一并禁用，而不是封死本地通道。）

            if not user.password_hash:
                return {"status": "error_no_password", "message": "尚未设置密码，请先使用 API Key 登录并设置密码"}
            
            if AuthService.verify_password_hash(password, user.password_hash):
                return {
                    "status": "success",
                    "user": {
                         "user_id": str(user.id),
                         "user_name": user.user_name,
                         "real_name": user.real_name or user.user_name,
                         "email": user.email or "",
                         "role": user.role,
                         "dept_code": user.dept_code or "",
                         "org_path": user.org_path or "",
                         "extra_data": user.extra_data or "",
                         "created_at": user.created_at.strftime("%Y-%m-%d %H:%M:%S") if user.created_at else None,
                         "remark": user.remark or "",
                         "two_factor_enabled": bool(user.two_factor_enabled)
                    }
                }
            else:
                return {"status": "fail", "message": "用户名或密码错误"}
        finally:
            if is_local:
                await session.close()

    @staticmethod
    def validate_password_complexity(password: str, username: Optional[str] = None) -> tuple[bool, str]:
        """
        验证密码是否符合等保二级/三级复杂度要求：
        1. 长度为 8 到 32 个字符
        2. 不能包含空格或不可见空白字符
        3. 必须至少包含以下 4 种字符类别中的 3 种：
           - 大写英文字母 (A-Z)
           - 小写英文字母 (a-z)
           - 数字 (0-9)
           - 特殊符号 (~!@#$%^&*()_+-=[]{}|;:,.<>?/ 等)
        4. 若提供 username 且长度 >= 3，密码不能包含用户名（不区分大小写）
        """
        if not password:
            return False, "密码不能为空"

        if len(password) < 8 or len(password) > 32:
            return False, "密码长度必须为 8 到 32 个字符"

        # Bcrypt 编码防溢出（最大 72 字节）
        if len(password.encode("utf-8")) > 72:
            return False, "密码字节长度超过系统上限（最大 72 字节）"

        if any(c.isspace() for c in password):
            return False, "密码不能包含空格或空白字符"

        has_upper = bool(re.search(r"[A-Z]", password))
        has_lower = bool(re.search(r"[a-z]", password))
        has_digit = bool(re.search(r"[0-9]", password))
        has_special = bool(re.search(r"[^A-Za-z0-9]", password))

        categories_count = sum([has_upper, has_lower, has_digit, has_special])
        if categories_count < 3:
            return False, "密码复杂度不符合等保要求：必须至少包含大写字母、小写字母、数字、特殊符号中的 3 种"

        if username and len(username.strip()) >= 3:
            clean_username = username.strip().lower()
            if clean_username in password.lower():
                return False, "密码不能包含用户名"

        return True, "密码符合等保复杂度要求"

    @staticmethod
    def generate_compliant_password(length: int = 16, username: Optional[str] = None) -> str:
        """生成一次就能过等保校验的随机密码（可用于直接邮件下发）。

        与 ``validate_password_complexity`` 是同一条规则的**两端**：这边生成、那边
        校验，且生成结果必定通过——因为管理员看不到明文，生成错了就没法现场改。

        细节：
        - 四类字符各先取一个，剩余位从合集里取，最后整体打乱（否则前四位固定
          是大写/小写/数字/符号，肉眼一看就知道规律）；
        - 剔除易混字符 I/l/1/O/0：用户是从邮件里手抄这串密码去登录的；
        - ``secrets`` 而非 ``random``——这是凭据，不是抽样；
        - 生成后仍用校验函数兜一遍（含「不能包含用户名」），最多重试 8 次。
        """
        import secrets

        if length < 8 or length > 32:
            raise ValueError("length must be between 8 and 32")

        pools = [
            "ABCDEFGHJKLMNPQRSTUVWXYZ",
            "abcdefghijkmnopqrstuvwxyz",
            "23456789",
            "!@#$%^&*-_=+?",
        ]
        alphabet = "".join(pools)
        rng = secrets.SystemRandom()

        for _ in range(8):
            chars = [secrets.choice(pool) for pool in pools]
            chars.extend(secrets.choice(alphabet) for _ in range(length - len(chars)))
            rng.shuffle(chars)
            candidate = "".join(chars)
            ok, _ = AuthService.validate_password_complexity(candidate, username=username)
            if ok:
                return candidate

        # 16 位四类齐全还撞上用户名，概率低到不可达；宁可报错让调用方记失败，
        # 也不能悄悄发一个不合规的密码出去。
        raise RuntimeError("failed to generate a compliant password")

    @staticmethod
    async def set_user_password(user_id: int, password: str, db: Optional[AsyncSession] = None) -> bool:
        """设置用户密码"""
        session, is_local = await AuthService._get_session(db)
        try:
            hashed = AuthService.get_password_hash(password)
            stmt = update(User).where(User.id == user_id).values(
                password_hash=hashed,
                password_updated_at=datetime.now()
            )
            result = await session.execute(stmt)
            await session.commit()
            return result.rowcount > 0
        except Exception:
            await session.rollback()
            raise
        finally:
            if is_local:
                await session.close()

    @staticmethod
    async def authenticate_sso_user(
        username: str,
        password: str,
        login_type: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> dict:
        """SSO 认证逻辑。

        1. 调用远程 SSO 接口
        2. 认证通过后，查询本地数据库映射权限

        ``login_type`` 是前端选的登录方式（local / ad）；不传时回落到 ``SSO_LOGIN_DEFAULT_TYPE``，
        这样前端还没升级到带选择器时行为不变。
        """
        # 1. 调用 SSO 接口
        # loginType 是 portal-web 后加的必传项（local / ad）。取值优先级：
        # 请求显式传入 > SSO_LOGIN_DEFAULT_TYPE 配置。传错/配错都在这里当场拦下——否则请求
        # 能发出去，拿回来是一个与口令无关的失败，排查时会被误判成密码错。
        capabilities = sso_login_capabilities()
        enabled_types = capabilities['enabled_types']
        requested_login_type = (login_type or '').strip().lower()
        configured_login_type = capabilities['default_type'] or ''
        effective_login_type = requested_login_type or configured_login_type
        login_type_source = 'request' if requested_login_type else 'default'

        # 开关是策略而不是装饰：被关掉的方式必须在这里就拒掉，否则绕过登录页直接打接口
        # 仍然能用。三种情况分开记日志，现场排障时才分得清是「没开」还是「配错了」。
        if not enabled_types:
            logger.error(
                "SSO 登录已全部关闭（SSO_LOGIN_AD / SSO_LOGIN_LOCAL 均为 off），拒绝发起认证: userName=%s",
                username,
            )
            return {"status": "fail", "message": "SSO 登录已关闭，请联系管理员"}
        if effective_login_type not in SSO_LOGIN_TYPES:
            logger.error(
                "SSO 登录方式非法，未发起认证: effective=%r source=%s requested=%r env=%r",
                effective_login_type, login_type_source, login_type, settings.SSO_LOGIN_DEFAULT_TYPE,
            )
            return {"status": "fail", "message": "登录方式暂不可用，请联系管理员"}
        if effective_login_type not in enabled_types:
            logger.warning(
                "SSO 登录方式已被关闭，未发起认证: userName=%s loginType=%s source=%s 当前可用=%s",
                username, effective_login_type, login_type_source, enabled_types,
            )
            return {"status": "fail", "message": "该登录方式已被管理员关闭，请换一种方式登录"}

        if not (settings.SSO_ACCESS_TOKEN or "").strip():
            logger.error(
                "SSO_ACCESS_TOKEN 未配置，拒绝 SSO 认证: userName=%s", username
            )
            return {
                "status": "fail",
                "message": "登录服务未正确配置，请联系管理员",
            }

        api_request = {
            'requestSystem': settings.SSO_REQUEST_SYSTEM,
            'requestBusiness': settings.SSO_REQUEST_BUSINESS,
            'operationType': 'LOGIN',
            'loginType': effective_login_type,
            'userName': username,
            'password': password
        }

        headers = {
            'YOVOLE-LAPLACE-API-ACCESS-TOKEN': settings.SSO_ACCESS_TOKEN,
            'Content-Type': 'application/json;charset=UTF-8'
        }

        # 排障要能回答「这次登录到底发了什么、SSO 回了什么、花了多久」。
        # 唯一不记录的是口令本身；其余字段都是定位协议/配置问题所必需的。
        logger.info(
            "SSO 认证开始: userName=%s loginType=%s(来源=%s) url=%s requestSystem=%s requestBusiness=%s timeout=%ss",
            username, effective_login_type, login_type_source, settings.SSO_API_URL,
            settings.SSO_REQUEST_SYSTEM, settings.SSO_REQUEST_BUSINESS, settings.SSO_TIMEOUT,
        )
        started_at = time.perf_counter()

        try:
            async with httpx.AsyncClient(
                timeout=settings.SSO_TIMEOUT, verify=settings.SSO_TLS_VERIFY
            ) as client:
                response = await client.post(settings.SSO_API_URL, headers=headers, json=api_request)
                elapsed_ms = (time.perf_counter() - started_at) * 1000
                if response.status_code != 200:
                    logger.error(
                        "SSO 服务响应异常: userName=%s http=%s elapsed=%.0fms body=%s",
                        username, response.status_code, elapsed_ms, (response.text or '')[:500],
                    )
                    return {"status": "fail", "message": f"SSO 服务响应异常: {response.status_code}"}

                resp_data = response.json()
                biz_code = resp_data.get('code')
                logger.info(
                    "SSO 认证响应: userName=%s loginType=%s http=%s code=%s data=%s msg=%s elapsed=%.0fms",
                    username, effective_login_type, response.status_code, biz_code,
                    resp_data.get('data'), resp_data.get('msg'), elapsed_ms,
                )
                # 参数错误（缺 loginType、userName 为空…）也是 HTTP 200，只是业务 code=500
                # 且 msg 可读。不先识别它，就会落进下面的「用户名或密码错误」，把配置问题
                # 伪装成口令问题——这正是之前不传 loginType 时现场看到的现象。
                if biz_code is not None and biz_code != 200:
                    # 对外只给中性文案（别把 loginType 这类协议细节甩到登录页），
                    # 真实原因进日志给运维。
                    logger.error(
                        "SSO 参数校验未通过（协议/配置问题，非口令错）: userName=%s loginType=%s code=%s msg=%s",
                        username, effective_login_type, biz_code, resp_data.get('msg'),
                    )
                    return {
                        "status": "fail",
                        "message": "登录服务暂时不可用（SSO 请求参数未通过校验），请联系管理员",
                    }
                if not resp_data.get('data'):
                    # 服务端刻意不区分「口令错 / 账号不存在 / 本地无密码 / 已锁定」，
                    # 日志里把可能原因列全，避免运维照着单一假设排查。
                    logger.warning(
                        "SSO 认证被拒绝: userName=%s loginType=%s（口令错/账号不存在/该方式下无凭据/已锁定，"
                        "服务端不返回具体原因）",
                        username, effective_login_type,
                    )
                    return {"status": "fail", "message": "SSO 认证失败: 用户名或密码错误"}
        except httpx.RequestError as e:
            logger.error(
                "连接 SSO 服务失败: userName=%s url=%s error=%r", username, settings.SSO_API_URL, e
            )
            return {"status": "fail", "message": f"连接 SSO 服务失败: {str(e)}"}
        except Exception:
            # 内部异常细节只进日志（带堆栈），不回给登录页。
            logger.exception(
                "SSO 认证过程异常: userName=%s url=%s", username, settings.SSO_API_URL
            )
            return {"status": "fail", "message": "SSO 认证过程发生错误，请联系管理员"}

        # 2. 认证通过后，查询本地数据库映射权限
        session, is_local = await AuthService._get_session(db)
        try:
            result = await session.execute(select(User).where(User.user_name == username))
            user = result.scalar_one_or_none()

            if not user:
                # 「SSO 说对、平台说没有」是最常见的现场问题，日志里单独标出来，
                # 免得和口令错误混在一个登录失败里。
                logger.warning(
                    "SSO 认证通过但平台未开通该账号: userName=%s（需管理员创建用户）", username
                )
                return {"status": "error_not_found", "message": "请联系管理员开通系统权限"}

            if user.status != 1:
                logger.warning(
                    "SSO 认证通过但本地账号不可用: userName=%s user_id=%s status=%s",
                    username, user.id, user.status,
                )
                return {"status": "error_disabled", "message": "账户已被禁用"}

            logger.info(
                "SSO 登录成功: userName=%s user_id=%s role=%s loginType=%s",
                username, user.id, user.role, effective_login_type,
            )

            return {
                "status": "success",
                "user": {
                     "user_id": str(user.id),
                     "user_name": user.user_name,
                     "real_name": user.real_name or user.user_name,
                     "email": user.email or "",
                     "role": user.role,
                     "dept_code": user.dept_code or "",
                     "org_path": user.org_path or "",
                     "extra_data": user.extra_data or "",
                     "created_at": user.created_at.strftime("%Y-%m-%d %H:%M:%S") if user.created_at else None,
                     "remark": user.remark or "",
                     "two_factor_enabled": bool(user.two_factor_enabled)
                }
            }
        finally:
            if is_local:
                await session.close()

    # ---------------- LDAP / AD 目录认证 ----------------

    @staticmethod
    async def authenticate_ldap_user(
        username: str,
        password: str,
        db: Optional[AsyncSession] = None,
    ) -> dict:
        """目录认证（只读：不建号、不改资料、不改来源）。

        返回结构与 authenticate_sso_user 一致，端点层可共用后续的会话/2FA/权限处理。
        status 取值：success / fail / error_not_found / error_disabled /
        error_disabled_in_dir / protected_account / service_unavailable / login_disabled。
        """
        from app.services.ldap_config import load_ldap_config
        from app.services.ldap_service import LdapError, LdapService, map_user_fields

        cfg = await load_ldap_config()
        if not cfg.enabled:
            return {"status": "login_disabled", "message": "LDAP 登录已关闭", "reason": "login_disabled"}

        login = (username or "").strip().lower()
        if cfg.is_protected(login):
            logger.warning("LDAP 登录命中保护账号，已拒绝: %s", login)
            return {
                "status": "protected_account",
                "message": "该账号不支持目录登录，请使用本地账号登录",
                "reason": "protected_account",
            }

        try:
            ldap_user = await LdapService.authenticate(cfg, login, password)
        except LdapError as exc:
            logger.info(
                "LDAP 认证失败: user=%s reason=%s detail=%s", login, exc.reason, exc.detail
            )
            mapping = {
                "bad_credential": ("fail", "用户名或密码错误"),
                "account_disabled_in_dir": ("error_disabled_in_dir", "该账号已在企业目录中停用，请联系 IT"),
                "protected_account": ("protected_account", "该账号不支持目录登录，请使用本地账号登录"),
                "dir_unreachable": ("service_unavailable", "登录服务暂时不可用，请稍后重试或联系管理员"),
                "bad_config": ("service_unavailable", "登录服务配置有误，请联系管理员"),
                "filter_ambiguous": ("service_unavailable", "登录服务暂时不可用，请联系管理员"),
            }
            status, message = mapping.get(exc.reason, ("fail", "用户名或密码错误"))
            return {"status": status, "message": message, "reason": exc.reason}

        fields = map_user_fields(cfg, ldap_user)
        # 保护账号必须**在映射之后再判一次**：ldap_attr_map.user_name 是可配置的，
        # 若把它配成 mail/employeeID，有人目录里的 mail 恰好是 admin 时，
        # 光看输入名（zhangsan）是拦不住的，映射后才暴露成平台超管登录名。
        if fields["user_name"] and cfg.is_protected(fields["user_name"]):
            logger.warning(
                "LDAP 映射后命中保护账号，已拒绝: input=%s mapped=%s", login, fields["user_name"]
            )
            return {
                "status": "protected_account",
                "message": "该账号不支持目录登录，请使用本地账号登录",
                "reason": "protected_account",
            }
        if not fields["user_name"]:
            # 映射取不到登录名时不能继续 —— 否则会建出一个空账号
            logger.error(
                "LDAP 用户映射后登录名为空，检查 ldap_attr_map.user_name: dn=%s", ldap_user.dn
            )
            return {"status": "fail", "message": "用户名或密码错误", "reason": "bad_credential"}

        session, is_local = await AuthService._get_session(db)
        try:
            result = await session.execute(
                select(User).where(func.lower(User.user_name) == fields["user_name"])
            )
            user = result.scalar_one_or_none()

            # 登录是**只读**的：这里不建号、不改资料、不改来源。
            # 账号的创建与更新全部由「同步 LDAP 用户」负责 —— 两条链路分开后，
            # 登录只回答「这个人能不能进」，不再顺带产生任何数据变更。
            if user is None:
                logger.warning(
                    "LDAP 认证通过但平台未开通账号: %s（账号需由同步创建）",
                    fields["user_name"],
                )
                return {
                    "status": "error_not_found",
                    "message": "目录认证通过，但平台未开通该账号，请联系管理员同步开通",
                    "reason": "not_provisioned",
                }

            if user.status == USER_STATUS_PENDING_REVIEW:
                # 同步建号时若初始状态选「待审核」，登录要明确告诉他在等审核，
                # 而不是含糊地说「已被禁用」（那会让人以为被拒了）。
                logger.info("LDAP 认证通过但账号待审核: user=%s", user.user_name)
                return {
                    "status": "pending_review",
                    "message": "账号正在审核中，请等待管理员审核通过后再登录",
                    "reason": "pending_review",
                }

            if user.status != USER_STATUS_ENABLED:
                # 不复活：平台侧禁用优先于目录侧启用
                logger.warning(
                    "LDAP 认证通过但本地账号不可用: user=%s status=%s",
                    user.user_name, user.status,
                )
                return {
                    "status": "error_disabled",
                    "message": "账户已被禁用，请联系管理员",
                    "reason": "account_disabled",
                }

            logger.info(
                "LDAP 登录成功: user_name=%s user_id=%s role=%s source=%s",
                user.user_name, user.id, user.role, user.auth_source,
            )
            return {
                "status": "success",
                "user": {
                    "user_id": str(user.id),
                    "user_name": user.user_name,
                    "real_name": user.real_name or user.user_name,
                    "email": user.email or "",
                    "role": user.role,
                    "auth_source": user.auth_source,
                    "dept_code": user.dept_code or "",
                    "org_path": user.org_path or "",
                    "extra_data": user.extra_data or "",
                    "created_at": user.created_at.strftime("%Y-%m-%d %H:%M:%S") if user.created_at else None,
                    "remark": user.remark or "",
                    "two_factor_enabled": bool(user.two_factor_enabled),
                },
            }
        finally:
            if is_local:
                await session.close()

    @staticmethod
    async def _create_ldap_user(session: AsyncSession, cfg, fields: dict) -> User:
        """目录账号建号。**只由同步链路调用**，登录不建号。

        复用 generate_api_key：API Key 分发、状态、扩展字段一次提交。
        初始状态取 `ldap_initial_status`（enabled / pending），
        默认业务角色取 `ldap_default_business_roles`。
        """
        import json as _json

        email = None
        if fields.get("email"):
            try:
                candidate = AuthService.normalize_email(fields["email"], strict=False)
            except Exception:  # noqa: BLE001 - 邮箱格式问题不该阻断登录
                candidate = None
            if candidate and await AuthService.is_user_email_taken(candidate, db=session):
                # AD 里共享邮箱很常见，不能被唯一约束把整条登录打死
                logger.warning(
                    "LDAP 同步建号邮箱冲突，已置空: user=%s email=%s",
                    fields["user_name"], candidate,
                )
                email = None
            else:
                email = candidate

        status = (
            USER_STATUS_ENABLED
            if cfg.initial_status != "pending"
            else USER_STATUS_PENDING_REVIEW
        )

        try:
            await AuthService.generate_api_key(
                user_name=fields["user_name"],
                role="user",                       # 系统身份固定普通用户，权限由业务角色兑现
                real_name=fields["real_name"],
                remark=fields["remark"],
                extra_data=(
                    _json.dumps(fields["extra_data"], ensure_ascii=False)
                    if fields.get("extra_data")
                    else None
                ),
                status=status,
                email=email,
                business_role_ids=cfg.default_business_roles or None,
                auth_source=AUTH_SOURCE_LDAP,
                db=session,
            )
        except IntegrityError:
            # 手动同步与定时同步可能同时建同一个人：回滚后按「已存在」继续，
            # 不让并发变成 500。
            await session.rollback()
            logger.info("LDAP 同步建号撞并发，按已存在处理: user=%s", fields["user_name"])

        result = await session.execute(
            select(User).where(func.lower(User.user_name) == fields["user_name"])
        )
        created = result.scalar_one_or_none()
        if created is None:
            # 极端情况：并发方刚 rollback 掉了自己的建号
            raise RuntimeError(f"同步建号后查不到账号: {fields['user_name']}")
        return created

    @staticmethod
    async def get_user_2fa_status(user_id: int, db: Optional[AsyncSession] = None) -> bool:
        """获取用户 2FA 启用状态"""
        session, is_local = await AuthService._get_session(db)
        try:
            user = await session.get(User, user_id)
            return bool(user.two_factor_enabled) if user else False
        finally:
            if is_local:
                await session.close()

    @staticmethod
    async def get_user_2fa_secret(user_id: int, db: Optional[AsyncSession] = None) -> Optional[str]:
        """获取用户解密后的 2FA TOTP 密钥"""
        session, is_local = await AuthService._get_session(db)
        try:
            user = await session.get(User, user_id)
            if not user or not user.two_factor_secret:
                return None
            try:
                manager = get_api_key_manager()
                return manager.decrypt_api_key(user.two_factor_secret)
            except Exception:
                # 兼容未加密保存的 Base32 明文
                return user.two_factor_secret
        finally:
            if is_local:
                await session.close()

    @staticmethod
    async def enable_user_2fa(user_id: int, secret: str, db: Optional[AsyncSession] = None) -> bool:
        """正式启用 2FA 并加密存储密钥"""
        session, is_local = await AuthService._get_session(db)
        try:
            manager = get_api_key_manager()
            encrypted_secret = manager.encrypt_api_key(secret)
            stmt = (
                update(User)
                .where(User.id == user_id)
                .values(two_factor_enabled=True, two_factor_secret=encrypted_secret)
            )
            await session.execute(stmt)
            await session.commit()
            return True
        except Exception:
            await session.rollback()
            raise
        finally:
            if is_local:
                await session.close()

    @staticmethod
    async def disable_user_2fa(user_id: int, db: Optional[AsyncSession] = None) -> bool:
        """关闭 2FA 并清除密钥"""
        session, is_local = await AuthService._get_session(db)
        try:
            stmt = (
                update(User)
                .where(User.id == user_id)
                .values(two_factor_enabled=False, two_factor_secret=None)
            )
            await session.execute(stmt)
            await session.commit()
            return True
        except Exception:
            await session.rollback()
            raise
        finally:
            if is_local:
                await session.close()

    @staticmethod
    async def create_2fa_setup_cache(user_id: int, secret: str, ttl: int = 600) -> None:
        """在 Redis 中暂存待激活绑定的 2FA 密钥（10分钟）"""
        redis = await get_redis()
        if redis:
            await redis.setex(f"auth:2fa_setup:{user_id}", ttl, secret)

    @staticmethod
    async def get_2fa_setup_cache(user_id: int) -> Optional[str]:
        """获取待绑定的 2FA 密钥"""
        redis = await get_redis()
        if not redis:
            return None
        val = await redis.get(f"auth:2fa_setup:{user_id}")
        return val.decode("utf-8") if isinstance(val, bytes) else val

    @staticmethod
    async def clear_2fa_setup_cache(user_id: int) -> None:
        """清理待绑定的 2FA 密钥"""
        redis = await get_redis()
        if redis:
            await redis.delete(f"auth:2fa_setup:{user_id}")

    @staticmethod
    async def create_2fa_pending_token(user_id: int, ttl: int = 300) -> str:
        """创建两阶段登录中待二次验证的临时票据（5分钟）"""
        token = secrets.token_urlsafe(32)
        redis = await get_redis()
        if redis:
            key = f"auth:2fa_pending:{token}"
            await redis.hset(key, mapping={"user_id": str(user_id), "attempts": "0"})
            await redis.expire(key, ttl)
        return token

    @staticmethod
    async def peek_2fa_pending_username(token: str, db: Optional[AsyncSession] = None) -> str:
        """只读查看 2FA 票据对应的登录名，用于**失败**时的审计。

        不校验动态码、不消费票据。票据里本来就存了 user_id，失败时用固定占位名
        会让这条记录脱离真实用户，事后按用户名查登录轨迹就断了。
        """
        redis = await get_redis()
        if not redis or not token:
            return ""
        try:
            data = await redis.hgetall(f"auth:2fa_pending:{token}")
        except Exception:  # noqa: BLE001 - 审计失败不影响登录主流程
            return ""
        if not data:
            return ""
        raw = data.get(b"user_id") or data.get("user_id")
        if not raw:
            return ""
        try:
            user_id = int(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
        except (TypeError, ValueError):
            return ""
        session, _ = await AuthService._get_session(db)
        user = await session.get(User, user_id)
        return (user.user_name or "")[:64] if user else ""

    async def verify_and_consume_2fa_pending_token(token: str, code: str, db: Optional[AsyncSession] = None) -> Optional[Dict]:
        """
        验证 2FA 临时票据和动态验证码，成功则返回完整的 user 字典并销毁 pending 状态
        """
        from app.services.totp_service import TotpService
        redis = await get_redis()
        if not redis:
            return None
        
        key = f"auth:2fa_pending:{token}"
        data = await redis.hgetall(key)
        if not data:
            return None
        
        # Redis 获取到的字段可能是 bytes 或 str
        user_id_val = data.get(b"user_id") or data.get("user_id")
        attempts_val = data.get(b"attempts") or data.get("attempts") or "0"
        if not user_id_val:
            return None
            
        user_id_str = user_id_val.decode("utf-8") if isinstance(user_id_val, bytes) else str(user_id_val)
        attempts = int(attempts_val.decode("utf-8") if isinstance(attempts_val, bytes) else attempts_val)
        
        if attempts >= 5:
            await redis.delete(key)
            return None

        user_id = int(user_id_str)
        secret = await AuthService.get_user_2fa_secret(user_id, db=db)
        if not secret:
            await redis.delete(key)
            return None
        
        if not TotpService.verify_code(secret, code):
            # 失败次数累加
            await redis.hset(key, "attempts", str(attempts + 1))
            return None
        
        # 验证成功，删除票据
        await redis.delete(key)

        # 获取当前用户数据
        session, is_local = await AuthService._get_session(db)
        try:
            user = await session.get(User, user_id)
            if not user or user.status != 1:
                return None
            return {
                "user_id": str(user.id),
                "user_name": user.user_name,
                "real_name": user.real_name or user.user_name,
                "email": user.email or "",
                "role": user.role,
                "dept_code": user.dept_code or "",
                "org_path": user.org_path or "",
                "extra_data": user.extra_data or "",
                "created_at": user.created_at.strftime("%Y-%m-%d %H:%M:%S") if user.created_at else None,
                "remark": user.remark or "",
                "two_factor_enabled": bool(user.two_factor_enabled)
            }
        finally:
            if is_local:
                await session.close()

    @staticmethod
    async def record_user_login(user_id: int, db: Optional[AsyncSession] = None) -> None:
        """
        记录用户登录时间
        """
        session, is_local = await AuthService._get_session(db)
        try:
            user = await session.get(User, user_id)
            if user:
                user.last_login_at = datetime.now()
                await session.commit()
        except Exception as e:
            logger.warning(f"Failed to record last_login_at for user {user_id}: {e}")
            try:
                await session.rollback()
            except Exception:
                pass
        finally:
            if is_local:
                await session.close()