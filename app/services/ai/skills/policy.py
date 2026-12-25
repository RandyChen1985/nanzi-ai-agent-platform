"""禁用公共技能：策略集合读取、同步读缓存与显式挂载过滤。

与 ``forbidden_tools`` 同源：都从 ``ResourcePermission`` 读、都跳过 admin、失败降级不抛。
差异只在于拦截点更多——注入（清单/扫描/点名）、工具读写、会话工作区物化、显式挂载，
以及**原生文件工具（Read/Glob/Grep）与 /api/v1/chat/fs 的读判定**。

读判定（``app/utils/fs_access.py``）是同步函数，而禁用集合要查库（异步），所以这里额外维护
一个进程内、带短 TTL 的**同步读缓存**：异步版本查到后写入，同步版本只读缓存，
**未命中按放行处理**（与加这道闸之前的行为完全一致），避免把 fs 判定变成会抛异常的路径。

**来源口径（scope）**：禁用只针对"平台发布的那一份"公共技能，个人技能与公共技能可能同名
（见 ``app/utils/skill_metadata.is_personal_skill_attachment``），因此凡是"取禁用集合/判禁用"
的入口都接受一个可选 ``scope``：传 ``personal`` 时走个人口径（集合恒为空，且不查库），
缓存键也按"个人 / 公共（含未指定）"分成两维，避免同名技能共用同一份判定结果。
"""

from __future__ import annotations

import logging
import contextvars
import threading
import time
from collections import OrderedDict
from typing import Any, Iterable, Optional, Tuple

from app.utils.skill_metadata import (
    is_personal_skill_attachment,
    is_personal_skill_scope,
)

logger = logging.getLogger(__name__)

FORBIDDEN_SKILL_RESOURCE_TYPE = "forbidden_skill"

#: 同一次 ``get_forbidden_skill_ids`` 调用是否真的解析成功（用于 stable 语义）。
#: 不能靠缓存写入时间判断：并发 clear 会让成功结果因 epoch 已变而不回写缓存。
_forbidden_skill_resolution: contextvars.ContextVar[
    Optional[Tuple[set[str], bool]]
] = contextvars.ContextVar("forbidden_skill_resolution", default=None)

# 同步读缓存的绝对有效期（秒）。它只是"最后一次异步查询结果"的副本，而每个真正的
# 判定边界（会话开始、/api/v1/chat/fs 请求、原生文件工具调用）都会先异步刷新一遍
# （见 ``prime_forbidden_skill_cache``），实际陈旧窗口远小于这个数。
FORBIDDEN_SKILL_CACHE_TTL_SECONDS = 60.0
# 异步预热节流：同一用户最多每 10s 查一次库。一轮会话里文件工具可能被调用上百次，
# 不节流等于把一次权限查询放大成每个工具调用一次。
FORBIDDEN_SKILL_CACHE_REFRESH_SECONDS = 10.0
_FORBIDDEN_SKILL_CACHE_MAX_ENTRIES = 512

# key = 规范化后的 user_id 字符串；value = (写入时刻 monotonic, 禁用技能 id 集合)
_forbidden_skill_cache: "OrderedDict[str, Tuple[float, frozenset[str]]]" = OrderedDict()
_forbidden_skill_cache_lock = threading.RLock()
#: 缓存代际：每次清空/失效都 +1。异步查库开始前记下代际，写回时若代际已变
#: （期间有人清了缓存或写入了新结果）就丢弃这次写入，避免并发查库的旧值把
#: 已刷新过的缓存重新污染成旧权限。
_forbidden_skill_cache_epoch = 0

# 跨 Worker 权限变更版本号：任一 Worker 撤销权限或修改禁用技能时递增 Redis 计数，
# 其他 Worker 预热前读到新版本即刻清空本进程内存缓存，消除最长 60s 绕过窗口。
SKILL_ACCESS_CACHE_VERSION_KEY = "sys:skills:access_cache_ver"
_seen_skill_access_cache_version: Optional[str] = None


def _clear_local_skill_access_caches(*, reason: str) -> None:
    """清掉本进程的三份技能访问缓存（禁用集合 / 平台管理员 / 技能发现）。"""
    clear_forbidden_skill_cache()
    try:
        from app.services.ai.skills.platform_admin import clear_platform_skill_admin_cache

        clear_platform_skill_admin_cache()
    except Exception:
        pass
    try:
        from app.services.ai.runtime.agentscope.workspace import (
            invalidate_skill_discovery_cache,
        )

        invalidate_skill_discovery_cache(reason=reason)
    except Exception:
        pass


async def bump_skill_access_cache_version(
    redis: Any = None, *, clear_local: bool = True
) -> None:
    """递增 Redis 全局版本号，通知其他 Worker 即刻失效技能访问进程内缓存。"""
    global _seen_skill_access_cache_version
    # 无论 Redis 是否可用，先清本进程三份缓存：bump 的语义是"权限/技能配置变了"，
    # Redis 抖动不能成为本 Worker 继续用旧权限的理由（历史实现把清理写在 incr
    # 成功之后，Redis 一挂本进程缓存就整段跳过）。
    # 调用方（permission_service）已经在同一次失效里显式清过本地缓存时，
    # 可传 ``clear_local=False`` 避免重复清空（也保住"一次失效只清一次"的契约）。
    if clear_local:
        try:
            _clear_local_skill_access_caches(reason="skill_access_cache_version_bumped")
        except Exception:
            logger.debug("[forbidden] 本进程技能缓存清理失败", exc_info=True)
    try:
        client = redis
        if client is None:
            from app.core import redis as redis_mod

            client = getattr(redis_mod, "redis_client", None)
        if client is not None and hasattr(client, "incr"):
            new_ver = await client.incr(SKILL_ACCESS_CACHE_VERSION_KEY)
            if new_ver is not None:
                # bump 会覆盖 _seen 到新值；若本 Worker 还没看见别的 Worker 在上一次
                # bump 里做的权限撤销，只写 _seen 会让那次失效永远被跳过。所以本地
                # 三份缓存已在上面无条件作废，这里只需记录新版本。
                _seen_skill_access_cache_version = str(new_ver)
    except Exception:
        logger.debug("[forbidden] bump_skill_access_cache_version skipped", exc_info=True)


async def sync_skill_access_cache_version(redis: Any = None) -> None:
    """检查 Redis 全局版本号：若其他 Worker 已变更权限，立即清空本进程缓存。

    初始版本与 Redis 缺键统一视作 ``"0"``，消除冷启动阶段「先写缓存再首次见到版本 1」
    时跳过清理的竞态窗口。
    """
    global _seen_skill_access_cache_version
    try:
        client = redis
        if client is None:
            from app.core import redis as redis_mod

            client = getattr(redis_mod, "redis_client", None)
        if client is None or not hasattr(client, "get"):
            return
        raw_ver = await client.get(SKILL_ACCESS_CACHE_VERSION_KEY)
        if raw_ver is None:
            ver_str = "0"
        else:
            ver_str = (
                raw_ver.decode("utf-8", errors="ignore")
                if isinstance(raw_ver, (bytes, bytearray))
                else str(raw_ver)
            )
        # 任何版本号变化都要失效，而不能只认「变大」：Redis 键过期/被清后从大版本
        # 回到 0，随后重新从 1 递增时，只比大小会让这段回退期间的权限变更全部被吞掉。
        # 变化本身就清一次（回退不会反复触发，因为处理完会把 _seen 对齐到当前值）。
        should_advance = (
            _seen_skill_access_cache_version is None
            or ver_str != _seen_skill_access_cache_version
        )
        if should_advance:
            # 权限版本号前进 = 任意 Worker 改过技能启停/禁用/白名单（或技能内容写入口
            # 主动 bump）。技能发现缓存同样按进程存放，必须一起丢弃，否则禁用后沙箱
            # 还能在 60 秒 TTL 内拿到旧技能集合。
            _clear_local_skill_access_caches(reason="skill_access_cache_version")
            _seen_skill_access_cache_version = ver_str
    except Exception:
        logger.debug("[forbidden] sync_skill_access_cache_version skipped", exc_info=True)


def _normalize_skill_ids(skill_ids: Optional[Iterable[Any]]) -> frozenset[str]:
    return frozenset(
        str(skill_id).strip() for skill_id in (skill_ids or ()) if str(skill_id).strip()
    )


def _cache_key(user_id: Any) -> Optional[str]:
    if user_id is None:
        return None
    key = str(user_id).strip()
    return key or None


def resolve_user_id_from_user_info(user_info: Optional[dict]) -> Optional[str]:
    """从 ``user_info`` 取用户标识，顺序与 ``get_forbidden_skill_ids`` 的回退链一致。

    生产侧塞进请求上下文的是**原始** user_info（键为 u_id_val/id/user_id/uid），
    只找其中一个会让同步读缓存命中不到异步写入的那条。
    """
    info = user_info or {}
    if not isinstance(info, dict):
        return None
    for key in ("u_id_val", "id", "user_id", "uid"):
        raw = info.get(key)
        if raw is not None and str(raw).strip():
            return str(raw).strip()
    return None


def _resolve_current_user_id() -> Optional[str]:
    """身份兜底：agent ctx 优先，其次请求侧 contextvar（与异步版本同一口径）。"""
    try:
        from app.core.context import get_current_agent_context

        ctx = get_current_agent_context()
        if ctx is not None and getattr(ctx, "user_id", None) is not None:
            key = _cache_key(ctx.user_id)
            if key:
                return key
    except Exception:
        pass
    try:
        from app.utils.context import current_user_info

        return resolve_user_id_from_user_info(current_user_info.get() or {})
    except Exception:
        return None


#: 「强制全局口径」哨兵。必须与 ``None`` 区分开：
#: ``None`` 表示"没指定，跟随当前 agent ctx"，哨兵表示"就是要全局维（agent=None）"。
#:
#: 为什么不能用 ``None`` 表达"全局"：:func:`resolve_agent_scope` 会把 ``None`` 回退到
#: contextvar 里的当前 agent（聊天链路里恒有一个），而缓存键 :func:`_scoped_cache_key`
#: 又复用同一套解析。于是"强制全局"的结果会被写进**当前 agent 的缓存条目**——同步读判定
#: （fs_access / 工具禁用）随后读到该条，智能体级禁用就在 TTL 窗口内失效了（漏禁）。
#: 哨兵会一路穿透到缓存键，落到 ``user|-``（与"确实没有 agent 上下文"同一个键）。
_GLOBAL_AGENT_SCOPE: Any = object()


def resolve_agent_scope(explicit_agent_id: Any = None) -> Optional[str]:
    """解析"当前智能体"作用域：显式参数 → agent ctx → 请求侧 contextvar。

    智能体级禁用是「用户 × 智能体」两维的，判定与缓存都必须带上这一维：只带用户会让
    "在 A 智能体里禁的技能"串到 B 智能体（或反之漏禁）。取不到就返回 ``None``，
    表示按全局口径处理（与未启用该功能时的行为一致）。

    传入 :data:`_GLOBAL_AGENT_SCOPE` 时**跳过** ctx 回退，直接返回 ``None``（强制全局）。
    """
    if explicit_agent_id is _GLOBAL_AGENT_SCOPE:
        return None
    if explicit_agent_id is not None and str(explicit_agent_id).strip():
        return str(explicit_agent_id).strip()
    try:
        from app.core.context import get_current_agent_context

        ctx = get_current_agent_context()
        if ctx is not None and getattr(ctx, "agent_id", None):
            return str(ctx.agent_id).strip() or None
    except Exception:
        pass
    try:
        from app.utils.context import current_user_info

        info = current_user_info.get() or {}
        if isinstance(info, dict) and info.get("agent_id"):
            return str(info["agent_id"]).strip() or None
    except Exception:
        pass
    return None


def _scoped_cache_key(
    user_id: Any, agent_id: Any = None, scope: Any = None
) -> Optional[str]:
    """同步读缓存的键 = 身份 | 智能体作用域 [| 来源口径]。

    作用域段用 ``-`` 表示全局（无智能体上下文），与权限缓存 v6 的键格式同一约定。

    ``scope`` 只区分**个人口径**这一维（``...|personal``）：个人技能永不属于公共禁用集合，
    个人判定恒为空集，若与公共口径共用同一个键，向个人键写入空集就会把公共技能的禁用
    结果覆盖掉（反向亦然），表现为"同名公共/个人技能互相串状态"。公共与"未指定"共用
    同一维是刻意的：既有预热调用点（``prime_forbidden_skill_cache``）都不传 scope，若把
    ``global`` 单列一维，预热写的是未指定键、判定读的是 global 键，会永远未命中 →
    fail-open 漏禁公共技能。
    """
    base = _cache_key(user_id)
    if base is None:
        return None
    key = f"{base}|{resolve_agent_scope(agent_id) or '-'}"
    return f"{key}|personal" if is_personal_skill_scope(scope) else key


def remember_forbidden_skill_ids(
    user_id: Any,
    skill_ids: Optional[Iterable[Any]] = None,
    agent_id: Any = None,
    scope: Any = None,
    *,
    expected_epoch: Optional[int] = None,
) -> None:
    """把禁用集合写进同步读缓存（覆盖同 key 的旧值，超出容量按插入序淘汰）。

    键含智能体作用域与来源口径：同一用户在不同智能体里的禁用集合不同，共用键会互相覆盖，
    表现为"切个智能体就漏禁/误禁"；个人口径下**强制写入空集**——绝不接受调用方传入的 id
    集合，否则把公共技能的禁用状态顺手写进个人维，同步读判定就会拿它去拦个人技能。
    """
    key = _scoped_cache_key(user_id, agent_id, scope)
    if key is None:
        return
    if is_personal_skill_scope(scope):
        if _normalize_skill_ids(skill_ids):
            logger.debug(
                "[forbidden] 个人口径不接受禁用集合（个人技能永不被禁），已按空集写入：%s", key
            )
        normalized_ids: frozenset[str] = frozenset()
    else:
        normalized_ids = _normalize_skill_ids(skill_ids)
    entry = (time.monotonic(), normalized_ids)
    with _forbidden_skill_cache_lock:
        # 异步查库期间缓存被清过（权限变更 / 别的协程刷新）→ 这次结果可能已是旧值，
        # 丢弃写入，绝不能覆盖刚刷好的新结果。
        if expected_epoch is not None and expected_epoch != _forbidden_skill_cache_epoch:
            logger.debug(
                "[forbidden] 丢弃过期缓存写入（epoch %s -> %s, key=%s）",
                expected_epoch,
                _forbidden_skill_cache_epoch,
                key,
            )
            return
        _forbidden_skill_cache.pop(key, None)
        _forbidden_skill_cache[key] = entry
        while len(_forbidden_skill_cache) > _FORBIDDEN_SKILL_CACHE_MAX_ENTRIES:
            _forbidden_skill_cache.popitem(last=False)


def clear_forbidden_skill_cache() -> None:
    """清空同步读缓存（测试用；权限变更后也可以显式调用）。"""
    global _forbidden_skill_cache_epoch
    with _forbidden_skill_cache_lock:
        _forbidden_skill_cache.clear()
        _forbidden_skill_cache_epoch += 1


def _forbidden_skill_cache_epoch_snapshot() -> int:
    """读当前缓存代际（与 :func:`clear_forbidden_skill_cache` 同一把锁）。"""
    with _forbidden_skill_cache_lock:
        return _forbidden_skill_cache_epoch


def _read_cached_entry(key: Optional[str]) -> Optional[Tuple[float, frozenset[str]]]:
    if key is None:
        return None
    now = time.monotonic()
    with _forbidden_skill_cache_lock:
        entry = _forbidden_skill_cache.get(key)
        if entry is None:
            return None
        stored_at, skill_ids = entry
        if now - stored_at > FORBIDDEN_SKILL_CACHE_TTL_SECONDS:
            _forbidden_skill_cache.pop(key, None)
            return None
        _forbidden_skill_cache.move_to_end(key)
        return entry


def _read_cached_entry_any_age(
    key: Optional[str],
) -> Optional[Tuple[float, frozenset[str]]]:
    """读缓存条目但**不判 TTL**，返回 ``(写入时刻, 集合)``。

    与 :func:`_read_cached_entry` 的区别只在"过期也算命中"：沙箱身份派生要在权限服务
    抖动/超时时沿用**上一次成功查询**的结果，哪怕它已经超过 TTL——那条结果仍然是"这个
    用户最近一次真实的禁用集合"，比空集更接近真相。同步读判定（fs_access）绝不能这么用
    （那里的 TTL 是安全边界），所以单独一个入口而不是放宽 TTL 常量。
    """
    if key is None:
        return None
    with _forbidden_skill_cache_lock:
        entry = _forbidden_skill_cache.get(key)
        if entry is None:
            return None
        _forbidden_skill_cache.move_to_end(key)
        return entry


def get_cached_forbidden_skill_ids(
    user_id: Any, agent_id: Any = None, scope: Any = None
) -> Optional[frozenset[str]]:
    """同步读缓存：命中返回集合，未命中 / 已过期返回 ``None``。

    键含智能体作用域与来源口径（见 ``_scoped_cache_key``）。
    """
    key = _scoped_cache_key(user_id, agent_id, scope)
    entry = _read_cached_entry(key)
    if entry is None:
        # 未命中即放行，这条日志是排查"为什么没拦住"的唯一线索。
        # 用 DEBUG 而非 WARNING：文件工具每次读都会走到这里，未预热是正常状态，
        # 打成 WARNING 会把日志刷满（查询失败那条仍是 logger.exception 的 ERROR 级）。
        logger.debug(
            "[forbidden] fs read-cache miss for user %s; read guard fails open", key
        )
        return None
    return entry[1]


def is_platform_skill_id_forbidden(
    skill_id: str,
    user_info: Optional[dict] = None,
    agent_id: Any = None,
    scope: Any = None,
) -> bool:
    """同步判定：某个**公共**技能 id 是否在当前用户的禁用集合里。

    ``scope`` 传 ``personal`` 时恒为 ``False``（个人技能不属于公共禁用集合，同名公共技能的
    禁用状态不连坐）：连缓存都不查，免得读到公共那一维的结果。

    **fail-open**：拿不到集合（未预热 / 已过期 / 查询失败）一律按"未禁用"处理。这个函数处在
    原生文件工具与文件浏览器接口的热路径上，把"权限服务抖动或尚未预热"解释成"所有技能目录
    都读不到"，会把合法功能（技能脚本、未禁技能的 SKILL.md）一起打死——禁用是收口措施，
    不该成为新的可用性单点。
    """
    if is_personal_skill_scope(scope):
        logger.debug(
            "[forbidden] 个人技能口径不适用公共禁用集合，直接放行 skill_id=%s", skill_id
        )
        return False
    clean_id = str(skill_id or "").strip()
    if not clean_id:
        return False
    user_id = resolve_user_id_from_user_info(user_info) or _resolve_current_user_id()
    skill_ids = get_cached_forbidden_skill_ids(user_id, agent_id, scope)
    if skill_ids is None:
        return False
    clean_fold = clean_id.casefold()
    return any(sid.casefold() == clean_fold for sid in skill_ids)


async def prime_forbidden_skill_cache(
    explicit_user_id: Any = None,
    *,
    user_info: Optional[dict] = None,
    max_age_seconds: Optional[float] = None,
    agent_id: Any = None,
    scope: Any = None,
) -> None:
    """异步预热同步读缓存（带节流，绝不抛异常）。

    调用点即"判定边界"：会话开始、``/api/v1/chat/fs`` 请求、原生文件工具调用。
    ``max_age_seconds`` 内的缓存直接复用，避免把权限查询放大成每个工具调用一次。

    ``agent_id`` 缺省时按 ``resolve_agent_scope`` 自动解析（会话内即为该会话的智能体）：
    读缓存键含作用域，预热点必须与同步读判定算出同一个键，否则预热写了全局键、
    判定去读智能体键，永远未命中——表现为"智能体级禁用对技能正文完全不起作用"。

    ``scope`` 是来源口径（缺省 = 公共口径），同样必须与同步读判定一致：键不一致就会永远
    未命中（个人口径只会是空集，不会漏禁公共技能）。
    """
    await sync_skill_access_cache_version()
    max_age = (
        FORBIDDEN_SKILL_CACHE_REFRESH_SECONDS
        if max_age_seconds is None
        else max_age_seconds
    )
    resolved_agent = resolve_agent_scope(agent_id)
    user_id = (
        _cache_key(explicit_user_id)
        or resolve_user_id_from_user_info(user_info)
        or _resolve_current_user_id()
    )
    cache_key = _scoped_cache_key(user_id, resolved_agent, scope)
    entry = _read_cached_entry(cache_key)
    if entry is not None and max_age > 0 and (time.monotonic() - entry[0]) <= max_age:
        return
    try:
        await get_forbidden_skill_ids(user_id, resolved_agent, scope=scope)
    except Exception:
        # get_forbidden_skill_ids 自身已吞掉查询异常；这里只兜住身份解析都失败的情况
        logger.debug(
            "[forbidden] Cache priming failed; fs read guard stays fail-open", exc_info=True
        )


def _resolve_forbidden_user_id(explicit_user_id: Any = None) -> Any:
    """禁用集合的身份解析（与 :func:`get_forbidden_skill_ids` 完全同一回退链）。

    抽出来是因为"稳定版"要在查询失败后按同一个身份去读上次成功值：两处各自拼一遍
    回退链，迟早会拼出两个键（生产侧塞进 contextvar 的是原始 user_info，键名有好几种）。
    """
    from app.core.context import get_current_agent_context

    ctx = get_current_agent_context()
    user_id = explicit_user_id or (ctx.user_id if ctx else None)
    if user_id:
        return user_id
    from app.utils.context import current_user_info

    info = current_user_info.get() or {}
    if not isinstance(info, dict):
        return None
    return info.get("u_id_val") or info.get("id") or info.get("user_id") or info.get("uid")


def _resolve_forbidden_agent_scope(
    explicit_agent_id: Any = None, *, global_only: bool = False
) -> Optional[str]:
    """解析禁用集合的作用域维度；``global_only=True`` 时**强制**返回 ``None``（纯用户口径）。

    为什么需要这个开关：:func:`resolve_agent_scope` 在 ``explicit_agent_id=None`` 时会回退到
    contextvar 里的当前 agent，所以要"不带 agent 维度"根本不能靠传 ``None`` —— 本意传 None
    的调用方（沙箱身份派生）在聊天链路里仍会拿到「全局 ∪ 该智能体级」的集合，于是同一个
    用户在不同入口算出两个令牌、建出两台沙箱。显式开关让"没指定"与"强制全局"区分开。
    """
    if global_only:
        # 返回哨兵而不是 None：缓存键/写入侧复用 resolve_agent_scope，传 None 会被当成
        # "跟随 ctx"，强制全局的结果就写进 agent 维条目了（见 _GLOBAL_AGENT_SCOPE）。
        return _GLOBAL_AGENT_SCOPE
    return resolve_agent_scope(explicit_agent_id)


async def _load_forbidden_skill_ids(
    explicit_user_id: Any = None,
    explicit_agent_id: Any = None,
    *,
    scope: Any = None,
    global_only: bool = False,
) -> Tuple[set[str], bool]:
    """:func:`get_forbidden_skill_ids` 的实现，额外返回「这一次是否真的解析到了」。

    第二项是 ``True`` 表示"这个集合是真实查询（或明确的空集：管理员/个人口径）的结果"，
    ``False`` 表示"没身份 / 查询异常，所以给的是兜底空集"。调用方据此决定能不能拿它去
    派生有状态的标识（见 :func:`get_forbidden_skill_ids_stable`）。
    """
    from app.core.context import get_current_agent_context

    ctx = get_current_agent_context()
    user_id = explicit_user_id or (ctx.user_id if ctx else None)
    # 作用域：显式参数优先，否则取会话上下文（两维都从同一处解析，避免各调用方各算一套）。
    # ``global_only`` 绕过 contextvar 回退，供沙箱身份派生这类"只要用户口径"的调用方使用。
    agent_id = _resolve_forbidden_agent_scope(explicit_agent_id, global_only=global_only)
    if not user_id:
        from app.utils.context import current_user_info

        info = current_user_info.get() or {}
        # 生产侧塞进 contextvar 的是**原始** user_info（键为 user_id/user_name/role），
        # 只找 u_id_val/id 会让这个回退成为死代码——见 workspace._resolve_identity_user_id。
        user_id = info.get("u_id_val") or info.get("id") or info.get("user_id") or info.get("uid")
    if not user_id:
        logger.warning("[forbidden] No user identity when resolving forbidden skills; allowing all")
        return set(), False
    if is_personal_skill_scope(scope):
        remember_forbidden_skill_ids(user_id, set(), agent_id, scope)
        logger.debug(
            "[forbidden] 个人技能口径：禁用集合只针对公共技能，跳过权限查询（user=%s）", user_id
        )
        return set(), True
    if explicit_user_id is None and ctx is not None and getattr(ctx, "is_admin", False):
        remember_forbidden_skill_ids(user_id, set(), agent_id, scope)
        return set(), True

    # 记下查库前的缓存代际：查询是 await，期间权限可能已被别的请求改过并清了缓存。
    cache_epoch = _forbidden_skill_cache_epoch_snapshot()
    try:
        from app.core.orm import AsyncSessionLocal
        from app.services.permission_service import PermissionService

        async with AsyncSessionLocal() as session:
            perms = await PermissionService(session).get_user_permissions(
                int(user_id),
                # 查询侧只认"某个 agent 或全局"，哨兵只是缓存键的标记，不能传给权限服务。
                None if agent_id is _GLOBAL_AGENT_SCOPE else agent_id,
            )
        if "admin" in (perms.roles or set()):
            remember_forbidden_skill_ids(
                user_id, set(), agent_id, scope, expected_epoch=cache_epoch
            )
            return set(), True
        forbidden = {
            str(skill_id).strip()
            for skill_id in (perms.permissions.forbidden_skills or [])
            if str(skill_id).strip()
        }
        # 同步读判定（fs_access）只能读这份缓存，因此每次成功查询都要刷新它；
        # 失败**不写缓存**，让下一次调用真实重试，而不是把"空集合"锁在 TTL 里。
        remember_forbidden_skill_ids(
            user_id, forbidden, agent_id, scope, expected_epoch=cache_epoch
        )
        return forbidden, True
    except Exception:
        logger.exception(
            "[forbidden] Failed to resolve forbidden skills for user %s; failing open", user_id
        )
        return set(), False


async def get_forbidden_skill_ids(
    explicit_user_id: Any = None,
    explicit_agent_id: Any = None,
    *,
    scope: Any = None,
    global_only: bool = False,
) -> set[str]:
    """当前用户被禁的公共技能 id 集合（含角色级合并）。

    - 管理员不受限（与工具禁用一致：``roles`` 含 admin 或 ctx.is_admin 直接放行）
    - 无用户身份时返回空集合，但**留 warning 日志**（否则无法区分"没禁"与"没身份所以没查"）
    - 查询失败返回空集合 + error 日志。这里刻意**不**跟随工具/命令侧的 fail-closed：
      工具拒绝的是"这一次调用"，代价有限；技能侧一旦 fail-closed，权限服务抖动会让该用户
      **整个技能清单**不可用，代价与收益不对称。方向不同是刻意的取舍，用 error 级别保证可告警。
    - ``scope="personal"`` 走个人口径：禁用集合是"平台发布的那一份"的清单，个人技能永远不在
      其中，因此**直接返回空集且不查库**——个人技能不能用公共技能 id 去查禁用集合/白名单，
      同名时会把公共技能的禁用状态串到个人技能上。空集同时写进个人维缓存，让同步读判定
      与这里同口径（个人维恒为空，公共维不受影响）。

    ⚠️ 这个"失败即空集"的 fail-open 只适合**无状态的当次判定**（是否允许读某个技能目录）。
    拿它的返回值去派生有状态的标识（例如沙箱技能集合令牌）必须用
    :func:`get_forbidden_skill_ids_stable`：空集会让被禁技能重新回到集合里，令牌随之翻转。
    """
    forbidden_ids, resolved = await _load_forbidden_skill_ids(
        explicit_user_id,
        explicit_agent_id,
        scope=scope,
        global_only=global_only,
    )
    _forbidden_skill_resolution.set((forbidden_ids, resolved))
    return forbidden_ids


async def get_forbidden_skill_ids_with_resolution(
    explicit_user_id: Any = None,
    explicit_agent_id: Any = None,
    *,
    scope: Any = None,
    global_only: bool = False,
) -> tuple[set[str], bool]:
    """内容读取守卫专用：返回 ``(禁用集合, 是否真的解析成功)``。

    :func:`get_forbidden_skill_ids` 的 fail-open 空集适合列表 / 文件热路径的可用性取舍，
    但 detail / preview / files 这类“已经精确点了某个技能”的内容请求，不能把“查询失败”
    和“确实没有禁用”混成同一个空集——否则权限服务抖动时 forbidden 技能正文会临时放行。
    调用方拿到 ``resolved=False`` 时应拒绝本次内容读取，而不是继续当成未禁用。
    """
    # 复用普通入口，但不改变它的 fail-open 契约。普通入口已经把本次是否真正解析
    # 成功写进 contextvar；这里读回那个真实状态，避免再查一次数据库形成两个快照。
    # 若测试/调用方替换了 ``get_forbidden_skill_ids``（不设置 contextvar），沿用
    # 既有兼容口径，视为该替换入口确实返回了结果。
    token = _forbidden_skill_resolution.set(None)
    try:
        forbidden_ids = await get_forbidden_skill_ids(
            explicit_user_id,
            explicit_agent_id,
            scope=scope,
            global_only=global_only,
        )
        resolution = _forbidden_skill_resolution.get()
    finally:
        _forbidden_skill_resolution.reset(token)
    if resolution is None:
        return set(forbidden_ids), True
    return set(resolution[0]), bool(resolution[1])


async def get_forbidden_skill_ids_stable(
    explicit_user_id: Any = None,
    explicit_agent_id: Any = None,
    *,
    scope: Any = None,
    global_only: bool = False,
) -> set[str]:
    """沙箱身份派生专用：解析失败时沿用**上一次成功查询**的禁用集合。

    为什么不能用 :func:`get_forbidden_skill_ids` 的 fail-open 空集——沙箱的技能集合令牌
    （缓存键 / 容器名 / Pod 名 / 技能目录）由 ``discover_platform_skill_paths`` 的输出派生，
    而它按禁用集合过滤。于是权限服务抖动一次就会：

    1. 空集 → 被禁技能回到 ``skill_paths`` → 令牌 A→B → 判「该沙箱技能集合已变更」→ 逐出重建；
    2. 恢复 → 令牌 B→A → 再判一次「已变更」→ 再重建一次。

    两次重建都白等十几秒，且第一次还会连坐在同一台沙箱上的其它会话。这里把"没查到"与
    "确实没有禁用"区分开：没查到就沿用历史值（哪怕已过同步读缓存的 TTL），令牌保持稳定。
    宁可这一轮按旧集合走（旧集合本身就是"用户最近一次真实权限"），也不要为了一个瞬时抖动
    把用户的沙箱重建掉。

    只有"从来没有成功查询过"（进程刚启动就碰上抖动）才退化成空集——那种情况下没有任何
    可比对的历史值，且此时通常也还建不出沙箱。

    解析成功与否由 :func:`get_forbidden_skill_ids` 内部通过 contextvar 传回的真实布尔值
    判定（不是旁证「缓存写入时间」）：权限变更并发清缓存时，成功的查询结果可能因 epoch
    已变而不回写缓存，但仍是本次真实解析结果，不能因为写入被丢弃就误判成查询失败。
    """
    # ``global_only`` 时缓存键也必须落在全局维度：这里传哨兵（不是 None），由
    # ``_scoped_cache_key`` 内部解析成 ``user|-``，否则会读/写到某个 agent 的条目上，
    # "沿用上次成功值"就沿用到错的作用域去了。
    key_agent_id = _resolve_forbidden_agent_scope(
        explicit_agent_id, global_only=global_only
    )
    key = _scoped_cache_key(
        _resolve_forbidden_user_id(explicit_user_id), key_agent_id, scope
    )
    # 必须先记下旧缓存再同步版本：sync 在新版本/首次看到时会清缓存，若放在 before
    # 之前会让「本次权限查询失败时沿用上次成功值」退化成空集，导致沙箱令牌抖动重建。
    before = _read_cached_entry_any_age(key)
    # 沙箱 ensure / 状态查询等入口不一定经过 prime_forbidden_skill_cache；这里必须
    # 自己同步一次版本号，否则别的 Worker 上刚做的禁用变更在本 Worker 还要等 60s。
    await sync_skill_access_cache_version()
    resolution_token = _forbidden_skill_resolution.set(None)
    try:
        forbidden_ids = await get_forbidden_skill_ids(
            explicit_user_id,
            explicit_agent_id,
            scope=scope,
            global_only=global_only,
        )
        resolution = _forbidden_skill_resolution.get()
    finally:
        _forbidden_skill_resolution.reset(resolution_token)
    if resolution is not None:
        resolved = bool(resolution[1]) and set(resolution[0]) == set(forbidden_ids)
    else:
        # 被替换（tests/上层 monkeypatch）的 get_forbidden_skill_ids 不会设置
        # contextvar：沿用原来的「缓存写入时间变化」旁证，保持替换入口兼容。
        after = _read_cached_entry_any_age(key)
        resolved = (
            after is not None
            and (before is None or after[0] != before[0])
            and set(after[1]) == set(forbidden_ids)
        )
    if resolved:
        return forbidden_ids

    # 查询失败 / 没有身份：沿用上次成功值。若从未成功过，则只能返回本次空集。
    entry = _read_cached_entry_any_age(key) or before
    if entry is None or set(entry[1]) == set(forbidden_ids):
        if not forbidden_ids:
            logger.warning(
                "[forbidden] 禁用集合解析失败且无历史值可用，本轮按空集派生沙箱身份（key=%s）",
                key,
            )
        return forbidden_ids
    stored_at, cached_ids = entry
    logger.warning(
        "[forbidden] 禁用集合解析失败，沙箱身份按上次成功值派生（%d 项，%.0fs 前的查询，key=%s）",
        len(cached_ids),
        max(0.0, time.monotonic() - stored_at),
        key,
    )
    return set(cached_ids)


def drop_forbidden_skill_items(
    items: Optional[Iterable[dict]],
    forbidden_ids: Optional[Iterable[str]],
) -> list[dict]:
    """显式挂载过滤：丢掉被禁的技能附件，其他类型附件原样保留。

    用户的挂载动作是"绕过快捷入口直接指定"，因此这里必须拦——否则禁用形同虚设。

    只禁**公共**技能：个人技能与公共技能可能同名，若这里不看 scope，用户自建的
    同名个人技能会在显式挂载时被静默丢弃。与 `sanitize_forbidden_skill_context`
    的 `blocked_ids = forbidden - personal_ids` 必须同口径，故复用同一判定函数
    （``is_personal_skill_attachment``：附件顶层 ``scope`` 与 ``skillMeta/skill_meta.scope``
    两处都看）。挂载列表可能是混合来源（个人 + 公共），因此来源判定必须**逐项**做。
    """
    kept = list(items or [])
    forbidden = {
        str(skill_id).strip().casefold()
        for skill_id in (forbidden_ids or [])
        if str(skill_id).strip()
    }
    if not forbidden:
        return kept

    retained: list[dict] = []
    dropped: list[str] = []
    for item in kept:
        if (
            isinstance(item, dict)
            and item.get("type") == "skill"
            and str(item.get("url") or "").strip().casefold() in forbidden
            and not is_personal_skill_attachment(item)
        ):
            dropped.append(str(item.get("url") or "").strip())
            continue
        retained.append(item)
    if dropped:
        # 技能被丢弃此前完全静默：用户看到「已挂载」却拿不到，线上也查不到任何线索
        logger.warning(
            "[forbidden] Dropped explicitly mounted forbidden skill(s): %s", ", ".join(dropped)
        )
    return retained
