"""从用户自然语言中解析并匹配可用技能（口头指定 / 名称匹配；目录常驻是自动发现主路径）。"""
from __future__ import annotations

from collections import OrderedDict
import os
import re
import logging
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Set

from app.utils.skill_metadata import (
    clip_skill_text,
    extract_plain_user_query,
    format_skill_resource_tree,
    is_skill_enabled,
)

logger = logging.getLogger(__name__)

SCOPE_GLOBAL = "global"
SCOPE_PERSONAL = "personal"

MAIN_GENERAL_AGENT_ID = "sys-agent-chat"
# 与 RouterService.FALLBACK_AGENT_NAMES 保持一致（主助手 slug 别名）
MAIN_GENERAL_AGENT_SLUGS = frozenset({"assistant", "main", "general-chat"})

_SKILL_USE_PATTERNS = [
    re.compile(r"使用(?:一下|下)?[「\"']?(.+?)[」\"']?(?:的)?(?:技能|skill)", re.I),
    re.compile(r"用(?:一下|下)?[「\"']?(.+?)[」\"']?(?:的)?(?:技能|skill)", re.I),
    re.compile(r"(?:调用|按|按照|执行|运行|触发|加载|套用)(?:一下|下)?[「\"']?(.+?)[」\"']?(?:的)?(?:技能|skill)", re.I),
    re.compile(r"(?:技能|skill)[「\"']?(.+?)[」\"']?(?:执行|运行|查|查询|处理|分析|生成)", re.I),
    re.compile(r"\b(?:use|run|invoke|call|execute)\s+([a-zA-Z0-9_\u4e00-\u9fff -]{2,36}?)\s+skill\b", re.I),
]

_SKILL_META_CACHE_MAX_ENTRIES = 128
_SKILL_META_CACHE_TTL_SECONDS = 60.0
_skill_meta_cache: OrderedDict[
    tuple[str, str, tuple[Any, ...]],
    tuple[float, tuple[Dict[str, str], ...]],
] = OrderedDict()
_skill_meta_cache_lock = threading.RLock()


def _normalize(text: str) -> str:
    return re.sub(r"\s+", "", (text or "").lower())


def _validate_skill_id(skill_id: str) -> bool:
    if not skill_id or "/" in skill_id or "\\" in skill_id or ".." in skill_id:
        return False
    return bool(re.match(r"^[a-zA-Z0-9_-]+$", skill_id))


def _parse_skill_frontmatter(skill_id: str, skill_md_path: str) -> Dict[str, str]:
    from app.utils.skill_metadata import parse_skill_frontmatter

    return parse_skill_frontmatter(skill_id, skill_md_path)


def get_user_personal_skills_dir(user_info: Optional[Dict[str, Any]]) -> Optional[str]:
    """推导当前用户的个人技能目录路径（agent_workspaces/{user_key}/skills/）。"""
    if not user_info:
        return None
    try:
        from app.services.ai.runtime.agentscope.workspace import (
            default_workspace_root,
            extract_workspace_identity,
            resolve_workspace_user_key,
        )

        user_id, user_name = extract_workspace_identity(user_info=user_info)
        if user_id is None:
            return None
        user_key = resolve_workspace_user_key(user_id=user_id, user_name=user_name)
        return os.path.join(default_workspace_root(), user_key, "skills")
    except Exception as e:
        logger.debug("[Skills] Failed to resolve personal skills dir: %s", e)
        return None


PERSONAL_SKILL_SEED_DIR_NAME = ".seed"


def is_personal_skill_dir_allowed(
    personal_root: str,
    skill_dir: str,
) -> bool:
    """个人技能目录必须仍是个人根内的真实目录，不能经由父级软链跳到全局技能库。

    只检查 ``os.path.isdir`` 会跟随父目录软链：用户在自己的可写工作区建一个
    ``skills/alias -> <平台技能目录>`` 后，普通 scope 就会把平台技能当成个人技能，
    从而使禁用列表、个人写入边界全部命中错误的那一份目录。个人技能根自身可以因
    部署目录而带软链，但从根到技能目录之间的每一段都必须是真实目录。
    """
    if not personal_root or not skill_dir:
        return False
    try:
        root_abs = os.path.abspath(personal_root)
        candidate_abs = os.path.abspath(skill_dir)
        if os.path.commonpath([root_abs, candidate_abs]) != root_abs:
            return False
        relative = os.path.relpath(candidate_abs, root_abs)
        if relative in {"", os.curdir}:
            return False
        cursor = root_abs
        for part in relative.split(os.sep):
            if part in {"", os.curdir}:
                continue
            cursor = os.path.join(cursor, part)
            if os.path.islink(cursor):
                return False
        real_root = os.path.realpath(root_abs)
        real_candidate = os.path.realpath(candidate_abs)
        return os.path.commonpath([real_root, real_candidate]) == real_root
    except (OSError, ValueError):
        return False


def platform_skill_id_set() -> set[str]:
    """公共技能库当前的技能 ID 集合（目录名即 ID，与 ``_scan_skill_dir`` 口径一致）。

    用途：判定历史遗留的 ``<user>/skills/.seed/`` 里**哪些是公共技能副本**——那个时期
    技能根恰好是个人技能源目录，AgentScope 把 ``skill_paths``（公共 + 个人）整体打包，
    目录名沿用源目录名。**只在 ``.seed`` 语境下使用**：平铺位置出现同 ID 是平台支持的
    「个人覆盖公共」，不能据此判为副本。
    """
    try:
        from app.core.config import settings

        root = getattr(settings, "SKILLS_DIR", None)
    except Exception:
        return set()
    if not root or not os.path.isdir(root):
        return set()
    try:
        return {
            name
            for name in os.listdir(root)
            if not name.startswith(".") and os.path.isdir(os.path.join(root, name))
        }
    except OSError:
        return set()


def iter_personal_skill_dirs(
    personal_root: str,
    *,
    exclude_platform_copies: bool = True,
) -> List[tuple[str, str]]:
    """列出个人技能根下的 ``(skill_id, skill_dir)``，兼容 AgentScope 的 seed 布局。

    历史背景：K8s 沙箱在补齐技能子挂载之前只挂载了整个用户工作区，AgentScope 的技能根
    ``${workdir}/skills`` 恰好就是**个人技能源目录**；它 ``initialize()`` 时的
    ``_migrate_skill_layout`` 会把平铺技能**搬移**（``shutil.move``）进
    ``<root>/.seed/<skill_id>/``。之后所有「跳过点目录」的主机侧枚举（技能列表、个人技能
    中心、工作台计数、发布快照……）就再也看不到这些技能——它们并未丢失，只是隐形了。

    平台的规范布局仍是平铺 ``<root>/<skill_id>/``（新建技能也写在这里），所以这里
    **平铺优先、``.seed`` 回退**；两处同名时以平铺那份为准。

    另外，``.seed`` 里**与公共技能同 ID** 的目录会被排除（``exclude_platform_copies``）：
    那批 ``.seed`` 是 AgentScope 把 ``skill_paths``（公共 + 个人）**整体打包**的产物，
    公共技能副本的目录名就是公共技能 ID；若不排除，个人技能会因「同 ID 个人优先」把公共
    技能**冻结**成该用户的私有旧版，公共技能后续更新对他永久失效。

    注意**平铺**位置的同 ID 目录不受影响：平台设计上就支持「个人技能与公共技能同名、
    个人覆盖公共」（见 ``list_skill_metas`` 与 ``app.utils.skill_metadata``），用户主动
    创建的个人技能也只会落在平铺位置，因此不能用「同 ID」一概判为副本。
    """
    if not personal_root or not os.path.isdir(personal_root):
        return []
    platform_ids = platform_skill_id_set() if exclude_platform_copies else set()
    found: Dict[str, str] = {}
    seed_dir = os.path.join(personal_root, PERSONAL_SKILL_SEED_DIR_NAME)
    for base, from_seed in ((personal_root, False), (seed_dir, True)):
        try:
            names = sorted(os.listdir(base))
        except OSError:
            continue
        for name in names:
            if name.startswith(".") or not _validate_skill_id(name):
                continue
            if from_seed and name in platform_ids:
                continue
            skill_dir = os.path.join(base, name)
            if not is_personal_skill_dir_allowed(personal_root, skill_dir):
                continue
            if not os.path.isdir(skill_dir):
                continue
            # 空目录不是技能：新建个人技能一定会写入默认 SKILL.md，所以"一个文件都没有"
            # 的目录只可能是占位残留——AgentScope 的 workspace 技能根与个人技能源目录是
            # 同一个路径（<user_workdir>/skills，见本函数 docstring 的历史说明），它
            # initialize 时先建目标目录再拷技能内容，源目录已被换掉/清空时就会留下空壳。
            # 这些空壳会被平铺枚举当成「个人技能」，在工作台里显示成「暂无描述 + 空文件树」，
            # 还会让「新建同名个人技能」误报「ID 已存在」。
            try:
                if not os.listdir(skill_dir):
                    continue
            except OSError:
                continue
            found.setdefault(name, skill_dir)
    return sorted(found.items())


def resolve_personal_skill_dir(
    personal_root: str,
    skill_id: str,
    *,
    exclude_platform_copies: bool = True,
) -> Optional[str]:
    """定位单个个人技能目录（平铺优先、``.seed`` 回退）；找不到返回 ``None``。

    读/写端点都应经由本函数定位技能目录：否则对 ``.seed`` 里的存量技能，编辑动作会
    在平铺位置**新建一份副本**，出现「同一技能两份」。

    ``.seed`` 里与公共技能同 ID 的目录视为 AgentScope 打包的公共副本、返回 ``None``；
    **平铺位置的同 ID 目录照常返回**——平台支持「个人技能与公共技能同名、个人覆盖公共」，
    真实用户创建的个人技能就在这里（详见 ``iter_personal_skill_dirs``）。
    """
    if not personal_root or not skill_id:
        return None
    flat = os.path.join(personal_root, skill_id)
    if is_personal_skill_dir_allowed(personal_root, flat) and os.path.isdir(flat):
        return flat
    seed_candidate = os.path.join(personal_root, PERSONAL_SKILL_SEED_DIR_NAME, skill_id)
    if is_personal_skill_dir_allowed(personal_root, seed_candidate) and os.path.isdir(seed_candidate):
        if exclude_platform_copies and skill_id in platform_skill_id_set():
            return None
        return seed_candidate
    return None


def _scan_skill_dir(
    skills_dir: str,
    scope: str,
    *,
    allow_seed: bool = False,
) -> List[Dict[str, str]]:
    """扫描单个技能根目录，返回带 scope 的 meta 列表。

    ``allow_seed=True`` 时额外认 ``<root>/.seed/<skill_id>/``，**仅供个人技能源**使用
    （见 ``iter_personal_skill_dirs``）。公共技能库由平台自己维护、布局规范，不接受 seed。
    """
    if allow_seed:
        entries = iter_personal_skill_dirs(skills_dir)
    else:
        entries = []
        if skills_dir and os.path.exists(skills_dir):
            for item in sorted(os.listdir(skills_dir)):
                if item.startswith("."):
                    continue
                item_path = os.path.join(skills_dir, item)
                if os.path.isdir(item_path) and _validate_skill_id(item):
                    entries.append((item, item_path))

    metas: List[Dict[str, str]] = []
    for skill_id, item_path in entries:
        skill_md_path = os.path.join(item_path, "SKILL.md")
        meta = _parse_skill_frontmatter(skill_id, skill_md_path)
        meta["skill_md_path"] = skill_md_path
        meta["scope"] = scope
        metas.append(meta)
    return metas


def _skill_dir_fingerprint(
    skills_dir: str,
    *,
    allow_seed: bool = False,
) -> tuple[Any, ...]:
    """生成技能目录轻量指纹，用于检测元数据文件变化。

    ``allow_seed`` 必须与 ``_scan_skill_dir`` 保持一致，否则 seed 布局下的技能变更
    （或技能被搬进 ``.seed``）不会让缓存失效。
    """
    abs_dir = os.path.abspath(os.fspath(skills_dir))
    try:
        root_stat = os.stat(abs_dir)
    except OSError:
        return (abs_dir, None, ())

    if allow_seed:
        candidates = iter_personal_skill_dirs(abs_dir)
    else:
        try:
            names = sorted(os.listdir(abs_dir))
        except OSError:
            return (abs_dir, root_stat.st_mtime_ns, root_stat.st_size, ())
        candidates = [
            (item, os.path.join(abs_dir, item))
            for item in names
            if not item.startswith(".")
            and _validate_skill_id(item)
            and os.path.isdir(os.path.join(abs_dir, item))
        ]

    entries: list[tuple[Any, ...]] = []
    for item, item_path in candidates:
        skill_md_path = os.path.join(item_path, "SKILL.md")
        # 布局（"x" 还是 ".seed/x"）必须进指纹：shutil.move 在同一文件系统内会保留
        # mtime/size，技能被搬进或搬出 .seed 时若指纹不变，60 秒 TTL 内会命中指向
        # 已不存在路径的旧缓存（同步消费者会报「技能 X 缺少 SKILL.md」）。
        try:
            layout = os.path.relpath(item_path, abs_dir)
        except ValueError:
            layout = item_path
        try:
            stat = os.stat(skill_md_path)
            entries.append((item, layout, stat.st_mtime_ns, stat.st_size))
        except OSError:
            entries.append((item, layout, None, None))
    return (abs_dir, root_stat.st_mtime_ns, root_stat.st_size, tuple(entries))


def _copy_skill_metas(metas: tuple[Dict[str, str], ...]) -> List[Dict[str, str]]:
    return [dict(meta) for meta in metas]


def _scan_skill_dir_cached(
    skills_dir: str,
    scope: str,
    *,
    allow_seed: bool = False,
) -> List[Dict[str, str]]:
    if not skills_dir:
        return []

    abs_dir = os.path.abspath(os.fspath(skills_dir))
    fingerprint = _skill_dir_fingerprint(abs_dir, allow_seed=allow_seed)
    cache_key = (abs_dir, scope, allow_seed, fingerprint)
    now = time.monotonic()
    with _skill_meta_cache_lock:
        cached = _skill_meta_cache.get(cache_key)
        if cached and now - cached[0] <= _SKILL_META_CACHE_TTL_SECONDS:
            _skill_meta_cache.move_to_end(cache_key)
            return _copy_skill_metas(cached[1])
        if cached:
            _skill_meta_cache.pop(cache_key, None)

    metas = _scan_skill_dir(abs_dir, scope, allow_seed=allow_seed)
    frozen_metas = tuple(dict(meta) for meta in metas)
    with _skill_meta_cache_lock:
        _skill_meta_cache[cache_key] = (now, frozen_metas)
        _skill_meta_cache.move_to_end(cache_key)
        while len(_skill_meta_cache) > _SKILL_META_CACHE_MAX_ENTRIES:
            _skill_meta_cache.popitem(last=False)
    return _copy_skill_metas(frozen_metas)


def scan_skill_dir_cached(
    skills_dir: str,
    scope: str,
    *,
    allow_seed: bool = False,
) -> List[Dict[str, str]]:
    """带目录指纹缓存的技能元数据扫描（公开入口，供挂载解析与列表复用）。"""
    return _scan_skill_dir_cached(skills_dir, scope, allow_seed=allow_seed)


def clear_skill_meta_cache() -> None:
    """清理技能元数据缓存，供技能变更流程和测试调用。"""
    with _skill_meta_cache_lock:
        _skill_meta_cache.clear()


_EMPTY_ALLOWLIST_WARNED = False


def _warn_empty_allowlist_once() -> None:
    """自定义白名单为空时告警一次。

    ``skills_custom=True`` 且白名单是空集合，等于这个智能体**一个技能都没有**（公共和个人
    都被挡掉）。保存链路会拦住这种配置，所以走到这里基本是脏数据（直接改库、老版本导入）。
    不记日志的话，线上现象只是「这个智能体什么技能都没有」，看不出来是白名单空导致的。
    每个进程只告警一次，避免每轮对话刷屏。
    """
    global _EMPTY_ALLOWLIST_WARNED
    if _EMPTY_ALLOWLIST_WARNED:
        return
    _EMPTY_ALLOWLIST_WARNED = True
    logger.warning(
        "[Skills] skills_custom=True 但技能白名单为空：该智能体的会话将没有任何可用技能"
        "（公共与个人技能都会被挡住）。若是脏数据，请在智能体技能配置里重新勾选。"
    )


def list_skill_metas(
    user_info: Optional[Dict[str, Any]] = None,
    *,
    skills_custom: bool = False,
    allowed_skill_ids: Optional[List[str]] = None,
    excluded_skill_ids: Optional[Iterable[str]] = None,
) -> List[Dict[str, str]]:
    """扫描技能目录，返回 id/name/description/scope 摘要列表。

    合并顺序：全局平台技能（scope=global）+ 当前用户个人技能（scope=personal）。
    若 ID 冲突，个人技能优先覆盖全局同 ID 技能。

    **白名单是硬边界**：``skills_custom=True`` 时，``allowed_skill_ids`` 同时约束公共技能
    与个人技能。历史行为只过滤公共技能（个人技能「始终合并」），于是只勾了 a 的智能体
    照样能 list 到、读到并执行用户自建的 b —— 白名单只对平台技能生效，与「这个智能体能
    用哪些技能」的直觉相反，实测就是一条越权暗道。现在个人技能同样必须出现在白名单里。

    白名单只存 id，所以同名（个人版 + 公共版）时仍按「个人覆盖公共」合并，勾选一个 id
    等于同时放行/拦截两份；做不到「勾了 a 但只想用公共版 a」。

    参数名从 ``allowed_global_skills`` 改为 ``allowed_skill_ids`` 就是为了让名字与语义一致：
    它约束的是「这个智能体允许使用的技能 id 集合」，不再只针对 global。

    excluded_skill_ids 是权限侧的禁用集合（forbidden_skills）：只作用于全局技能，且发生在
    与个人技能合并之前——所以「禁平台那一份」不会牵连用户自建的同名个人技能。
    """
    try:
        from app.core.config import settings

        skills_dir = settings.SKILLS_DIR
    except Exception:
        return []

    global_metas = _scan_skill_dir_cached(skills_dir, SCOPE_GLOBAL)
    if excluded_skill_ids:
        forbidden = {
            str(s).strip().casefold() for s in excluded_skill_ids if str(s).strip()
        }
        if forbidden:
            global_metas = [
                m
                for m in global_metas
                if str(m.get("id") or "").strip().casefold() not in forbidden
            ]
    allowlist: Optional[set[str]] = None
    if skills_custom:
        # 白名单是精确的授权边界：技能 ID 本身允许大小写（Linux 下 Foo/foo 可并存），
        # 不能像 forbidden 的遗留脏数据那样 casefold，否则勾 Foo 会顺带放行 foo。
        allowlist = {str(s).strip() for s in (allowed_skill_ids or []) if str(s).strip()}
        if not allowlist:
            _warn_empty_allowlist_once()
        global_metas = [m for m in global_metas if m.get("id") in allowlist]

    personal_metas: List[Dict[str, str]] = []
    personal_dir = get_user_personal_skills_dir(user_info)
    if personal_dir:
        # 个人技能源需要兼容历史遗留的 .seed 布局（见 iter_personal_skill_dirs）
        personal_metas = _scan_skill_dir_cached(
            personal_dir, SCOPE_PERSONAL, allow_seed=True
        )
        if allowlist is not None:
            # 个人技能同样过白名单。少这一行，白名单就只挡公共技能，
            # 用户自建一个同名/任意的个人技能即可绕过智能体的技能边界。
            personal_metas = [m for m in personal_metas if m.get("id") in allowlist]

    # 合并：个人技能优先（同 ID 覆盖全局）
    merged: Dict[str, Dict[str, str]] = {m["id"]: m for m in global_metas}
    for m in personal_metas:
        merged[m["id"]] = m

    return list(merged.values())


def list_global_skill_metas() -> List[Dict[str, str]]:
    """只返回平台（全局）技能摘要，不含任何用户个人技能。

    配置页的技能候选需要它：管理员禁用技能时管理的是**平台技能**，个人技能属于用户自己的
    资源，不该出现在候选里；显式走全局扫描，避免依赖"没有 user_info 就没有个人技能"的隐式行为。
    """
    try:
        from app.core.config import settings

        skills_dir = settings.SKILLS_DIR
    except Exception:
        return []

    return _scan_skill_dir_cached(skills_dir, SCOPE_GLOBAL)


def count_enabled_global_skills() -> int:
    """Count enabled platform (global) skills currently on disk."""
    return sum(
        1
        for meta in list_skill_metas()
        if is_skill_enabled(meta)
    )


def skill_filter_kwargs_from_config(agent_config: Any = None) -> Dict[str, Any]:
    """从 ChatConfig / dict 提取 skills 过滤参数。"""
    if agent_config is None:
        return {"skills_custom": False, "allowed_skill_ids": None}
    if isinstance(agent_config, dict):
        skills_custom = bool(agent_config.get("skills_custom") or False)
        skills = agent_config.get("skills") or []
    else:
        skills_custom = bool(getattr(agent_config, "skills_custom", False) or False)
        skills = getattr(agent_config, "skills", None) or []
    if not isinstance(skills, list):
        skills = []
    return {
        "skills_custom": skills_custom,
        # 键名与 list_skill_metas 的参数一致：白名单同时约束公共与个人技能
        "allowed_skill_ids": [str(s).strip() for s in skills if str(s).strip()],
    }


def _is_path_under_root(path: str, root: str) -> bool:
    try:
        real_path = os.path.realpath(path)
        real_root = os.path.realpath(root)
        return os.path.commonpath([real_root, real_path]) == real_root
    except Exception:
        return False


def _allowed_skill_md_roots(
    user_info: Optional[Dict[str, Any]] = None,
    *,
    scope: Optional[str] = None,
) -> List[str]:
    from app.core.config import settings

    resolved_scope = (scope or "").strip().lower() or None
    roots: List[str] = []
    if resolved_scope != SCOPE_PERSONAL:
        roots.append(os.path.realpath(settings.SKILLS_DIR))
    personal_dir = get_user_personal_skills_dir(user_info)
    if personal_dir and resolved_scope != SCOPE_GLOBAL:
        roots.append(os.path.realpath(personal_dir))
    return roots


def _read_skill_md_if_allowed(
    skill_md_path: str,
    *,
    allowed_roots: List[str],
    max_bytes: int,
    skill_id: Optional[str] = None,
    include_resource_tree: bool = False,
) -> Optional[str]:
    # 调用方可以携带一个 ``skill_md_path``（例如来自挂载附件），但只校"在允许的根目录下"
    # 不够：同一根目录下的**别的**技能、或者技能目录里的任意子文件都在根内，拿合法
    # skill_id 配上这些路径就能绕过禁用/停用检查把正文注入 system prompt。这里要求
    # 文件名必须是 SKILL.md，且父目录名必须等于传入的 skill_id（softlink 解析前后都查）。
    if os.path.basename(os.path.abspath(skill_md_path)) != "SKILL.md":
        return None
    if skill_id:
        if os.path.basename(os.path.dirname(os.path.abspath(skill_md_path))) != str(skill_id):
            return None
    if os.path.islink(skill_md_path):
        return None
    real_path = os.path.realpath(skill_md_path)
    if os.path.basename(real_path) != "SKILL.md":
        return None
    if skill_id and os.path.basename(os.path.dirname(real_path)) != str(skill_id):
        return None
    if not any(_is_path_under_root(real_path, root) for root in allowed_roots):
        return None
    if not os.path.isfile(real_path):
        return None
    # 读取上限放宽以拿到文件末尾的红线规则 / 输出格式，再统一用 70% 头 + 30% 尾裁剪。
    read_cap = max(max_bytes * 4, 262144) if max_bytes > 0 else 262144
    with open(real_path, "r", encoding="utf-8", errors="ignore") as f:
        raw_content = f.read(read_cap + 1)
    read_truncated = len(raw_content) > read_cap
    raw_content = raw_content[:read_cap]
    content, omitted = clip_skill_text(raw_content, max_chars=max_bytes)
    prefix_lines: list[str] = []
    if omitted:
        prefix_lines.append(
            f"[已截断：保留开头与结尾，中间省略 {omitted} 字符；"
            "完整内容可按需通过 read_skill_instruction 或分片资源读取]"
        )
    elif read_truncated:
        prefix_lines.append(f"[文件超过 {read_cap} 字符，仅读取前 {read_cap} 字符]")
    if include_resource_tree:
        resource_tree = format_skill_resource_tree(os.path.dirname(real_path))
        if resource_tree:
            target_id = skill_id or os.path.basename(os.path.dirname(real_path))
            prefix_lines.append(
                "[技能自带资源（路径相对技能目录，可按需读取："
                f'read_skill_instruction(skill_id="{target_id}", path="<相对路径>")）]\n'
                f"{resource_tree}"
            )
    if prefix_lines:
        return "\n".join(prefix_lines) + "\n\n" + content
    return content


def load_skill_md_content(
    skill_id: str,
    max_bytes: int = 262144,
    *,
    user_info: Optional[Dict[str, Any]] = None,
    scope: Optional[str] = None,
    skill_md_path: Optional[str] = None,
    include_resource_tree: bool = False,
) -> Optional[str]:
    """读取技能 SKILL.md 全文；支持平台与个人目录。失败返回 None。"""
    if not _validate_skill_id(skill_id):
        return None
    try:
        from app.core.config import settings

        resolved_scope = (scope or "").strip().lower() or None
        allowed_roots = _allowed_skill_md_roots(user_info, scope=resolved_scope)
        candidates: List[str] = []
        if skill_md_path:
            candidates.append(str(skill_md_path))
        if user_info is not None:
            for meta in list_skill_metas(user_info=user_info):
                if meta.get("id") != skill_id:
                    continue
                if resolved_scope and (meta.get("scope") or SCOPE_GLOBAL) != resolved_scope:
                    continue
                meta_path = meta.get("skill_md_path")
                if meta_path:
                    candidates.append(str(meta_path))
                break

        if resolved_scope != SCOPE_PERSONAL:
            candidates.append(
                os.path.join(os.path.abspath(settings.SKILLS_DIR), skill_id, "SKILL.md")
            )

        seen: Set[str] = set()
        for candidate in candidates:
            abs_candidate = os.path.abspath(candidate)
            if abs_candidate in seen:
                continue
            seen.add(abs_candidate)
            content = _read_skill_md_if_allowed(
                abs_candidate,
                allowed_roots=allowed_roots,
                max_bytes=max_bytes,
                skill_id=skill_id,
                include_resource_tree=include_resource_tree,
            )
            if content is not None:
                return content
        return None
    except Exception as e:
        logger.warning("[Skills] Failed to read SKILL.md for %s: %s", skill_id, e)
        return None


def _extract_skill_hints(user_query: str) -> List[str]:
    hints: List[str] = []
    for pattern in _SKILL_USE_PATTERNS:
        match = pattern.search(user_query)
        if not match:
            continue
        hint = (match.group(1) or "").strip("「」\"' \t，,。.")
        if hint and len(hint) >= 2:
            hints.append(hint)
    return hints


def _score_skill_match(hint: str, meta: Dict[str, str]) -> float:
    hint_n = _normalize(hint)
    if not hint_n:
        return 0.0
    name_n = _normalize(meta.get("name", ""))
    id_n = _normalize(meta.get("id", ""))
    desc_n = _normalize(meta.get("description", ""))

    if hint_n == name_n or hint_n == id_n:
        return 1.0
    if hint_n in name_n or name_n in hint_n:
        return 0.9
    if hint_n in id_n or id_n in hint_n:
        return 0.85
    if hint_n in desc_n:
        return 0.7
    return 0.0


def is_main_general_agent(agent_config: Any) -> bool:
    """是否为主助手（通用对话兜底 Agent，多处共用这一判定）。"""
    if agent_config is None:
        return False

    agent_id = (getattr(agent_config, "agent_id", None) or "").strip()
    if agent_id == MAIN_GENERAL_AGENT_ID:
        return True

    slug_candidates = {
        (getattr(agent_config, "agent_name", None) or "").strip().lower(),
        agent_id.lower(),
    }
    return bool(slug_candidates & MAIN_GENERAL_AGENT_SLUGS)



_EXPLICIT_GLOBAL_SCOPE_RE = re.compile(
    r"(?:平台版(?!本)|平台技能|全局版(?!本)|全局技能|公共版(?!本)|公共技能|线上平台版|线上技能|platform\s*skill|global\s*skill)",
    re.I,
)
_EXPLICIT_PERSONAL_SCOPE_RE = re.compile(
    r"(?:个人版(?!本)|个人技能|私有版(?!本)|私有技能|我的技能|草稿版(?!本)|personal\s*skill)",
    re.I,
)


def detect_query_scope_preference(
    user_query: str,
    *,
    metas: Optional[List[Dict[str, str]]] = None,
) -> str:
    """判断本轮自然语言是否显式指定了平台/全局版技能；未指定时默认个人版优先。"""
    query = extract_plain_user_query(user_query)
    if not query:
        return SCOPE_PERSONAL

    query_lower = query.lower()
    if metas:
        for meta in metas:
            if (meta.get("scope") or SCOPE_GLOBAL) != SCOPE_GLOBAL:
                continue
            skill_id = str(meta.get("id") or "").strip().lower()
            # 用户直接写出完整平台发布 ID（如 public-xxx-12345678）视为显式指向平台版
            if skill_id.startswith("public-") and skill_id in query_lower:
                return SCOPE_GLOBAL

    wants_global = bool(_EXPLICIT_GLOBAL_SCOPE_RE.search(query))
    wants_personal = bool(_EXPLICIT_PERSONAL_SCOPE_RE.search(query))
    if wants_global and not wants_personal:
        return SCOPE_GLOBAL
    return SCOPE_PERSONAL


def _lineage_family_key(
    meta: Dict[str, str],
    lineage: Optional[Dict[str, Dict[str, Dict[str, Any]]]] = None,
) -> Optional[str]:
    """根据发布血缘返回统一的同源家族键；未命中返回 None。"""
    if not lineage or not isinstance(lineage, dict):
        return None
    skill_id = str(meta.get("id") or "").strip()
    if not skill_id:
        return None
    scope = str(meta.get("scope") or SCOPE_GLOBAL).strip().lower()
    if scope == SCOPE_PERSONAL:
        info = (lineage.get("personal_to_platform") or {}).get(skill_id)
        if info:
            return f"pub:{skill_id}"
        return None
    info = (lineage.get("platform_to_personal") or {}).get(skill_id)
    if info and info.get("source_personal_skill_id"):
        return f"pub:{info['source_personal_skill_id']}"
    return None


def deduplicate_sibling_skills(
    scored: List[tuple[float, Dict[str, str]]],
    *,
    lineage: Optional[Dict[str, Dict[str, Dict[str, Any]]]] = None,
    prefer_scope: str = SCOPE_PERSONAL,
) -> List[tuple[float, Dict[str, str], List[str]]]:
    """对候选技能按优先级排序并折叠同源/跨作用域同名技能，返回 ``(score, meta, folded_ids)``。

    折叠原则：
    1. 按 ``(score, 是否命中 prefer_scope)`` 降序排，确保同分时优先保留目标作用域（默认个人版）；
    2. 同一发布血缘（即使私有版已改名）只保留排第一的那一份；
    3. 同一规范化名称且处于**不同作用域**（personal vs global）的副本只保留排第一的那一份；
       同作用域内不同 ID 技能不折叠，避免误伤。
    """
    ordered = sorted(
        scored,
        key=lambda item: (
            item[0],
            1 if (item[1].get("scope") or SCOPE_GLOBAL) == prefer_scope else 0,
        ),
        reverse=True,
    )

    kept: List[tuple[float, Dict[str, str], List[str]]] = []
    seen_ids: Set[str] = set()
    lineage_owner: Dict[str, int] = {}
    name_owner_by_scope: Dict[str, tuple[str, int]] = {}

    for score, meta in ordered:
        skill_id = str(meta.get("id") or "").strip()
        if not skill_id or skill_id in seen_ids:
            continue
        seen_ids.add(skill_id)

        scope = str(meta.get("scope") or SCOPE_GLOBAL).strip().lower()
        family_key = _lineage_family_key(meta, lineage)
        if family_key and family_key in lineage_owner:
            kept[lineage_owner[family_key]][2].append(skill_id)
            continue

        name_key = _normalize(meta.get("name") or "")
        if len(name_key) >= 2 and name_key in name_owner_by_scope:
            owner_scope, owner_idx = name_owner_by_scope[name_key]
            if owner_scope != scope:
                kept[owner_idx][2].append(skill_id)
                continue

        idx = len(kept)
        kept.append((score, meta, []))
        if family_key:
            lineage_owner[family_key] = idx
        if len(name_key) >= 2 and name_key not in name_owner_by_scope:
            name_owner_by_scope[name_key] = (scope, idx)

    return kept



def resolve_skills_from_query(
    user_query: str,
    *,
    user_info: Optional[Dict[str, Any]] = None,
    max_results: int = 2,
    skills_custom: bool = False,
    allowed_skill_ids: Optional[List[str]] = None,
    excluded_skill_ids: Optional[Iterable[str]] = None,
    lineage: Optional[Dict[str, Dict[str, Dict[str, Any]]]] = None,
) -> List[Dict[str, Any]]:
    """从用户问题中解析技能引用并按 name/id 匹配可用技能。

    例如「使用用户列表查询技能查询一次」→ 匹配 name 含「用户列表查询」的技能。
    当同时存在个人版与同源/同名平台版时，默认优先个人版并折叠另一副本（除非用户显式要求平台版）。
    """
    query = extract_plain_user_query(user_query)
    if not query:
        return []

    hints = _extract_skill_hints(query)
    if not hints and not any(token in query.lower() for token in ("技能", "skill")):
        return []

    metas = list_skill_metas(
        user_info=user_info,
        skills_custom=skills_custom,
        allowed_skill_ids=allowed_skill_ids,
        excluded_skill_ids=excluded_skill_ids,
    )
    if not metas:
        return []

    prefer_scope = detect_query_scope_preference(query, metas=metas)
    scored: List[tuple[float, Dict[str, str]]] = []
    for hint in hints:
        for meta in metas:
            if not is_skill_enabled(meta):
                continue
            score = _score_skill_match(hint, meta)
            if score >= 0.7:
                scored.append((score, meta))

    # 兜底：用户直接在句子里提到技能 display_name 或 skill_id（不区分大小写/空格）
    if not scored:
        query_n = _normalize(query)
        for meta in metas:
            if not is_skill_enabled(meta):
                continue
            name_n = _normalize(meta.get("name") or "")
            id_n = _normalize(meta.get("id") or "")
            if (len(name_n) >= 2 and name_n in query_n) or (len(id_n) >= 2 and id_n in query_n):
                scored.append((0.75, meta))

    deduped = deduplicate_sibling_skills(
        scored,
        lineage=lineage,
        prefer_scope=prefer_scope,
    )
    results: List[Dict[str, Any]] = []
    for score, meta, folded_ids in deduped:
        item = dict(meta)
        item["match_source"] = "mention"
        item["match_score"] = round(score, 3)
        if folded_ids:
            item["folded_sibling_ids"] = folded_ids
        results.append(item)
        if len(results) >= max_results:
            break
    return results
