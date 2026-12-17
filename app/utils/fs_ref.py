"""资源化地址（ref）：服务端资源标识 ⇄ 绝对路径。

规格见 `docs/superpowers/specs/2026-12-04-team-shared-workspace-design.md` §13。

三条不变量（改这个文件之前先读）：

1. **ref 不是权限**。`resolve_ref()` 只做寻址，解析出来的绝对路径必须由调用方再过
   `assert_path_allowed()` / `assert_path_writable()`。任何 ref 组合都不能绕过 `fs_acl`。
2. **不做猜测式归一化**。`..`、`.`、绝对路径、空段、未知前缀、反斜杠一律 `FsRefError(400)`；
   既不改写也不"尽力而为"——否则地址栏里的字符串与服务端实际路径会悄悄漂移，
   而漂移本身就是越权的入口。
3. **不泄露主机信息**。ref 里只出现 `mine` / `pub` / `team/<space_id>` / `user/<user_key>`，
   绝不出现 `/Users/...`、`/app/...` 或团队空间的磁盘 slug（`team` 用 space_id）。

`pub/<root>` 的 `root` 必须命中 `get_public_access_roots()` 的 basename，**不能拼
`<data>/<root>`**：技能根可能在 `SKILLS_DIR`（data 之外），拼出来就是另一个物理目录。

`team/<x>` 的 `x` 可以是 space_id 也可以是 slug：先在用户授权快照里按 id 命中，
未命中再查 `ai_fs_share_spaces`（仅 `status=1`）。快照只包含**已授权**的空间，
所以「别人的空间」在这里解析成功、由调用方的 `assert_path_allowed()` 给出 403；
完全查不到的空间才是 404。

本模块只做纯逻辑 + 一次同步/异步查表，**不引入请求上下文**（不读 FastAPI Request、
不读 Redis、不写 user_info）。
"""

from __future__ import annotations

import os
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.fs_share import SPACE_STATUS_ENABLED, FsShareSpace
from app.utils import fs_access

REF_MINE = "mine"
REF_PUBLIC = "pub"
REF_TEAM = "team"
REF_ROOT = "root"
REF_USER = "user"

#: ref 的合法一级前缀。顺序即文档顺序。
KNOWN_REF_PREFIXES: tuple[str, ...] = (
    REF_MINE,
    REF_PUBLIC,
    REF_TEAM,
    REF_ROOT,
    REF_USER,
)

#: 单独一段目录名不允许出现在 ref 里：`..` / `.` 是穿越与自指，空段是重复斜杠。
_FORBIDDEN_SEGMENTS = frozenset({"", ".", ".."})

#: 百分号编码过的分隔符 / 点段（`%2F` `%5C` `%2E`）。URL 那一层已经解过一次码，
#: 这里再出现就说明被二次编码了——`team/..%2F..` 这类串在不同中间件里对"它是不是 `..`"
#: 会给出不同答案，直接 400 比猜它想表达什么安全。
_ENCODED_SEPARATOR_RE = re.compile(r"%(?:2f|5c|2e)", re.IGNORECASE)


class FsRefError(Exception):
    """ref 解析失败：端点统一转成 `HTTPException(status_code, detail)`。

    带状态码是刻意的：调用方（端点）不做任何"这算 400 还是 404"的判断，
    解析层自己说清楚语义。400=语法非法，403=仅管理员可用的前缀，404=资源不存在。
    """

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _bad_ref(detail: str) -> FsRefError:
    return FsRefError(400, detail)


def _split_ref_segments(ref: str) -> tuple[str, list[str]]:
    """把 ref 拆成 `(一级前缀, 其余路径段)`；任何可疑输入都直接 400。

    刻意不做 `strip()` / `normpath` / 反斜杠替换：这些"贴心"处理会让
    `mine/..%2F..` 这类字符串在某一层被悄悄折回合法路径。
    """
    if not isinstance(ref, str) or not ref:
        raise _bad_ref("资源标识不能为空。")
    # 控制字符（含 NUL）会让 os.path.join / realpath 抛 ValueError → 500，先挡成 400
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in ref):
        raise _bad_ref("资源标识含非法控制字符。")
    if ref.startswith("/") or ref.startswith("\\"):
        raise _bad_ref("资源标识不能是绝对路径。")
    if "\\" in ref:
        # POSIX 下反斜杠是合法文件名字符，但它在 URL / Windows 路径里是分隔符语义；
        # 两种解释并存就是绕过点，直接拒绝。
        raise _bad_ref("资源标识不能包含反斜杠。")
    if _ENCODED_SEPARATOR_RE.search(ref):
        raise _bad_ref("资源标识不能包含百分号编码的路径分隔符或点段。")

    segments = ref.split("/")
    if any(segment in _FORBIDDEN_SEGMENTS for segment in segments):
        raise _bad_ref("资源标识不能包含空路径段、`.` 或 `..`。")

    prefix = segments[0]
    if prefix not in KNOWN_REF_PREFIXES:
        raise _bad_ref(f"未知的资源标识前缀：{prefix}")
    return prefix, segments[1:]


def _relative_segments(path: str, root: str) -> list[str] | None:
    """`path` 相对 `root` 的路径段；不相交时返回 None。两侧都必须是 canonical 绝对路径。"""
    if not root:
        return None
    if path == root:
        return []
    if not path.startswith(root + os.sep):
        return None
    return path[len(root) + 1 :].split(os.sep)


def _is_ref_safe_segments(segments: list[str]) -> bool:
    """这些路径段能否原样写进 ref（写进去必须还能被 `_split_ref_segments` 解回来）。"""
    for segment in segments:
        if segment in _FORBIDDEN_SEGMENTS:
            return False
        if "\\" in segment or "/" in segment:
            return False
        if _ENCODED_SEPARATOR_RE.search(segment):
            # 写进去会被 `_split_ref_segments()` 拒掉（无法往返），宁可不给 ref
            return False
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in segment):
            return False
    return True


def _join_ref(prefix: str, segments: list[str]) -> str:
    return prefix if not segments else f"{prefix}/{'/'.join(segments)}"


def _join_path(root: str, segments: list[str]) -> str:
    """挂在根下的绝对路径：段已被语法层保证不含 `..`。

    仅对根目录及父目录做 canonical，叶节点若为符号链接则**绝不解引用**，
    保证 delete/rename/move/purge/restore 端点里的「只操作软链本身、不跟随目标」防线不被提前击穿。
    """
    canonical_root = fs_access.canonical_fs_path(root)
    if not segments:
        return canonical_root
    if len(segments) == 1:
        joined = os.path.normpath(os.path.join(canonical_root, segments[0]))
        if os.path.islink(joined):
            return joined
        return fs_access.canonical_fs_path(joined)
    parent = fs_access.canonical_fs_path(os.path.join(canonical_root, *segments[:-1]))
    joined = os.path.normpath(os.path.join(parent, segments[-1]))
    if os.path.islink(joined):
        return joined
    return fs_access.canonical_fs_path(joined)


def _workspaces_root() -> str:
    """`agent_workspaces` 根：`user/<user_key>` 的挂载点，与私有根同一套约定。"""
    return fs_access.canonical_fs_path(
        os.path.join(fs_access.get_data_base_dir(), "agent_workspaces")
    )


def _public_root_for_name(name: str) -> str | None:
    """`pub/<root>` 里 root 名 → 真实根目录；查表而不是拼 `<data>/<root>`。

    同名时**技能根优先**：`get_public_fs_roots()`（展示口径）就是让 `SKILLS_DIR` 顶掉
    `data/skills`，解析必须与展示一致，否则用户点开「skills」看到的和 ref 指到的不是同一个目录。
    """
    roots = [
        fs_access.canonical_fs_path(root)
        for root in fs_access.get_public_access_roots()
    ]
    matches = [root for root in roots if os.path.basename(root) == name]
    if not matches:
        return None
    skills_root = fs_access.get_platform_skills_root()
    if skills_root:
        canonical_skills = fs_access.canonical_fs_path(skills_root)
        if canonical_skills in matches:
            return canonical_skills
    return sorted(matches)[0]


async def _lookup_enabled_space_slug(db: AsyncSession, token: str) -> str | None:
    """按 space_id 或 slug 查启用中的团队空间，返回磁盘目录名。

    规格 §13.2 只写了"未命中快照再按 slug 查"，这里同时匹配 `id`：`team/<space_id>`
    是稳定标识（改名不变），用户把**别人空间的 id** 填进来时应得到 403（解析成功、
    ACL 不放行），而不是 404（等于告诉对方"这个 id 不存在"，反而更别扭）。
    安全边界不受影响：ref 不是授权凭据，解析出来仍要过 `assert_path_allowed()`。
    """
    # 先按 space_id 精确查、未命中再按 slug 查：slug 正则允许 `a1b2...` 这类恰好
    # 等于另一个空间 UUID 的目录名，一次 `or_` 查询在两者同时命中时结果不确定。
    slug = (
        await db.execute(
            select(FsShareSpace.slug).where(
                FsShareSpace.id == token,
                FsShareSpace.status == SPACE_STATUS_ENABLED,
            )
        )
    ).scalars().first()
    if slug is None:
        slug = (
            await db.execute(
                select(FsShareSpace.slug)
                .where(
                    FsShareSpace.slug == token,
                    FsShareSpace.status == SPACE_STATUS_ENABLED,
                )
                .order_by(FsShareSpace.id)
                .limit(1)
            )
        ).scalars().first()
    return str(slug) if slug is not None else None


def _snapshot_space_slug(user_info: dict[str, Any] | None, space_id: str) -> str | None:
    """授权快照里该 space_id 对应的磁盘目录名（快照结构见 `fs_share_access`）。"""
    spaces = (user_info or {}).get("fs_acl") or {}
    entries = spaces.get("spaces") if isinstance(spaces, dict) else None
    if not isinstance(entries, dict):
        return None
    entry = entries.get(space_id)
    if not isinstance(entry, dict):
        return None
    slug = str(entry.get("slug") or "").strip()
    return slug or None


def _resolve_mine(rest: list[str], user_info: dict[str, Any] | None) -> str:
    private_root = fs_access.get_user_private_workspace_root(user_info)
    if not private_root:
        raise FsRefError(403, "当前账号没有私有工作区，无法使用 mine 资源标识。")
    return _join_path(private_root, rest)


def _resolve_public(rest: list[str]) -> str:
    if not rest:
        # `pub` 是"公共根汇总"虚拟视图：解析成 data 根（授权根汇总的锚点），
        # 由列表端点按 `is_fs_virtual_root()` 渲染成只含公共根的那一屏。
        return fs_access.canonical_fs_path(fs_access.get_data_base_dir())
    name, sub = rest[0], rest[1:]
    root = _public_root_for_name(name)
    if not root:
        raise FsRefError(404, f"公共资源根不存在：{name}")
    return _join_path(root, sub)


async def _resolve_team(
    rest: list[str],
    user_info: dict[str, Any] | None,
    db: AsyncSession,
) -> str:
    if not rest:
        raise _bad_ref("team 资源标识必须指定空间（space_id 或 slug）。")
    token, sub = rest[0], rest[1:]

    slug = _snapshot_space_slug(user_info, token)
    if slug is None:
        slug = await _lookup_enabled_space_slug(db, token)
    if not slug:
        # 刻意不回 404，且与 assert_path_allowed 保持逐字一致的 403 文案，
        # 避免通过 403 文案差异枚举全平台启用中的团队空间 slug / space_id。
        raise FsRefError(403, "安全越权拦截：无权访问其他用户的私有目录或非授权路径。")
    # 磁盘目录名必须是单段：slug 由建空间接口校验过，这里防的是库里被手工写入的脏数据
    # （含 `/` 或 `..` 的 slug 会把 join 引到空间根之外）。
    if slug in _FORBIDDEN_SEGMENTS or "/" in slug or "\\" in slug:
        raise FsRefError(403, f"团队空间目录名非法：{token}")
    return _join_path(os.path.join(fs_access.get_team_root(), slug), sub)


def _resolve_root(user_info: dict[str, Any] | None, rest: list[str]) -> str:
    if not fs_access.is_fs_admin(user_info):
        raise FsRefError(403, "仅管理员可以使用 root 资源标识。")
    if rest:
        # 规格只定义了 `root` 本身（data 根）；`root/<rel>` 不在约定里，不猜。
        raise _bad_ref("root 资源标识不接受子路径。")
    return fs_access.canonical_fs_path(fs_access.get_data_base_dir())


def _resolve_user(user_info: dict[str, Any] | None, rest: list[str]) -> str:
    if not fs_access.is_fs_admin(user_info):
        raise FsRefError(403, "仅管理员可以使用 user 资源标识。")
    if not rest:
        raise _bad_ref("user 资源标识必须指定 user_key。")
    return _join_path(_workspaces_root(), rest)


async def resolve_ref(ref: str, user_info: dict[str, Any] | None, db: AsyncSession) -> str:
    """ref → 绝对路径（**未鉴权**；调用方必须再过 `assert_path_allowed`）。"""
    prefix, rest = _split_ref_segments(ref)
    if prefix == REF_MINE:
        return _resolve_mine(rest, user_info)
    if prefix == REF_PUBLIC:
        return _resolve_public(rest)
    if prefix == REF_TEAM:
        return await _resolve_team(rest, user_info, db)
    if prefix == REF_ROOT:
        return _resolve_root(user_info, rest)
    return _resolve_user(user_info, rest)


def build_ref(path: str, user_info: dict[str, Any] | None) -> str | None:
    """绝对路径 → ref；表达不出来时返回 None（管理员浏览任意 data 子目录等）。

    完全是同步的：团队路径靠 `user_info["fs_acl"]` 快照里的 slug → space_id 反查，
    公共根靠 `get_public_access_roots()` 反查，**不查库**——列表对每个条目都要调一次，
    查库就是 N+1。
    """
    if not path:
        return None
    raw_norm = os.path.normpath(path)
    is_leaf_symlink = os.path.islink(raw_norm)
    if is_leaf_symlink:
        # 叶节点是符号链接时，仅 canonicalize 父目录并保留原文件名：
        # 绝不跟随软链目标，否则列表下发的 ref 会指向软链目标，导致删软链变成删真实文件/团队目录。
        parent_canon = fs_access.canonical_fs_path(os.path.dirname(raw_norm))
        leaf_name = os.path.basename(raw_norm)
        canonical = os.path.normpath(os.path.join(parent_canon, leaf_name)) if parent_canon else ""
    else:
        parent_canon = ""
        leaf_name = ""
        canonical = fs_access.canonical_fs_path(path)
    if not canonical:
        return None

    # 1. 本人私有工作区：ref 以 `mine` 表达，用户改名 / 换 user_key 都不受影响。
    private_root = fs_access.get_user_private_workspace_root(user_info)
    if private_root:
        rest = _relative_segments(canonical, fs_access.canonical_fs_path(private_root))
        if rest is not None and _is_ref_safe_segments(rest):
            return _join_ref(REF_MINE, rest)

    # 2. 团队空间：快照里的 slug → space_id。没有快照（未授权 / 管理员浏览别人的空间）
    #    就只能回 None，前端按 path 处理。
    if is_leaf_symlink:
        team_hit = fs_access.split_team_path(parent_canon, user_info)
        if team_hit:
            space_id, rel = team_hit
            rest = [part for part in rel.split("/") if part] if rel else []
            rest.append(leaf_name)
            if _is_ref_safe_segments(rest):
                return _join_ref(REF_TEAM, [str(space_id), *rest])
    else:
        team_hit = fs_access.split_team_path(canonical, user_info)
        if team_hit:
            space_id, rel = team_hit
            rest = [part for part in rel.split("/") if part] if rel else []
            if _is_ref_safe_segments(rest):
                return _join_ref(REF_TEAM, [str(space_id), *rest])

    # 3. 他人工作区：仅管理员能走到这里（普通用户连 assert_path_allowed 都过不了）。
    if fs_access.is_fs_admin(user_info):
        rest = _relative_segments(canonical, _workspaces_root())
        if rest and _is_ref_safe_segments(rest):
            return _join_ref(REF_USER, rest)

    # 4. 公共根：必须与 `resolve_ref()` 同一张表（`get_public_access_roots()`）反查，
    #    不能拿 `<data>/<root>` 拼——技能根可能在 SKILLS_DIR，公共根本身也可能是软链。
    public_roots = [
        fs_access.canonical_fs_path(root)
        for root in fs_access.get_public_access_roots()
    ]
    if public_roots:
        by_name: dict[str, list[str]] = {}
        for root in public_roots:
            by_name.setdefault(os.path.basename(root), []).append(root)
        skills_root = fs_access.get_platform_skills_root()
        canonical_skills = (
            fs_access.canonical_fs_path(skills_root) if skills_root else None
        )
        for root in public_roots:
            rest = _relative_segments(canonical, root)
            if rest is None:
                continue
            name = os.path.basename(root)
            candidates = by_name.get(name) or []
            # 同名根只留一个（技能根优先），与 `_public_root_for_name()` 完全同口径：
            # 当前路径不在被选中的那个根下时写不出可往返的 ref，返回 None。
            chosen = (
                canonical_skills
                if canonical_skills is not None and canonical_skills in candidates
                else sorted(candidates)[0] if candidates else None
            )
            if chosen != root or not _is_ref_safe_segments([name, *rest]):
                return None
            return _join_ref(REF_PUBLIC, [name, *rest])

    # 5. data 根本身（仅管理员）：`root`。
    if fs_access.is_fs_admin(user_info) and canonical == fs_access.canonical_fs_path(
        fs_access.get_data_base_dir()
    ):
        return REF_ROOT
    return None
