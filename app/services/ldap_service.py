"""LDAP / AD 目录访问。

ldap3 是**同步库**，所有调用都必须包在 asyncio.to_thread 里 —— 直接在事件循环里跑，
目录一慢就会把所有请求一起卡住（与 app/services/sso_user.py 同样的坑）。

认证走两段 bind：
  1. 服务账号 bind → 在 base_dn 子树下检索出目标用户的 DN
  2. 用该 DN + 用户自己的密码**新建连接**再 bind

第 2 步必须新建连接：复用第 1 步的 service 连接会把服务账号的认证状态覆盖掉，
后续请求行为不可预测。
"""

from __future__ import annotations

import asyncio
import logging
import ssl
from dataclasses import dataclass
import re
from typing import Any, Dict, List, Optional, Tuple

from ldap3 import NONE, SUBTREE, Connection, Server, Tls
from ldap3.core.exceptions import (
    LDAPException,
    LDAPSessionTerminatedByServerError,
    LDAPSocketOpenError,
)
from ldap3.core.results import (
    RESULT_ADMIN_LIMIT_EXCEEDED,
    RESULT_REFERRAL,
    RESULT_SIZE_LIMIT_EXCEEDED,
    RESULT_SUCCESS,
    RESULT_TIME_LIMIT_EXCEEDED,
)
from ldap3.utils.conv import escape_filter_chars

from app.services.ldap_config import LdapConfig

logger = logging.getLogger(__name__)

#: userAccountControl 的「账号已停用」位
_UAC_ACCOUNTDISABLE = 0x0002

#: 常用属性。列出来是为了让 AD 只返回这些，避免把整个对象拖回来。
_PROBE_ATTRS = [
    "sAMAccountName",
    "userPrincipalName",
    "cn",
    "displayName",
    "mail",
    "telephoneNumber",
    "mobile",
    "title",
    "department",
    "employeeID",
    "distinguishedName",
    "userAccountControl",
]

#: LDAP 分页控制 OID（AD 单次默认最多返回 1000 条）
_PAGED_CONTROL_OID = "1.2.840.113556.1.4.319"

#: 目录列表单次拉取上限。同步、目录预览与存量归位共用这一口径；
#: 调用方靠「返回条数 >= 该值」判断目录可能被截断。
LIST_USERS_LIMIT = 5000


class LdapError(Exception):
    """带 reason 码的目录异常。

    reason 取值见设计文档 §9：bad_credential / not_provisioned / account_disabled /
    account_disabled_in_dir / dir_unreachable / bad_config / filter_ambiguous /
    protected_account / login_disabled；另有检索被目录截断时的 dir_truncated。
    """

    def __init__(self, reason: str, message: str = "", *, detail: str = ""):
        super().__init__(message or reason)
        self.reason = reason
        self.detail = detail


def escape_filter_value(raw: str) -> str:
    """RFC4515 转义。用户输入直接进 filter 会被 `*` / `)(` 把结构改掉。"""
    return escape_filter_chars(raw or "")


@dataclass
class LdapUser:
    dn: str
    attributes: Dict[str, Any]

    def first(self, attr: str) -> str:
        if not attr:
            return ""
        value = self.attributes.get(attr)
        if isinstance(value, (list, tuple)):
            value = value[0] if value else ""
        return "" if value is None else str(value)

    def values(self, attr: str) -> List[str]:
        """该属性的全部取值（多值属性如 memberOf 会返回多项）。"""
        if not attr:
            return []
        value = self.attributes.get(attr)
        if value is None:
            return []
        items = value if isinstance(value, (list, tuple)) else [value]
        return [str(v) for v in items if v is not None and str(v).strip()]

    def is_disabled(self) -> bool:
        raw = self.first("userAccountControl")
        try:
            return bool(int(raw) & _UAC_ACCOUNTDISABLE)
        except (TypeError, ValueError):
            return False


def _build_tls(cfg: LdapConfig) -> Tls:
    validate = ssl.CERT_REQUIRED if cfg.tls_verify else ssl.CERT_NONE
    return Tls(validate=validate)


def _open_connection(
    cfg: LdapConfig,
    *,
    user: Optional[str],
    password: Optional[str],
    service_account: bool = False,
) -> Connection:
    """同步建立并 bind 一个连接；异常统一翻译成 LdapError。

    `service_account=True` 时 bind 失败归为 `bad_config`：那是**配置**问题
    （连接账号写错 / 服务账号在 AD 里过期或被停用），不是"这个用户口令错"。

    为什么必须区分：`bad_credential` 会被端点计入该登录名的失败锁定，
    服务账号配错时每个真实用户输对密码也会被判口令错 → 全员登录不可用
    且被临时锁定，日志里还只写"用户名或密码错误"，排查方向被彻底带偏。
    """
    try:
        host, port, use_ssl = cfg.parse_server()
    except ValueError as exc:
        raise LdapError("bad_config", str(exc)) from exc

    server = Server(
        host,
        port=port,
        use_ssl=use_ssl,
        tls=_build_tls(cfg) if use_ssl else None,
        get_info=NONE,
        connect_timeout=cfg.timeout,
    )
    conn = Connection(
        server,
        user=user,
        password=password,
        auto_bind=False,
        receive_timeout=cfg.timeout,
        raise_exceptions=False,
    )
    try:
        ok = conn.bind()
    except LDAPSocketOpenError as exc:
        raise LdapError("dir_unreachable", "目录服务不可达", detail=str(exc)) from exc
    except LDAPSessionTerminatedByServerError as exc:
        # 服务端在 bind 阶段直接断连：绝大多数是**网络/端口**问题
        # （典型场景：Docker 把 389 映射到了容器内没在监听的端口，
        #  proxy 先接受 TCP 握手再断开）。归 bad_config 会把人往
        # 「绑定账号写错了」的方向带，实际跟凭据无关。
        raise LdapError(
            "dir_unreachable",
            "目录服务在绑定阶段主动断开了连接（请检查端口映射与地址是否指向真正的 LDAP 服务）",
            detail=str(exc),
        ) from exc
    except LDAPException as exc:
        raise LdapError("bad_config", "目录绑定异常", detail=str(exc)) from exc

    if not ok:
        result = conn.result or {}
        desc = result.get("description") or ""
        message = result.get("message") or ""
        try:
            conn.unbind()
        except Exception:  # noqa: BLE001
            pass
        detail = f"{desc} {message}".strip()
        if service_account:
            raise LdapError(
                "bad_config", "连接账号绑定失败（请检查连接账号 DN 与密码）", detail=detail
            )
        raise LdapError("bad_credential", "绑定失败", detail=detail)
    return conn


def _safe_unbind(conn: Optional[Connection]) -> None:
    if conn is None:
        return
    try:
        conn.unbind()
    except Exception:  # noqa: BLE001
        pass


#: 探测用的**宽范围**：列出「可能是人」的对象，跨 AD 与 OpenLDAP 通用。
#:
#: 不能沿用 `_scope_filter(cfg)`：向导/属性探测的用途正是「帮管理员把范围定下来」，
#: 而当前配置的过滤器可能还是 AD 专用（objectCategory=person），在 OpenLDAP 上
#: 匹配 0 条 —— 那就什么都探不到，向导第一步就空了（鸡生蛋）。
PROBE_SCOPE = (
    "(|(objectClass=inetOrgPerson)(objectClass=user)(objectClass=person)(objectClass=posixAccount))"
)

#: 目录里「哪些对象算用户」的兜底条件。只在没配 user_filter 时使用。
DEFAULT_USER_SCOPE = "(&(objectClass=user)(objectCategory=person))"


def _is_wellformed_filter(pattern: str) -> bool:
    """粗判过滤器的结构完整性：括号配平，且不允许 `(&)` / `(|)` / `(!)` 这种空组。

    剥掉 `{login}` 子句后可能出现 `(&(objectClass=user)(|))` ——
    ldap3 会直接抛 LDAPInvalidFilterError，让预览/同步/探测全部 503，
    而登录那条路用的是完整过滤器、完全正常，排查时极难对上。
    """
    depth = 0
    for ch in pattern:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return False
    if depth != 0 or not pattern.startswith("("):
        return False
    for empty in ("(&)", "(|)", "(!)"):
        if empty in pattern:
            return False
    return True


def _strip_login_clause(pattern: str) -> str:
    """去掉过滤器里「定位某一个人」的那个子句，只留范围条件。

    例：(&(objectClass=user)(sAMAccountName={login}))
        → (&(objectClass=user))

    找不到可剥离的子句时返回空串，由调用方回退默认范围。
    """
    idx = pattern.find("{login}")
    if idx == -1:
        return pattern

    # 向左找这个子句的起始括号（跳过已被转义的内容不必要 —— {login} 里不会有括号）
    depth = 0
    start = -1
    for i in range(idx, -1, -1):
        ch = pattern[i]
        if ch == ")":
            depth += 1
        elif ch == "(":
            if depth == 0:
                start = i
                break
            depth -= 1
    if start == -1:
        return ""

    # 向右找配对的结束括号
    depth = 0
    end = -1
    for i in range(start, len(pattern)):
        ch = pattern[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                end = i
                break
    if end == -1:
        return ""

    rest = (pattern[:start] + pattern[end + 1 :]).strip()
    # 移除后不能剩下空的 (&) / (|) 或裸括号组
    stripped = rest.replace("&", "").replace("|", "").replace("(", "").replace(")", "").strip()
    if not stripped:
        return ""
    return rest if rest.startswith("(") else f"(&{rest})"


def _scope_filter(cfg: LdapConfig) -> str:
    """「这个目录里有哪些人」的范围条件 —— 预览、计数、同步、探测共用一份。

    登录用的是 `_build_user_filter(cfg, login)`（范围 + 定位某个人）。
    两边必须是同一套范围，否则会出现「预览显示 237 人，但只有研发部能登录」这种
    对不上的情况 —— 而那正是管理员用来验证过滤器的地方。
    """
    pattern = (cfg.user_filter or "").strip()
    if not pattern:
        return DEFAULT_USER_SCOPE

    scope = pattern
    # 多处 {login}（如「登录名或 UPN 都能登」的写法）要剥干净：
    # 只剥一处会残留字面量 {login}，ldap3 能解析但匹配 0 条 ——
    # 表现为「登录正常、预览/同步恒 0 人」，最难查。
    for _ in range(10):
        if "{login}" not in scope:
            break
        scope = _strip_login_clause(scope)
        if not scope:
            break

    scope = scope or ""
    if "{login}" in scope:
        logger.warning("LDAP 范围条件仍残留 {login}，已回退默认范围: %s", scope)
        scope = ""
    if scope and not _is_wellformed_filter(scope):
        logger.warning("LDAP 范围条件语法不完整，已回退默认范围: %s", scope)
        scope = ""
    scope = scope or DEFAULT_USER_SCOPE

    # 护栏：AD 里「计算机账户」的 objectClass 同样含 user，只写 (objectClass=user)
    # 会把机器账户当成用户同步进来。这里不擅自改写配置（OpenLDAP 没有 objectCategory），
    # 只提醒管理员把条件补全。
    lowered = scope.lower()
    if "objectcategory" not in lowered and "inetorgperson" not in lowered and "uid=" not in lowered:
        logger.warning(
            "LDAP 范围条件可能包含计算机账户（建议加 objectCategory=person）: %s", scope
        )
    return scope


def _build_user_filter(cfg: LdapConfig, login: str) -> str:
    pattern = (cfg.user_filter or "").strip() or "(sAMAccountName={login})"
    escaped = escape_filter_value(login)
    if "{login}" in pattern:
        return pattern.replace("{login}", escaped)
    # 过滤器里没写占位符时自动补一条，避免「配漏了就搜出全表」。
    # 若 pattern 本身是 (&...) 形式，先展开一层再拼，免得出现 (&(&(x))(y)) 这种难看但等价的东西。
    if pattern.startswith("(&") and pattern.endswith(")"):
        return f"(&{pattern[2:-1]}({cfg.search_attr()}={escaped}))"
    return f"(&{pattern}({cfg.search_attr()}={escaped}))"


def _search_attrs(cfg: LdapConfig) -> List[str]:
    """检索要请求的属性：固定清单 ∪ attr_map 实际引用的。

    下拉里能选到的属性必须在检索请求里出现，否则取回来是空值且不报错 ——
    登录会恒报「用户名或密码错误」、同步会把每人记成 empty_user_name，
    而配置页看不出任何异常。
    """
    attrs = list(_PROBE_ATTRS)
    for name in cfg.mapped_attrs():
        if name and name not in attrs:
            attrs.append(name)
    return attrs


def _search_one(cfg: LdapConfig, conn: Connection, login: str) -> Optional[LdapUser]:
    user_filter = _build_user_filter(cfg, login)
    try:
        ok = conn.search(
            search_base=cfg.base_dn,
            search_filter=user_filter,
            search_scope=SUBTREE,
            attributes=_search_attrs(cfg),
            size_limit=2,
            time_limit=cfg.timeout,
        )
    except LDAPException as exc:
        raise LdapError("bad_config", "目录检索异常", detail=str(exc)) from exc

    if not ok or not conn.entries:
        return None
    if len(conn.entries) > 1:
        # 过滤器写宽了（例如同一个 mail 挂在两个账号上）—— 宁可报错也不猜
        raise LdapError(
            "filter_ambiguous", "检索到多个同名账号", detail=f"filter={user_filter}"
        )
    entry = conn.entries[0]
    return LdapUser(dn=entry.entry_dn, attributes=dict(entry.entry_attributes_as_dict))


def _paged_search(
    cfg: LdapConfig,
    conn: Connection,
    search_filter: str,
    attributes: List[str],
    limit: int,
) -> Tuple[List[LdapUser], bool]:
    """分页检索，绕开 AD 默认 1000 条上限。

    返回 (用户列表, has_more)：has_more=True 表示达到 limit 提前返回时
    服务端还有下一页（cookie 未空），即结果被截断；正常翻到目录末尾时为
    False（即使条数刚好等于 limit）。

    除了翻页本身，这里还守着这些边界：
      - 每次 search 后检查结果码：非 0 不能当成「目录到头了」，否则服务端
        报权限不足 / sizeLimitExceeded 时会静默返回空列表或前几页；result
        缺失也视为失败；
      - sizeLimitExceeded / timeLimitExceeded / adminLimitExceeded 归为
        `dir_truncated`：目录服务端分页控制没生效（或单页/总数限制小于 500）
        时，客户端只能拿到被截断的结果，必须显式告诉管理员，而不是让人以为
        「目录里就这么多人」；
      - referral 显式报错：分页查询不能跨 referral，若静默丢弃 referral 里的
        用户，表现就是「同步成功但少了一批人」；
      - 达到调用方 limit 提前返回时，发一个 size=0 + 当前 cookie 的请求终止
        服务端分页上下文，避免它悬空到超时。

    另外，分页查询期间临时关闭 auto_referrals：ldap3 官方分页实现也这么做，
    因为跨 referral 无法正确维护分页 cookie。
    """
    out: List[LdapUser] = []
    cookie = None
    has_auto_referrals = hasattr(conn, "auto_referrals")
    previous_auto_referrals = conn.auto_referrals if has_auto_referrals else None
    if has_auto_referrals:
        conn.auto_referrals = False
    try:
        while True:
            try:
                conn.search(
                    search_base=cfg.base_dn,
                    search_filter=search_filter,
                    search_scope=SUBTREE,
                    attributes=attributes,
                    paged_size=500,
                    paged_cookie=cookie,
                    time_limit=cfg.timeout,
                )
            except LDAPException as exc:
                raise LdapError("bad_config", "目录检索异常", detail=str(exc)) from exc

            result = conn.result or {}
            code = result.get("result")
            description = str(result.get("description") or "")
            if code is None:
                raise LdapError(
                    "bad_config",
                    "目录检索没有返回结果",
                    detail=str(getattr(conn, "last_error", "") or "缺少 result 状态码"),
                )

            referrals = result.get("referrals") or []
            if code == RESULT_REFERRAL or referrals:
                raise LdapError(
                    "bad_config",
                    "目录检索返回 referral（跨域）",
                    detail=(
                        f"{description or 'referral'}（result={code}）：分页检索不跟随 "
                        "referral，当前根 DN 可能覆盖多个域；请把根 DN 收缩到单个域 OU 后重试"
                        + (f"；referral={referrals}" if referrals else "")
                    ),
                )

            if code in (
                RESULT_SIZE_LIMIT_EXCEEDED,
                RESULT_TIME_LIMIT_EXCEEDED,
                RESULT_ADMIN_LIMIT_EXCEEDED,
            ):
                raise LdapError(
                    "dir_truncated",
                    "目录检索被服务端截断",
                    detail=(
                        f"{description or 'sizeLimitExceeded'}（result={code}），"
                        f"已完整取回 {len(out)} 条、当前页 {len(conn.entries)} 条未采用"
                        f"（请求上限 {limit}）。"
                        "通常是目录服务端分页控制未生效或单页/总数限制小于 500，"
                        "请检查目录服务端配置，或缩小用户过滤器 / 根 DN"
                    ),
                )

            if code != RESULT_SUCCESS:
                raise LdapError(
                    "bad_config",
                    "目录检索失败",
                    detail=f"result={code} {description}".strip(),
                )

            next_cookie = (
                (result.get("controls") or {})
                .get(_PAGED_CONTROL_OID, {})
                .get("value", {})
                .get("cookie")
            )
            for entry in conn.entries:
                out.append(
                    LdapUser(dn=entry.entry_dn, attributes=dict(entry.entry_attributes_as_dict))
                )
                if len(out) >= limit:
                    has_more = bool(next_cookie)
                    if has_more:
                        _abandon_paging(cfg, conn, search_filter, attributes, next_cookie)
                    return out, has_more

            if not next_cookie:
                return out, False
            cookie = next_cookie
    finally:
        if has_auto_referrals:
            conn.auto_referrals = previous_auto_referrals


def _abandon_paging(
    cfg: LdapConfig,
    conn: Connection,
    search_filter: str,
    attributes: List[str],
    cookie: Any,
) -> None:
    """提前结束分页：按 RFC2696 发 size=0 + 当前 cookie，释放服务端上下文。

    尽力而为：失败不影响已经拿到的数据，也不该把正常同步变成报错。
    """
    if not cookie:
        return
    try:
        conn.search(
            search_base=cfg.base_dn,
            search_filter=search_filter,
            search_scope=SUBTREE,
            attributes=attributes,
            paged_size=0,
            paged_cookie=cookie,
            time_limit=cfg.timeout,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("终止 LDAP 分页失败（忽略）: %s", exc)


class LdapService:
    # ------------------------------------------------------------------ 认证

    @staticmethod
    async def authenticate(cfg: LdapConfig, login: str, password: str) -> LdapUser:
        """完整认证。成功返回目录用户，失败抛 LdapError。"""
        login = (login or "").strip()

        # 1) 空账号/空密码死拦：LDAP 会把空密码当匿名绑定并返回成功
        if not login or not password:
            raise LdapError("bad_credential", "用户名或密码为空")

        # 2) 保护账号在发起任何连接之前拦掉
        if cfg.is_protected(login):
            raise LdapError("protected_account", "保护账号不允许目录登录")

        missing = cfg.missing_required()
        if missing:
            raise LdapError("bad_config", "LDAP 配置不完整", detail=",".join(missing))

        # 3) 服务账号 bind + 检索
        user = await asyncio.to_thread(LdapService._bind_and_search, cfg, login)
        if user is None:
            raise LdapError("bad_credential", "用户名或密码错误")
        if cfg.only_enabled_accounts and user.is_disabled():
            raise LdapError("account_disabled_in_dir", "目录中该账号已停用")

        # 4) 用用户自己的 DN 重新 bind（新建连接）
        await asyncio.to_thread(LdapService._verify_password, cfg, user.dn, password)
        return user

    @staticmethod
    def _bind_and_search(cfg: LdapConfig, login: str) -> Optional[LdapUser]:
        conn = _open_connection(
            cfg, user=cfg.bind_dn, password=cfg.bind_password, service_account=True
        )
        try:
            return _search_one(cfg, conn, login)
        finally:
            _safe_unbind(conn)

    @staticmethod
    def _verify_password(cfg: LdapConfig, user_dn: str, password: str) -> None:
        # 这里才是「用户口令错」，失败归 bad_credential
        conn = _open_connection(cfg, user=user_dn, password=password)
        _safe_unbind(conn)

    # ------------------------------------------------- 测试连接 / 属性探测

    @staticmethod
    async def test_connection(cfg: LdapConfig) -> Dict[str, Any]:
        """分步回报，便于定位是地址 / TLS / bind / 检索 哪一步坏了。"""
        return await asyncio.to_thread(LdapService._test_connection, cfg)

    @staticmethod
    def _test_connection(cfg: LdapConfig) -> Dict[str, Any]:
        steps: List[Dict[str, Any]] = []

        def mark(step: str, ok: bool, detail: str = "") -> None:
            steps.append({"step": step, "ok": ok, "detail": detail})

        try:
            host, port, use_ssl = cfg.parse_server()
        except ValueError as exc:
            mark("parse_url", False, str(exc))
            return {"ok": False, "steps": steps}
        mark("parse_url", True, f"{host}:{port} ssl={use_ssl}")

        try:
            conn = _open_connection(
                cfg, user=cfg.bind_dn, password=cfg.bind_password, service_account=True
            )
        except LdapError as exc:
            mark("bind", False, f"{exc.reason}: {exc.detail or exc}")
            return {"ok": False, "steps": steps}
        mark("bind", True, "服务账号绑定成功")

        try:
            users, _has_more = _paged_search(
                cfg, conn, _scope_filter(cfg),
                ["distinguishedName", "sAMAccountName"], limit=3,
            )
            mark("search", True, f"根 DN 可检索，抽样 {len(users)} 条")
            total = LdapService._count_users(cfg)
            mark("count", True, f"{total} 个用户对象")
            samples = [
                {"dn": u.dn, "user_name": u.first("sAMAccountName")} for u in users
            ]
            return {"ok": True, "steps": steps, "user_count": total, "samples": samples}
        except LdapError as exc:
            mark("search", False, f"{exc.reason}: {exc.detail or exc}")
            return {"ok": False, "steps": steps}
        finally:
            _safe_unbind(conn)

    @staticmethod
    def _count_users(cfg: LdapConfig) -> int:
        # 独立连接：抽样阶段达到 limit 会发终止分页请求，不能让它污染后续计数连接
        conn = _open_connection(
            cfg, user=cfg.bind_dn, password=cfg.bind_password, service_account=True
        )
        try:
            users, _has_more = _paged_search(
                cfg, conn, _scope_filter(cfg),
                ["distinguishedName"], limit=20000,
            )
            return len(users)
        finally:
            _safe_unbind(conn)

    #: 属性名只允许字母数字与连字符 / 分号（OID 形式也放行）。
    #: 属性名会进 attributes 参数（结构化，非 filter 字符串），但仍做格式校验。
    _ATTR_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9-]*(;[A-Za-z0-9]+)*$|^[0-9]+(\.[0-9]+)*$")

    @staticmethod
    async def attribute_values(
        cfg: LdapConfig, attr: str, limit: int = 200
    ) -> Dict[str, Any]:
        """聚合某个属性在目录里的真实取值（去重 + 计数）。

        给「用户过滤器向导」用：让管理员从下拉里选真实存在的值，
        而不是手打一个可能永远匹配不到的值。
        """
        return await asyncio.to_thread(LdapService._attribute_values, cfg, attr, limit)

    @staticmethod
    def _attribute_values(cfg: LdapConfig, attr: str, limit: int) -> Dict[str, Any]:
        if not LdapService._ATTR_NAME_RE.match(attr or ""):
            raise LdapError("bad_config", f"属性名格式不合法: {attr!r}")

        conn = _open_connection(
            cfg, user=cfg.bind_dn, password=cfg.bind_password, service_account=True
        )
        try:
            users, has_more = _paged_search(cfg, conn, PROBE_SCOPE, [attr], limit=limit)
            counts: Dict[str, int] = {}
            for user in users:
                for value in user.values(attr):
                    text = str(value).strip()
                    if text:
                        counts[text] = counts.get(text, 0) + 1
            ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
            return {
                "attr": attr,
                "values": [{"value": v, "count": c} for v, c in ordered],
                "scanned": len(users),
                "truncated": has_more,
            }
        finally:
            _safe_unbind(conn)

    @staticmethod
    async def count_scope(cfg: LdapConfig, limit: int = 5000) -> Dict[str, Any]:
        """按**当前已保存的过滤器**数可登录人数（剥掉 {login} 后的范围）。

        参数页过滤器行用它做「改完能登进来多少人」的即时预览。
        与 count_by_filter 的区别：这里不接收外部 filter，用的是配置本身。
        """
        return await asyncio.to_thread(LdapService._count_scope, cfg, limit)

    @staticmethod
    def _count_scope(cfg: LdapConfig, limit: int) -> Dict[str, Any]:
        scope = _scope_filter(cfg)
        conn = _open_connection(
            cfg, user=cfg.bind_dn, password=cfg.bind_password, service_account=True
        )
        try:
            # 这里必须带上 user_name 映射的属性：只数 DN 会把「检索得到但映射不出
            # 登录名」的对象也算进去，于是出现「这里 16 人、预览 0 人」的打架。
            users, has_more = _paged_search(
                cfg, conn, scope, [cfg.search_attr()], limit=limit
            )
            mappable = sum(1 for u in users if u.first(cfg.search_attr()).strip())
            return {
                "count": len(users),
                "mappable": mappable,
                "truncated": has_more,
                "scope": scope,
                "search_attr": cfg.search_attr(),
            }
        finally:
            _safe_unbind(conn)

    @staticmethod
    async def count_by_filter(cfg: LdapConfig, filter_str: str, limit: int = 5000) -> Dict[str, Any]:
        """按给定 filter 数人头（只取 DN，不拉属性）。

        向导「试算可登录人数」用它：配置还没保存时也能立刻看到影响范围。
        """
        return await asyncio.to_thread(LdapService._count_by_filter, cfg, filter_str, limit)

    @staticmethod
    def _count_by_filter(cfg: LdapConfig, filter_str: str, limit: int) -> Dict[str, Any]:
        text = (filter_str or "").strip()
        if not text:
            raise LdapError("bad_config", "filter 不能为空")
        if not _is_wellformed_filter(text):
            raise LdapError("bad_config", "filter 括号不配对或含空条件组")
        if "{login}" in text:
            # 向导生成的是完整过滤器（必然含 {login} 定位条件），试算要的是「范围」：
            # 这里自动把含 {login} 的子句剥掉，而不是要求调用方再拼一份。
            # 原先直接报错，导致「试算可登录人数」按钮永远失败。
            for _ in range(10):
                if "{login}" not in text:
                    break
                text = _strip_login_clause(text)
                if not text:
                    break
            if not text or "{login}" in text or not _is_wellformed_filter(text):
                raise LdapError(
                    "bad_config",
                    "去掉 {login} 定位条件后没有可用的范围条件，请至少保留一个 objectClass 之类的条件",
                )

        conn = _open_connection(
            cfg, user=cfg.bind_dn, password=cfg.bind_password, service_account=True
        )
        try:
            # attributes=["1.1"] 表示不返回任何属性，只回 DN —— 计数只要条数
            users, has_more = _paged_search(cfg, conn, text, ["1.1"], limit=limit)
            return {"count": len(users), "truncated": has_more}
        finally:
            _safe_unbind(conn)

    @staticmethod
    async def probe_attributes(cfg: LdapConfig) -> Dict[str, Any]:
        """返回一条样例用户的全部属性，供前端下拉选映射。"""
        return await asyncio.to_thread(LdapService._probe_attributes, cfg)

    @staticmethod
    def _probe_attributes(cfg: LdapConfig) -> Dict[str, Any]:
        conn = _open_connection(
            cfg, user=cfg.bind_dn, password=cfg.bind_password, service_account=True
        )
        try:
            try:
                conn.search(
                    search_base=cfg.base_dn,
                    search_filter=PROBE_SCOPE,
                    search_scope=SUBTREE,
                    attributes=["*"],   # 探测要拿全部属性，不能只拿固定清单
                    size_limit=1,
                    time_limit=cfg.timeout,
                )
            except LDAPException as exc:
                raise LdapError("bad_config", "目录检索异常", detail=str(exc)) from exc

            if not conn.entries:
                raise LdapError(
                    "bad_config",
                    "根 DN 下没有可读的用户对象",
                    detail="检查 base_dn 是否指向组织 OU，以及连接账号是否有读权限",
                )
            entry = conn.entries[0]
            attrs: Dict[str, str] = {}
            for name, value in entry.entry_attributes_as_dict.items():
                if isinstance(value, (list, tuple)):
                    value = value[0] if value else ""
                if value in (None, "", []):
                    continue
                attrs[name] = str(value)
            # 顺带给出「这个根 DN 下有多少人员对象」：向导第 1 步要展示它。
            # 用 PROBE_SCOPE 而不是 _scope_filter —— 与探测本身同一口径，
            # 否则会出现「探测到属性、但显示 0 人」的自相矛盾。
            try:
                users, headcount_truncated = _paged_search(
                    cfg, conn, PROBE_SCOPE, ["1.1"], limit=LIST_USERS_LIMIT
                )
                headcount = len(users)
            except LdapError as exc:
                # 截断不能吞成 0：那会和刚刚成功探测到的样例用户自相矛盾
                if exc.reason == "dir_truncated":
                    raise
                headcount = 0
                headcount_truncated = False
            return {
                "dn": entry.entry_dn,
                "attributes": attrs,
                "count": len(attrs),
                "base_dn": cfg.base_dn,
                "user_count": headcount,
                "user_count_truncated": headcount_truncated,
            }
        finally:
            _safe_unbind(conn)

    # -------------------------------------------------------------- 列表拉取

    @staticmethod
    async def list_users(
        cfg: LdapConfig, limit: int = LIST_USERS_LIMIT
    ) -> Tuple[List[LdapUser], bool]:
        """返回 (用户列表, truncated)。truncated 为 True 表示目录仍有下一页被截断。"""
        return await asyncio.to_thread(LdapService._list_users, cfg, limit)

    @staticmethod
    def _list_users(cfg: LdapConfig, limit: int) -> Tuple[List[LdapUser], bool]:
        conn = _open_connection(
            cfg, user=cfg.bind_dn, password=cfg.bind_password, service_account=True
        )
        try:
            return _paged_search(
                cfg, conn, _scope_filter(cfg),
                _search_attrs(cfg), limit=limit,
            )
        finally:
            _safe_unbind(conn)


# ---------------------------------------------------------------- 字段映射


def parse_ou_path(dn: str, *, base_dn: str = "") -> str:
    """从 DN 抽 OU 层级，按「上层 → 下层」输出。

    CN=王敏,OU=研发部,OU=技术中心,OU=总部,DC=example,DC=com
      → 总部 / 技术中心 / 研发部

    base_dn 里的根 OU 会剔除：备注里全是「总部 / …」没有区分度。
    """
    parts: List[str] = []
    for segment in (dn or "").split(","):
        segment = segment.strip()
        if segment.upper().startswith("OU="):
            parts.append(segment[3:])
    parts.reverse()

    base_ou = ""
    for segment in (base_dn or "").split(","):
        segment = segment.strip()
        if segment.upper().startswith("OU="):
            base_ou = segment[3:]
            break
    if base_ou and parts and parts[0] == base_ou:
        parts = parts[1:]
    return " / ".join(parts)


def _mapped_attr(attr_map: Dict[str, Any], key: str, default: str) -> str:
    """取某个平台字段对应的目录属性。

    三态语义：
      - 键不存在      → 用默认属性（老配置未涉及这一项）
      - 键存在且有值   → 用配置的属性
      - 键存在但为空串 → **显式不映射**（返回空串，调用方据此跳过该字段）

    不能一律写 `attr_map.get(key) or default` —— 那样界面上选「不映射」也会
    回落到默认属性，管理员会以为关掉了，实际同步照写。
    """
    if key not in attr_map:
        return default
    return str(attr_map.get(key) or "").strip()


def map_user_fields(cfg: LdapConfig, user: LdapUser) -> Dict[str, Any]:
    """目录属性 → 平台用户字段。纯函数，不查库不写库。"""
    attr_map = cfg.attr_map
    # user_name 是主键，空映射会让建号无从下手：校验层已要求必填，这里再兜一层
    user_name_attr = _mapped_attr(attr_map, "user_name", "sAMAccountName") or "sAMAccountName"
    user_name = user.first(user_name_attr).strip().lower()[:50]

    real_name_attr = _mapped_attr(attr_map, "real_name", "displayName")
    real_name = (user.first(real_name_attr).strip()[:50] if real_name_attr else "") or user_name

    email_attr = _mapped_attr(attr_map, "email", "mail")
    email = user.first(email_attr).strip()[:254] if email_attr else ""

    remark_attr = _mapped_attr(attr_map, "remark", "distinguishedName")
    if not remark_attr:
        # 显式不映射：不写备注（否则「LDAP Sync: 技术中心/研发部」会一直覆盖）
        remark = ""
    elif remark_attr.lower() == "distinguishedname":
        ou_path = parse_ou_path(user.dn, base_dn=cfg.base_dn)
        remark = f"LDAP Sync: {ou_path}" if ou_path else "LDAP Sync"
    else:
        value = user.first(remark_attr)
        remark = f"LDAP Sync: {value}" if value else "LDAP Sync"
    remark = remark[:255]

    extra_data = {
        key: user.first(attr)
        for key, attr in cfg.extra_field_map().items()
        if user.first(attr)
    }

    return {
        "user_name": user_name,
        "real_name": real_name,
        "email": email or None,
        "remark": remark,
        "extra_data": extra_data,
    }
